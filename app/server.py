"""Household Six API and local web application, served by Uvicorn."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import hashlib
import json
import os
import queue
import secrets
import sqlite3
import time
import uuid
from threading import Lock
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from app import accounts, allowance, announcements, assistant, auth_limits, budget, calendar_providers, calendar_service, calendar_subscriptions, chores, dashboard, database, devotional, documents, emergency, habits, inventory, meals, notifications, permissions, photos, property_care, proxy, rewards, security, shopping
from app.mutations import DomainError, Mutation, row, statement

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("DATA_DIR", ROOT / "data"))
DB_PATH = DATA_DIR / "household.sqlite3"
COOKIE = "hs_session"
SESSION_DAYS = max(1, min(90, int(os.environ.get("SESSION_DAYS", "14"))))
KINDS = {"event", "task", "shopping", "meal", "inventory", "recipe", "announcement", "reward"}
PRIVILEGED = {"owner", "admin", "adult"}
COLORS = {"#233C32", "#78937D", "#C69A5D", "#54768C", "#9B6B72", "#7B6C9B"}


class EventHub:
    """Small process-local fanout; reconnecting clients refetch current state."""
    def __init__(self):
        self.lock = Lock()
        self.subscribers = {}

    def subscribe(self, household_id):
        channel = queue.Queue(maxsize=32)
        with self.lock:
            self.subscribers.setdefault(household_id, set()).add(channel)
        return channel

    def unsubscribe(self, household_id, channel):
        with self.lock:
            group = self.subscribers.get(household_id, set())
            group.discard(channel)
            if not group:
                self.subscribers.pop(household_id, None)

    def publish(self, household_id, event):
        encoded = json.dumps(event, separators=(",", ":"))
        with self.lock:
            targets = list(self.subscribers.get(household_id, set()))
        for channel in targets:
            if channel.full():
                try:
                    channel.get_nowait()
                except queue.Empty:
                    pass
            try:
                channel.put_nowait(encoded)
            except queue.Full:
                pass


EVENTS = EventHub()


class ConflictError(Exception):
    """A write was based on an entity version that is no longer current."""


def can_create_member(actor_role, target_role):
    """Keep administrator creation and all member management owner-controlled."""
    if target_role == "owner" or not permissions.allowed(actor_role, "members.manage"):
        return False
    if actor_role == "owner":
        return target_role in {"admin", "adult", "child", "display"}
    if actor_role == "admin":
        return target_role in {"adult", "child", "display"}
    return False


def can_create_item(actor_role, kind):
    if kind not in KINDS:
        return False
    if kind == "task" and actor_role == "child":
        return permissions.allowed(actor_role, "task.create.self")
    action = {
        "event": "calendar.write", "task": "chores.manage", "shopping": "shopping.write",
        "meal": "meals.manage", "inventory": "inventory.manage", "recipe": "meals.manage",
        "announcement": "announcements.manage", "reward": "rewards.manage",
    }[kind]
    return permissions.allowed(actor_role, action)


def valid_mutation_id(value):
    if not isinstance(value, str) or len(value) != 36:
        return False
    try:
        return str(uuid.UUID(value)) == value
    except ValueError:
        return False


def rate_limited(key):
    return auth_limits.rate_limited(DB_PATH, key)


def record_login_failure(keys):
    auth_limits.record_failures(DB_PATH, keys)


def clear_rate_limit(key):
    auth_limits.clear(DB_PATH, key)


def connect():
    return database.LegacyConnection(DB_PATH)


def household_revision(household_id):
    with connect() as con:
        row = con.execute("SELECT revision FROM household_revisions WHERE household_id=?", (household_id,)).fetchone()
    return int(row[0]) if row else 0


def migrate():
    database.migrate(DB_PATH)


def new_id():
    return str(uuid.uuid4())


def pw_hash(password, salt=None):
    return security.hash_password(password, salt)


def verify_password(password, encoded):
    return security.verify_password(password, encoded)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def store_csrf(con, session_id_hash, token, household_id):
    token_hash = digest(token)
    con.execute("""INSERT OR IGNORE INTO csrf_tokens(session_id_hash,token_hash)
        SELECT ?,? WHERE EXISTS (SELECT 1 FROM sessions s JOIN users u ON u.id=s.user_id
            WHERE s.id_hash=? AND u.household_id=?)""",
        (session_id_hash, token_hash, session_id_hash, household_id))
    con.execute("""DELETE FROM csrf_tokens WHERE session_id_hash=?
        AND token_hash NOT IN (SELECT token_hash FROM csrf_tokens WHERE session_id_hash=?
            ORDER BY created_at DESC,token_hash DESC LIMIT 16)
        AND EXISTS (SELECT 1 FROM sessions s JOIN users u ON u.id=s.user_id
            WHERE s.id_hash=? AND u.household_id=?)""",
        (session_id_hash, session_id_hash, session_id_hash, household_id))


def valid_csrf(con, session_id_hash, token, household_id):
    token_hash = digest(token)
    return con.execute("""SELECT 1 FROM sessions s JOIN users u ON u.id=s.user_id
        LEFT JOIN csrf_tokens c ON c.session_id_hash=s.id_hash AND c.token_hash=?
        WHERE s.id_hash=? AND u.household_id=? AND (s.csrf_hash=? OR c.token_hash IS NOT NULL)""",
        (token_hash, session_id_hash, household_id, token_hash)).fetchone() is not None


def lookup_session(con, session_hash, now=None):
    """Resolve only unexpired sessions belonging to enabled accounts."""
    now = now or datetime.now(timezone.utc).isoformat()
    return con.execute("""SELECT s.id_hash,s.device_id,s.csrf_hash,s.parent_user_id,u.id,u.household_id,u.username,
        u.display_name,u.role,u.color,u.avatar_key,u.managed_profile,
        h.name household_name,h.timezone
        FROM sessions s JOIN users u ON u.id=s.user_id JOIN households h ON h.id=u.household_id
        WHERE s.id_hash=? AND s.expires_at>? AND u.disabled_at IS NULL""", (session_hash, now)).fetchone()


def list_items(con, household_id, kind, day=None):
    return con.execute("""SELECT i.id,i.kind,i.title,i.details,i.due_at,i.assigned_to,i.completed,i.value,i.version,i.created_at,
        u.display_name assigned_name,u.color assigned_color
        FROM items i LEFT JOIN users u ON u.id=i.assigned_to AND u.household_id=i.household_id
        WHERE i.household_id=? AND i.kind=? AND i.deleted_at IS NULL
        AND NOT EXISTS (SELECT 1 FROM chore_completions c WHERE c.id=i.id AND c.household_id=i.household_id)
        AND NOT EXISTS (SELECT 1 FROM announcement_settings a WHERE a.id=i.id AND a.household_id=i.household_id AND a.expires_on<?)
        ORDER BY i.completed,COALESCE(i.due_at,i.created_at),i.created_at DESC LIMIT 250""", (household_id, kind, day)).fetchall()


def complete_item(con, iid, household_id, actor_id, role, expected_version=None):
    item = con.execute("SELECT * FROM items WHERE id=? AND household_id=? AND deleted_at IS NULL", (iid, household_id)).fetchone()
    if not item:
        return None
    if item["kind"] not in {"task", "shopping"} or con.execute(
        "SELECT 1 FROM chore_completions WHERE household_id=? AND id=?", (household_id, iid),
    ).fetchone():
        raise PermissionError("This household record does not support completion.")
    if role == "display":
        raise PermissionError("This read-only display cannot change household data.")
    if item["kind"] == "task" and role == "child" and item["assigned_to"] not in (None, actor_id):
        raise PermissionError("You can only complete a task assigned to you.")
    if expected_version is not None and item["version"] != expected_version:
        raise ConflictError("This item changed on another device. Refresh and try again.")
    if not item["completed"]:
        con.execute("UPDATE items SET completed=1,version=version+1,updated_at=CURRENT_TIMESTAMP WHERE id=? AND household_id=? AND completed=0", (iid, household_id))
        if item["kind"] == "task" and item["value"] and item["assigned_to"]:
            con.execute("INSERT OR IGNORE INTO points_ledger(id,household_id,member_id,item_id,amount,reason) VALUES(?,?,?,?,?,'task.complete')", (new_id(),household_id,item["assigned_to"],iid,item["value"]))
        con.execute("INSERT INTO audit_log(id,household_id,actor_id,action,object_id) VALUES(?,?,?,'item.complete',?)", (new_id(),household_id,actor_id,iid))
    return con.execute("SELECT id,kind,title,details,due_at,assigned_to,completed,value,version FROM items WHERE id=? AND household_id=?", (iid, household_id)).fetchone()


class RequestContext:
    def __init__(self, request):
        self.request = request
        self.headers = request.headers
        self.session = None

    @staticmethod
    def json(status, data, extra_headers=None):
        return JSONResponse(data, status_code=status, headers=extra_headers)

    async def body(self, limit=32768):
        if self.headers.get("Transfer-Encoding"):
            raise HTTPException(400, "Transfer-encoded requests are not supported.")
        data = bytearray()
        async for chunk in self.request.stream():
            if len(data) + len(chunk) > limit:
                raise HTTPException(413, "Request is too large.")
            data.extend(chunk)
        try:
            object_value = json.loads(data or b"{}")
        except (ValueError, RecursionError):
            raise HTTPException(400, "Expected a JSON object.") from None
        if not isinstance(object_value, dict):
            raise HTTPException(400, "Expected a JSON object.")
        return object_value

    def origin_ok(self):
        origin = self.headers.get("Origin")
        if not origin:
            return True
        host = self.headers.get("Host", "")
        parsed = urlparse(origin)
        return parsed.netloc == host and parsed.scheme in {"http", "https"}

    def csrf_ok(self, csrf):
        if not isinstance(csrf, str) or not csrf or not self.session:
            return False
        with connect() as con:
            return valid_csrf(con, self.session["id_hash"], csrf, self.session["household_id"])

    def auth(self):
        token = self.request.cookies.get(COOKIE)
        if token:
            with connect() as con:
                self.session = lookup_session(con, digest(token))
        return self.session

    def read(self):
        path = self.request.url.path
        try:
            if path == "/api/health":
                return self.json(200, {"ok": True, "service": "Household Six"})
            if path == "/api/setup-state":
                with connect() as con:
                    exists = con.execute("SELECT 1 FROM households LIMIT 1").fetchone() is not None
                return self.json(200, {"initialized": exists})
            if path == "/api/me":
                user = self.auth()
                if not user:
                    return self.json(200, {"user": None})
                csrf = secrets.token_urlsafe(32)
                with connect() as con:
                    store_csrf(con, user["id_hash"], csrf, user["household_id"])
                    con.execute("""UPDATE sessions SET csrf_hash=? WHERE id_hash=? AND user_id=?
                        AND EXISTS (SELECT 1 FROM users u WHERE u.id=sessions.user_id AND u.household_id=?)""",
                        (digest(csrf), user["id_hash"], user["id"], user["household_id"]))
                return self.json(200, {"user": self.user_json(user), "csrf": csrf})
            user = self.auth()
            if not user:
                return self.json(401, {"error": "Sign in to continue."})
            if path == "/api/members":
                require_permission(user, "members.read")
                show_disabled = permissions.allowed(user["role"], "members.access.manage")
                with connect() as con:
                    rows = con.execute("""SELECT id,display_name,role,color,avatar_key,managed_profile,disabled_at
                        FROM users WHERE household_id=? AND (?=1 OR disabled_at IS NULL) ORDER BY created_at""",
                        (user["household_id"], int(show_disabled))).fetchall()
                return self.json(200, {"members": [dict(r) for r in rows]})
            if path == "/api/sessions":
                require_permission(user, "sessions.manage.self")
                target_id = self.request.path_params.get("target_id")
                return self.json(200, {"sessions": accounts.list_sessions(
                    database.engine(DB_PATH), user, current_id=user["device_id"]
                )})
            if path == "/api/items":
                kind = self.request.query_params.get("kind", "")
                if kind not in KINDS:
                    return self.json(400, {"error": "Choose a supported household list."})
                require_permission(user, {
                    "event": "calendar.read", "task": "chores.read", "shopping": "shopping.read",
                    "meal": "meals.read", "inventory": "inventory.read", "recipe": "meals.read",
                    "announcement": "announcements.read", "reward": "rewards.read",
                }[kind])
                if kind == "announcement":
                    return self.json(200, announcements.load(database.engine(DB_PATH), user))
                with connect() as con:
                    rows = list_items(con, user["household_id"], kind, announcements.current_day(user))
                return self.json(200, {"items": [dict(r) for r in rows]})
            if path == "/api/summary":
                if user["role"] == "display":
                    return self.json(200, {"counts": {}, "members": []})
                with connect() as con:
                    rows = con.execute("SELECT kind,COUNT(*) total,SUM(CASE WHEN completed=0 THEN 1 ELSE 0 END) open FROM items WHERE household_id=? AND deleted_at IS NULL GROUP BY kind", (user["household_id"],)).fetchall()
                    balances = con.execute("SELECT member_id,SUM(amount) balance FROM points_ledger WHERE household_id=? GROUP BY member_id", (user["household_id"],)).fetchall()
                    members = con.execute("SELECT id,display_name,role,color FROM users WHERE household_id=?", (user["household_id"],)).fetchall()
                counts = {r["kind"]: {"total": r["total"], "open": r["open"]} for r in rows}
                visible_announcements = announcements.load(database.engine(DB_PATH), user)["items"]
                counts["announcement"] = {"total": len(visible_announcements),
                                           "open": sum(not item["acknowledged"] for item in visible_announcements)}
                return self.json(200, {"counts": counts, "members": [dict(m, points=next((b["balance"] for b in balances if b["member_id"] == m["id"]), 0)) for m in members]})
            if path == "/api/events":
                return self.event_stream(user)
            return self.json(404, {"error": "Page not found."})
        except DomainError as exc:
            return self.json(exc.status, {"error": exc.public_message})
        except Exception:
            return self.json(500, {"error": "Request could not be completed.", "requestId": new_id()})

    def user_json(self, user):
        parent_user_id = user["parent_user_id"] if "parent_user_id" in user.keys() else None
        return {"id": user["id"], "householdId": user["household_id"], "username": user["username"], "displayName": user["display_name"],
                "role": user["role"], "color": user["color"], "avatar": user["avatar_key"],
                "household": user["household_name"], "timezone": user["timezone"],
                "managedProfile": bool(user["managed_profile"]),
                "canReturnToParent": bool(parent_user_id)}

    def event_stream(self, user):
        household_id = user["household_id"]
        session_hash = user["id_hash"]
        resume_header = self.request.headers.get("last-event-id")
        try:
            resume_revision = int(resume_header) if resume_header is not None else None
            if resume_revision is not None and not 0 <= resume_revision < 2**63:
                resume_revision = None
        except ValueError:
            resume_revision = None

        def still_signed_in():
            with connect() as con:
                current = lookup_session(con, session_hash)
                return current and current["id"] == user["id"] and current["household_id"] == household_id

        async def events():
            channel = EVENTS.subscribe(household_id)
            try:
                yield "retry: 3000\n\n"
                if not await run_in_threadpool(still_signed_in):
                    return
                current_revision = await run_in_threadpool(household_revision, household_id)
                last_sent_revision = current_revision
                if resume_header is not None and resume_revision != current_revision:
                    payload = json.dumps({"kind": "sync", "revision": current_revision}, separators=(",", ":"))
                    yield f"id: {current_revision}\nevent: household-change\ndata: {payload}\n\n"
                heartbeat = time.monotonic() + 15
                revision_check = time.monotonic() + 2
                session_check = time.monotonic() + 2
                while True:
                    now = time.monotonic()
                    if now >= session_check:
                        if not await run_in_threadpool(still_signed_in):
                            return
                        session_check = time.monotonic() + 2
                    if now >= heartbeat:
                        yield ": heartbeat\n\n"
                        heartbeat = time.monotonic() + 15
                    try:
                        payload = channel.get_nowait()
                    except queue.Empty:
                        await asyncio.sleep(.15)
                        if time.monotonic() >= revision_check:
                            current_revision = await run_in_threadpool(household_revision, household_id)
                            if current_revision > last_sent_revision:
                                if not await run_in_threadpool(still_signed_in):
                                    return
                                data = json.dumps({"kind": "sync", "revision": current_revision}, separators=(",", ":"))
                                yield f"id: {current_revision}\nevent: household-change\ndata: {data}\n\n"
                                last_sent_revision = current_revision
                            revision_check = time.monotonic() + 2
                        continue
                    if not await run_in_threadpool(still_signed_in):
                        return
                    current_revision = await run_in_threadpool(household_revision, household_id)
                    data = payload if current_revision > last_sent_revision else json.dumps(
                        {"kind": "sync", "revision": current_revision}, separators=(",", ":"))
                    yield f"id: {current_revision}\nevent: household-change\ndata: {data}\n\n"
                    last_sent_revision = max(last_sent_revision, current_revision)
                    revision_check = time.monotonic() + 2
            finally:
                EVENTS.unsubscribe(household_id, channel)

        return StreamingResponse(events(), media_type="text/event-stream", headers={
            "X-Accel-Buffering": "no", "Cache-Control": "no-cache, no-transform",
        })

    def write(self, data):
        path = self.request.url.path
        operation = self.request.scope["route"].name
        try:
            if path == "/api/setup":
                return self.setup(data)
            if path == "/api/login":
                return self.login(data)
            if path == "/api/invitations/redeem":
                return self.redeem_invitation(data)
            user = self.auth()
            if not user:
                return self.json(401, {"error": "Sign in to continue."})
            if user["role"] == "display" and path not in {"/api/logout"}:
                return self.json(403, {"error": "This read-only display cannot change household data."})
            if not self.csrf_ok(data.get("csrf")):
                return self.json(403, {"error": "Refresh the page and try again."})
            enforce_specialized_write_permission(operation, user, data)
            if path == "/api/logout":
                with connect() as con:
                    con.execute("""DELETE FROM sessions WHERE id_hash=? AND user_id=?
                        AND EXISTS (SELECT 1 FROM users u WHERE u.id=sessions.user_id AND u.household_id=?)""",
                        (user["id_hash"], user["id"], user["household_id"]))
                response = Response(status_code=204)
                response.delete_cookie(COOKIE, httponly=True, samesite="strict", secure=secure_cookie())
                return response
            if path == "/api/items":
                return self.create_item(user, data)
            if path.startswith("/api/items/") and path.endswith("/complete"):
                return self.complete_item(user, self.request.path_params["item_id"], data)
            if path == "/api/members":
                return self.create_member(user, data)
            if operation == "members.managed.create":
                if set(data) - {"csrf", "displayName", "color", "avatar"}:
                    raise DomainError(422, "Check the managed profile fields and try again.")
                result = accounts.create_managed_child(database.engine(DB_PATH), user,
                    data.get("displayName"), data.get("color", "#78937D"), data.get("avatar", "person"))
                EVENTS.publish(user["household_id"], {"kind": "member", "action": "managed.created"})
                return self.json(201, result)
            if operation == "invitations.create":
                if set(data) - {"csrf", "role"}:
                    raise DomainError(422, "Check the invitation fields and try again.")
                return self.json(201, accounts.create_invitation(
                    database.engine(DB_PATH), user, data.get("role")))
            if operation == "invitations.revoke":
                return self.json(200, accounts.revoke_invitation(
                    database.engine(DB_PATH), user, self.request.path_params.get("invitation_id")))
            if operation == "parent-pin.update":
                if set(data) - {"csrf", "pin"}:
                    raise DomainError(422, "Check the parent PIN fields and try again.")
                return self.json(200, accounts.set_parent_pin(
                    database.engine(DB_PATH), user, data.get("pin")))
            if operation == "profiles.switch":
                if set(data) - {"csrf", "targetId", "returnToParent", "pin"}:
                    raise DomainError(422, "Check the profile switch fields and try again.")
                returning = data.get("returnToParent", False)
                if type(returning) is not bool or (returning and data.get("targetId") is not None):
                    raise DomainError(422, "Choose a managed profile or return to the linked adult.")
                target_id = None if returning else data.get("targetId")
                if not returning and (not isinstance(target_id, str) or not target_id):
                    raise DomainError(422, "Choose a managed profile.")
                accounts.switch_profile(database.engine(DB_PATH), user, user["id_hash"],
                                        target_id, data.get("pin"))
                csrf = secrets.token_urlsafe(32)
                session_hash = user["id_hash"]
                with connect() as con:
                    con.execute("""DELETE FROM csrf_tokens WHERE session_id_hash=?
                        AND EXISTS (SELECT 1 FROM sessions s JOIN users u ON u.id=s.user_id
                            WHERE s.id_hash=csrf_tokens.session_id_hash AND u.household_id=?)""",
                        (session_hash, user["household_id"]))
                    con.execute("""UPDATE sessions SET csrf_hash=? WHERE id_hash=?
                        AND EXISTS (SELECT 1 FROM users u WHERE u.id=sessions.user_id AND u.household_id=?)""",
                        (digest(csrf), session_hash, user["household_id"]))
                    store_csrf(con, session_hash, csrf, user["household_id"])
                    current = lookup_session(con, session_hash)
                if not current:
                    raise DomainError(401, "Sign in to continue.")
                EVENTS.publish(user["household_id"], {"kind": "member", "action": "profile.switched"})
                return self.json(200, {"user": self.user_json(current), "csrf": csrf})
            if operation == "reminders.create":
                status, reminder = notifications.create_reminder(database.engine(DB_PATH), user,
                    {key: value for key, value in data.items() if key != "csrf"})
                EVENTS.publish(user["household_id"], {"kind": "notification", "action": "reminder.created"})
                return self.json(status, reminder)
            if operation == "reminders.cancel":
                result = notifications.cancel_reminder(database.engine(DB_PATH), user,
                    self.request.path_params.get("reminder_id"),
                    {key: value for key, value in data.items() if key != "csrf"})
                EVENTS.publish(user["household_id"], {"kind": "notification", "action": "reminder.cancelled"})
                return self.json(200, result)
            if operation == "reminders.update":
                result = notifications.update_reminder(database.engine(DB_PATH), user,
                    self.request.path_params.get("reminder_id"),
                    {key: value for key, value in data.items() if key != "csrf"})
                EVENTS.publish(user["household_id"], {"kind": "notification", "action": "reminder.updated"})
                return self.json(200, result)
            if operation == "notifications.preferences.update":
                result = notifications.set_preferences(database.engine(DB_PATH), user,
                    {key: value for key, value in data.items() if key != "csrf"})
                return self.json(200, result)
            if operation == "dashboard.preferences.update.self":
                result = dashboard.update_preferences(database.engine(DB_PATH), user,
                    {key: value for key, value in data.items() if key != "csrf"})
                return self.json(200, result)
            if operation == "display.preferences.update":
                result = dashboard.update_wall_preferences(database.engine(DB_PATH), user,
                    {key: value for key, value in data.items() if key != "csrf"})
                EVENTS.publish(user["household_id"], {"kind": "display", "action": "preferences.updated"})
                return self.json(200, result)
            if operation == "notifications.read":
                if set(data) - {"csrf"}:
                    raise DomainError(422, "Check the notification request and try again.")
                return self.json(200, notifications.mark_read(database.engine(DB_PATH), user,
                    self.request.path_params.get("notification_id")))
            if operation == "members.profile.update":
                result = accounts.update_profile(database.engine(DB_PATH), user,
                                                 data.get("targetId"),
                                                 {key: value for key, value in data.items() if key != "targetId"})
                EVENTS.publish(user["household_id"], {"kind": "member", "action": "profile.updated"})
                return self.json(200, result)
            if operation == "members.status.update":
                result = accounts.set_disabled(database.engine(DB_PATH), user,
                                               data.get("targetId"), data.get("disabled"))
                EVENTS.publish(user["household_id"], {"kind": "member", "action": "status.updated"})
                return self.json(200, result)
            if operation == "members.password.reset":
                result = accounts.reset_password(database.engine(DB_PATH), user,
                                                 data.get("targetId"), data.get("newPassword"))
                EVENTS.publish(user["household_id"], {"kind": "member", "action": "password.reset"})
                return self.json(200, result)
            if operation == "sessions.revoke":
                require_permission(user, "sessions.manage.self")
                result = accounts.revoke_session(database.engine(DB_PATH), user,
                                                 data.get("deviceId"), user["device_id"])
                response = self.json(200, result)
                if result["current"]:
                    response.delete_cookie(COOKIE, httponly=True, samesite="strict", secure=secure_cookie())
                return response
            if operation == "sessions.list.household":
                result = accounts.list_sessions(database.engine(DB_PATH), user,
                                                target_id=data.get("targetId"), current_id=user["device_id"])
                return self.json(200, {"sessions": result})
            if path == "/api/password":
                require_permission(user, "password.change.self")
                if user["managed_profile"]:
                    raise DomainError(403, "Managed child passwords are controlled by an adult.")
                return self.change_password(user, data)
            return self.json(404, {"error": "That action is not available."})
        except DomainError as exc:
            return self.json(exc.status, {"error": exc.public_message})
        except ValueError:
            return self.json(400, {"error": "Check the request fields and try again."})
        except Exception:
            return self.json(500, {"error": "Request could not be completed.", "requestId": new_id()})

    def setup(self, data):
        username = self.clean(data.get("username"), 40)
        password = data.get("password", "")
        display = self.clean(data.get("displayName"), 70)
        household = self.clean(data.get("household"), 70)
        if not username or len(username) < 3 or not display or not household:
            raise DomainError(400, "Enter a household, your name, and a username with at least 3 characters.")
        if not isinstance(password, str) or len(password) < 12 or len(password) > 200:
            raise DomainError(400, "Choose a password between 12 and 200 characters.")
        timezone_name = os.environ.get("HOUSEHOLD_TIMEZONE", "America/Chicago")
        try:
            ZoneInfo(timezone_name)
        except (ZoneInfoNotFoundError, ValueError):
            raise DomainError(400, "The configured household timezone is invalid.") from None
        con = connect()
        try:
            con.execute("BEGIN IMMEDIATE")
            if con.execute("SELECT 1 FROM households LIMIT 1").fetchone():
                con.rollback()
                return self.json(409, {"error": "Initial setup has already been completed."})
            hid, uid = new_id(), new_id()
            con.execute("INSERT INTO households(id,name,timezone) VALUES(?,?,?)", (hid, household, timezone_name))
            con.execute("INSERT INTO users(id,household_id,username,password_hash,display_name,role) VALUES(?,?,?,?,?,'owner')", (uid,hid,username,pw_hash(password),display))
            con.commit()
        finally:
            con.close()
        return self.open_session(uid)

    def login(self, data):
        username = self.clean(data.get("username"), 40)
        password = data.get("password", "")
        if not username or not isinstance(password, str) or len(password) > 200:
            return self.json(400, {"error": "Enter your username and password."})
        ip_key = "ip:" + (self.request.client.host if self.request.client else "local")
        throttle_key = "user:" + username.casefold()
        if rate_limited(ip_key) or rate_limited(throttle_key):
            return self.json(429, {"error": "Too many attempts. Wait a few minutes, then try again."})
        with connect() as con:
            row = con.execute("SELECT id,password_hash,disabled_at,managed_profile FROM users WHERE username=? COLLATE NOCASE LIMIT 1", (username,)).fetchone()
        if not row or row["disabled_at"] or row["managed_profile"] or not verify_password(password, row["password_hash"]):
            record_login_failure([(ip_key, 24),(throttle_key, 8)])
            time.sleep(.15)
            return self.json(401, {"error": "Username or password did not match."})
        clear_rate_limit(throttle_key)
        return self.open_session(row["id"])

    def open_session(self, uid):
        token, csrf = secrets.token_urlsafe(36), secrets.token_urlsafe(32)
        expiry = datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)
        with connect() as con:
            user = con.execute("""SELECT u.*,h.name household_name,h.timezone FROM users u
                JOIN households h ON h.id=u.household_id WHERE u.id=?""", (uid,)).fetchone()
            if not user:
                raise DomainError(401, "Sign in to continue.")
            con.execute("INSERT INTO sessions(id_hash,device_id,user_id,csrf_hash,expires_at) VALUES(?,?,?,?,?)", (digest(token),new_id(),uid,digest(csrf),expiry.isoformat()))
            store_csrf(con, digest(token), csrf, user["household_id"])
            con.execute("INSERT INTO audit_log(id,household_id,actor_id,action) VALUES(?,?,?,'session.login')", (new_id(),user["household_id"],uid))
        response = self.json(200, {"user": self.user_json(user), "csrf": csrf})
        response.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True,
                            samesite="strict", secure=secure_cookie())
        return response

    def redeem_invitation(self, data):
        if set(data) - {"code", "username", "displayName", "password", "color", "avatar"}:
            return self.json(422, {"error": "Check the invitation and account details."})
        code = data.get("code")
        ip_key = "invitation-ip:" + (self.request.client.host if self.request.client else "local")
        code_key = "invitation-code:" + digest(code) if isinstance(code, str) and len(code) <= 128 else ip_key
        if rate_limited(ip_key) or rate_limited(code_key):
            return self.json(429, {"error": "Too many attempts. Wait before trying another invitation."})
        try:
            member = accounts.redeem_invitation(database.engine(DB_PATH), code,
                data.get("username"), data.get("displayName"), data.get("password"),
                data.get("color", "#78937D"), data.get("avatar", "person"))
        except DomainError as exc:
            if exc.status == 404:
                record_login_failure([(ip_key, 20), (code_key, 5)])
                time.sleep(.15)
                return self.json(404, {"error": "This invitation is invalid or expired."})
            return self.json(exc.status, {"error": exc.public_message})
        return self.open_session(member["id"])

    def create_member(self, user, data):
        if user["role"] not in {"owner", "admin"}:
            return self.json(403, {"error": "Only household owners and administrators can add members."})
        name = self.clean(data.get("displayName"), 70)
        username = self.clean(data.get("username"), 40)
        role = data.get("role")
        password = data.get("password", "")
        color = data.get("color", "#78937D")
        if not name or not username or len(username) < 3:
            raise DomainError(400, "Enter a name and username with at least 3 characters.")
        if not isinstance(role, str) or role not in {"admin", "adult", "child", "display"}:
            raise DomainError(400, "Choose an available member role.")
        if not can_create_member(user["role"], role):
            return self.json(403, {"error": "You are not allowed to add that household role."})
        if not isinstance(password, str) or len(password) > 200 or (role != "child" or password) and len(password) < 12:
            raise DomainError(400, "Choose a password between 12 and 200 characters.")
        if not isinstance(color, str) or color not in COLORS:
            color = "#78937D"
        uid = new_id()
        try:
            with connect() as con:
                con.execute("INSERT INTO users(id,household_id,username,password_hash,display_name,role,color) VALUES(?,?,?,?,?,?,?)", (uid,user["household_id"],username,pw_hash(password or secrets.token_urlsafe(24)),name,role,color))
                con.execute("INSERT INTO audit_log(id,household_id,actor_id,action,object_id) VALUES(?,?,?,'member.create',?)", (new_id(),user["household_id"],user["id"],uid))
        except sqlite3.IntegrityError:
            raise DomainError(400, "That username is already in use.")
        EVENTS.publish(user["household_id"], {"kind": "member", "id": uid, "action": "created"})
        return self.json(201, {"id": uid, "displayName": name, "role": role, "color": color})

    def change_password(self, user, data):
        current = data.get("currentPassword", "")
        password = data.get("newPassword", "")
        if not isinstance(password, str) or len(password) < 12 or len(password) > 200:
            raise DomainError(400, "Choose a password between 12 and 200 characters.")
        with connect() as con:
            row = con.execute("SELECT password_hash FROM users WHERE id=? AND household_id=?", (user["id"],user["household_id"])).fetchone()
            if not row or not isinstance(current, str) or len(current) > 200 or not verify_password(current, row["password_hash"]):
                return self.json(400, {"error": "Current password did not match."})
            con.execute("UPDATE users SET password_hash=? WHERE id=? AND household_id=?", (pw_hash(password),user["id"],user["household_id"]))
            con.execute("""DELETE FROM sessions WHERE user_id=? AND id_hash<>
                ? AND EXISTS (SELECT 1 FROM users u WHERE u.id=sessions.user_id AND u.household_id=?)""",
                (user["id"], user["id_hash"], user["household_id"]))
            con.execute("INSERT INTO audit_log(id,household_id,actor_id,action) VALUES(?,?,?,'account.password.change')", (new_id(),user["household_id"],user["id"]))
        return self.json(200, {"ok": True})

    def create_item(self, user, data):
        kind = data.get("kind")
        title = self.clean(data.get("title"), 120)
        details = self.clean(data.get("details", ""), 1000)
        due = self.clean(data.get("dueAt", ""), 40) or None
        assigned = self.clean(data.get("assignedTo", ""), 40) or (user["id"] if kind == "task" and user["role"] == "child" else None)
        value = data.get("points", 0)
        if not isinstance(kind, str) or kind not in KINDS or not title:
            raise DomainError(400, "Choose a list and provide a title.")
        if not can_create_item(user["role"], kind):
            return self.json(403, {"error": "This account cannot create that household record."})
        if due:
            try:
                datetime.fromisoformat(due.replace("Z", "+00:00"))
            except ValueError:
                raise DomainError(400, "Enter a valid date or date and time.")
        if type(value) is not int or value < 0 or value > 10000:
            raise DomainError(400, "Points must be a whole number from 0 to 10,000.")
        if kind == "task" and value and user["role"] not in PRIVILEGED:
            return self.json(403, {"error": "Only an adult can assign points to a task."})
        if kind == "task" and user["role"] == "child" and assigned not in (None, user["id"]):
            return self.json(403, {"error": "You can only create tasks assigned to yourself."})
        household, actor = user["household_id"], user["id"]
        key = self.clean(data.get("idempotencyKey", ""), 80) or None
        with database.engine(DB_PATH).connect() as con:
            con.exec_driver_sql("BEGIN IMMEDIATE")
            mutation = Mutation(con, user, "item.create", data, kind) if "mutationId" in data else None
            entity = mutation.replay_id if mutation else None
            fields = {"h": household, "actor": actor, "kind": kind, "title": title,
                      "details": details, "due": due, "assigned": assigned, "value": value, "key": key}
            if not entity and key:
                prior = row(con, "SELECT * FROM items WHERE household_id=:h AND idempotency_key=:key", **fields)
                if prior:
                    check = {"created_by": actor, "kind": kind, "title": title, "details": details,
                             "due_at": due, "assigned_to": assigned, "value": value}
                    if any(prior[name] != original for name, original in check.items()):
                        return self.json(409, {"error": "This request conflicts with a previous change."})
                    entity = prior["id"]
            if entity:
                existing = row(con, """SELECT id,kind,title,details,due_at,assigned_to,completed,value,version
                    FROM items WHERE id=:id AND household_id=:h AND deleted_at IS NULL""", h=household, id=entity)
                if not existing:
                    return self.json(404, {"error": "That household item was not found."})
                return self.json(201, dict(existing))
            if assigned and not row(con, "SELECT 1 FROM users WHERE id=:assigned AND household_id=:h AND disabled_at IS NULL", **fields):
                raise DomainError(400, "Choose a member in this household.")
            iid = new_id()
            statement(con, """INSERT INTO items(id,household_id,kind,title,details,due_at,assigned_to,value,idempotency_key,created_by)
                VALUES(:id,:h,:kind,:title,:details,:due,:assigned,:value,:key,:actor)""", id=iid, **fields)
            if mutation:
                mutation.finish(iid, 1)
            else:
                statement(con, """INSERT INTO audit_log(id,household_id,actor_id,action,object_id)
                    VALUES(:audit,:h,:actor,'item.create',:id)""", audit=new_id(), id=iid, **fields)
            con.commit()
        EVENTS.publish(household, {"kind": kind, "id": iid, "action": "created"})
        return self.json(201, {"id": iid, "kind": kind, "title": title, "details": details, "due_at": due,
                               "assigned_to": assigned, "completed": 0, "value": value, "version": 1})

    def complete_item(self, user, iid, data):
        if "memberId" in data and data["memberId"] != user["id"]:
            return self.json(403, {"error": "Sign in as the member who queued this completion."})
        expected = data.get("expectedVersion")
        mutation_id = data.get("mutationId")
        if not isinstance(expected, int) or isinstance(expected, bool) or expected < 1:
            return self.json(422, {"error": "Refresh this item before completing it."})
        if not valid_mutation_id(mutation_id):
            return self.json(422, {"error": "This completion request is invalid."})
        con = connect()
        try:
            con.execute("BEGIN IMMEDIATE")
            receipt = con.execute("SELECT actor_id,operation,entity_id FROM mutation_receipts WHERE household_id=? AND mutation_id=?", (user["household_id"], mutation_id)).fetchone()
            if receipt:
                if receipt["actor_id"] != user["id"] or receipt["operation"] != "item.complete" or receipt["entity_id"] != iid:
                    con.rollback()
                    return self.json(409, {"error": "This queued change conflicts with another operation."})
                current = con.execute("SELECT id,kind,title,details,due_at,assigned_to,completed,value,version FROM items WHERE id=? AND household_id=? AND deleted_at IS NULL", (iid,user["household_id"])).fetchone()
                if not current:
                    con.rollback()
                    return self.json(404, {"error": "That household item was not found."})
                result = dict(current)
                con.commit()
                return self.json(200, result)
            updated = complete_item(con,iid,user["household_id"],user["id"],user["role"],expected_version=expected)
            if not updated:
                con.rollback()
                return self.json(404, {"error": "That household item was not found."})
            result = dict(updated)
            con.execute("INSERT INTO mutation_receipts(household_id,mutation_id,actor_id,operation,entity_id,result_version) VALUES(?,?,?,'item.complete',?,?)", (user["household_id"],mutation_id,user["id"],iid,result["version"]))
            con.commit()
            EVENTS.publish(user["household_id"], {"kind": updated["kind"], "id": iid, "action": "completed"})
            return self.json(200, result)
        except ConflictError:
            con.rollback()
            return self.json(409, {"error": "This item changed on another device. Refresh and try again."})
        except PermissionError:
            con.rollback()
            return self.json(403, {"error": "This account cannot complete that item."})
        finally:
            con.close()

    def clean(self, value, limit):
        if not isinstance(value, str):
            return ""
        value = " ".join(value.replace("\x00", "").split())
        if len(value) > limit:
            raise DomainError(400, f"Text must be {limit} characters or fewer.")
        return value


def secure_cookie():
    return os.environ.get("APP_URL", "https://localhost").startswith("https://")


def calendar_subscriptions_enabled():
    return bool(calendar_ics_subscriptions_enabled() or calendar_caldav_subscriptions_enabled())


def calendar_ics_subscriptions_enabled():
    return os.environ.get("CALENDAR_ICS_SUBSCRIPTIONS_ENABLED", "false").strip().lower() == "true"


def calendar_caldav_subscriptions_enabled():
    if os.environ.get("CALENDAR_CALDAV_ENABLED", "false").strip().lower() != "true":
        return False
    encoded = os.environ.get("CALDAV_CREDENTIALS_KEY", "")
    try:
        return len(bytes.fromhex(encoded)) == 32
    except (TypeError, ValueError):
        return False


def calendar_caldav_bidirectional_enabled():
    return (calendar_caldav_subscriptions_enabled()
            and os.environ.get("CALENDAR_CALDAV_BIDIRECTIONAL_ENABLED", "false").strip().lower() == "true")


def calendar_google_subscriptions_enabled():
    return calendar_providers.provider_configuration("google") is not None


def calendar_microsoft_subscriptions_enabled():
    return calendar_providers.provider_configuration("microsoft") is not None


def calendar_subscription_sources_enabled():
    sources = set()
    if calendar_ics_subscriptions_enabled():
        sources.add("ics")
    if calendar_caldav_subscriptions_enabled():
        sources.add("caldav")
    if calendar_google_subscriptions_enabled():
        sources.add("google")
    if calendar_microsoft_subscriptions_enabled():
        sources.add("microsoft")
    return sources


@asynccontextmanager
async def lifespan(_):
    await run_in_threadpool(migrate)
    await run_in_threadpool(budget.reconcile_bill_reminders, database.engine(DB_PATH))
    await run_in_threadpool(devotional.reconcile_plan_reminders, database.engine(DB_PATH))
    stop = await run_in_threadpool(assistant.start_worker, database.engine(DB_PATH)) if assistant.enabled() else None
    reminder_stop = await run_in_threadpool(notifications.start_worker, database.engine(DB_PATH),
        on_delivery=lambda household: EVENTS.publish(household, {"kind": "notification", "action": "delivered"}))
    allowance_stop = await run_in_threadpool(allowance.start_worker, database.engine(DB_PATH),
        on_credit=lambda household: EVENTS.publish(household, {"kind": "allowance", "action": "credited"}))
    calendar_subscription_stop = await run_in_threadpool(
        calendar_subscriptions.start_worker, database.engine(DB_PATH),
        enabled=bool(calendar_subscription_sources_enabled()), allowed_sources=calendar_subscription_sources_enabled(),
        outbound_enabled=calendar_caldav_bidirectional_enabled())
    try:
        if MCP_HTTP_SERVER is None:
            yield
        else:
            async with MCP_HTTP_SERVER.session_manager.run():
                yield
    finally:
        if stop:
            stop.set()
        reminder_stop.set()
        allowance_stop.set()
        if calendar_subscription_stop:
            calendar_subscription_stop.set()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
MCP_HTTP_SERVER = None

if os.environ.get("MCP_ENABLED", "false").lower() == "true" and os.environ.get(
        "MCP_HTTP_ENABLED", "false").lower() == "true":
    from starlette.routing import Route
    from app import private_mcp

    site = urlparse(os.environ.get("APP_URL", "https://localhost"))
    if (site.scheme not in {"http", "https"} or not site.netloc or site.username is not None
            or site.password is not None or site.path not in ("", "/") or site.query or site.fragment):
        raise ValueError("APP_URL must provide the trusted origin for the optional MCP HTTP endpoint.")
    default_host = site.netloc
    default_origin = f"{site.scheme}://{site.netloc}"
    hosts_value = os.environ.get("MCP_HTTP_ALLOWED_HOSTS", "").strip() or default_host
    origins_value = os.environ.get("MCP_HTTP_ALLOWED_ORIGINS", "").strip() or default_origin
    hosts = [item.strip() for item in hosts_value.split(",") if item.strip()]
    origins = [item.strip() for item in origins_value.split(",") if item.strip()]
    request_limit = int(os.environ.get("MCP_HTTP_REQUESTS_PER_MINUTE", "120"))
    MCP_HTTP_SERVER, mcp_http_endpoint = private_mcp.create_http_application(
        database.engine(DB_PATH), allowed_hosts=hosts, allowed_origins=origins,
        requests_per_minute=request_limit,
    )
    app.router.routes.insert(0, Route("/mcp", mcp_http_endpoint, methods=["GET", "POST", "DELETE"]))


@app.middleware("http")
async def security_headers(request, call_next):
    try:
        response = await call_next(request)
    except Exception:
        response = JSONResponse({"error": "Request could not be completed.", "requestId": new_id()}, status_code=500)
    response.headers.setdefault("Cache-Control", "no-store")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    pdf_preview = (request.method == "GET" and response.status_code == 200
        and request.url.path.startswith("/api/documents/") and request.url.path.endswith("/preview")
        and response.headers.get("Content-Type", "").split(";", 1)[0] == "application/pdf")
    response.headers["X-Frame-Options"] = "SAMEORIGIN" if pdf_preview else "DENY"
    response.headers.setdefault("Content-Security-Policy", (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    ))
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    return response


@app.exception_handler(HTTPException)
async def http_error(_, error):
    return JSONResponse({"error": error.detail}, status_code=error.status_code, headers=error.headers)


def read_api(request: Request):
    return RequestContext(request).read()


async def write_api(request: Request):
    context = RequestContext(request)
    if not context.origin_ok():
        return context.json(403, {"error": "Request origin was not accepted."})
    try:
        data = await context.body()
    except OSError:
        return context.json(400, {"error": "The request could not be read."})
    return await run_in_threadpool(context.write, data)


for path in ("/health", "/setup-state", "/me", "/members", "/items", "/summary", "/events", "/sessions"):
    app.add_api_route("/api" + path, read_api, methods=["GET"])

for path in ("/setup", "/login", "/logout", "/items", "/items/{item_id}/complete", "/members", "/password"):
    app.add_api_route("/api" + path, write_api, methods=["POST"])
app.add_api_route("/api/members/profile", write_api, methods=["PUT"], name="members.profile.update")
app.add_api_route("/api/members/status", write_api, methods=["POST"], name="members.status.update")
app.add_api_route("/api/members/password/reset", write_api, methods=["POST"], name="members.password.reset")
app.add_api_route("/api/sessions/revoke", write_api, methods=["POST"], name="sessions.revoke")
app.add_api_route("/api/sessions/list", write_api, methods=["POST"], name="sessions.list.household")
app.add_api_route("/api/members/managed-child", write_api, methods=["POST"], name="members.managed.create")
app.add_api_route("/api/invitations", write_api, methods=["POST"], name="invitations.create")
app.add_api_route("/api/invitations/{invitation_id}", write_api, methods=["DELETE"], name="invitations.revoke")
app.add_api_route("/api/invitations/redeem", write_api, methods=["POST"], name="invitations.redeem")
app.add_api_route("/api/parent-pin", write_api, methods=["PUT"], name="parent-pin.update")
app.add_api_route("/api/profiles/switch", write_api, methods=["POST"], name="profiles.switch")
app.add_api_route("/api/reminders", write_api, methods=["POST"], name="reminders.create")
app.add_api_route("/api/reminders/{reminder_id}", write_api, methods=["DELETE"], name="reminders.cancel")
app.add_api_route("/api/reminders/{reminder_id}", write_api, methods=["PUT"], name="reminders.update")
app.add_api_route("/api/notifications/preferences", write_api, methods=["PUT"], name="notifications.preferences.update")
app.add_api_route("/api/notifications/{notification_id}/read", write_api, methods=["POST"], name="notifications.read")


@app.get("/api/invitations")
def invitations_read(request: Request):
    user = authorized(RequestContext(request))
    require_permission(user, "invitations.manage")
    return {"invitations": accounts.list_invitations(database.engine(DB_PATH), user)}


@app.get("/api/parent-pin/status")
def parent_pin_status_read(request: Request):
    user = authorized(RequestContext(request))
    require_permission(user, "parent_pin.manage")
    return accounts.parent_pin_status(database.engine(DB_PATH), user)


@app.get("/api/notifications")
def notifications_read(request: Request):
    user = authorized(RequestContext(request))
    require_permission(user, "notifications.read.self")
    return notifications.load(database.engine(DB_PATH), user)


def authorized(context, *, mutation=None):
    user = context.auth()
    if not user:
        raise DomainError(401, "Sign in to continue.")
    if mutation is not None:
        if user["role"] == "display":
            raise DomainError(403, "This read-only display cannot change household data.")
        if not context.csrf_ok(mutation.get("csrf")):
            raise DomainError(403, "Refresh the page and try again.")
    return user


def require_permission(user, permission):
    if not permissions.allowed(user["role"], permission):
        raise DomainError(403, "This account cannot access that household information.")


_SPECIALIZED_WRITE_PERMISSION_RULES = {
    "members.profile.update": lambda user, data: (
        "profile.self.edit" if data.get("targetId") == user["id"] else "members.manage",
    ),
    "members.status.update": lambda user, data: ("members.access.manage",),
    "members.password.reset": lambda user, data: ("members.password.reset",),
    "sessions.revoke": lambda user, data: ("sessions.manage.self", "sessions.manage.household"),
    "sessions.list.household": lambda user, data: (
        ("sessions.manage.household",) if data.get("targetId") else ("sessions.manage.self",)
    ),
    "members.managed.create": lambda user, data: ("members.manage",),
    "invitations.create": lambda user, data: ("invitations.manage",),
    "invitations.revoke": lambda user, data: ("invitations.manage",),
    "parent-pin.update": lambda user, data: ("parent_pin.manage",),
    "profiles.switch": lambda user, data: (
        "profile.switch.return" if data.get("returnToParent") is True else "parent_pin.manage",
    ),
    "reminders.create": lambda user, data: (
        "reminder.create.self" if user["role"] == "child" else "reminders.manage",
    ),
    "reminders.cancel": lambda user, data: ("reminders.manage", "reminder.create.self"),
    "reminders.update": lambda user, data: ("reminders.manage", "reminder.create.self"),
    "notifications.preferences.update": lambda user, data: ("notifications.preferences.self",),
    "notifications.read": lambda user, data: ("notifications.read.self",),
    "dashboard.preferences.update.self": lambda user, data: ("dashboard.preferences.update.self",),
    "display.preferences.update": lambda user, data: ("display.configure",),
}


def enforce_specialized_write_permission(operation, user, data):
    """Apply a role gate to specialized write_api routes before service validation.

    Domain services still enforce household scope, target ownership, profile switching,
    expected versions, and mutation receipts. This gate makes role authorization
    explicit at the HTTP dispatcher boundary as well.
    """
    rule = _SPECIALIZED_WRITE_PERMISSION_RULES.get(operation)
    if rule is None:
        # The shared dispatcher applies its own per-operation permission map.
        # Every other named write_api route must have a specialized rule.
        if operation == "write_api":
            return
        raise DomainError(403, "This account cannot perform that household action.")
    required = rule(user, data)
    if isinstance(required, str):
        required = (required,)
    try:
        role = user["role"]
    except (TypeError, KeyError, IndexError):
        role = None
    if not any(permissions.allowed(role, permission) for permission in required):
        raise DomainError(403, "This account cannot perform that household action.")


def write_permission(operation, role):
    if operation == "dashboard.preferences.update.self":
        return "dashboard.preferences.update.self"
    if operation == "devotional.progress":
        return "reading.progress.self"
    if operation == "devotional.note":
        return "devotional.note.self"
    if operation.startswith("emergency."):
        return "emergency.manage"
    if operation.startswith("document."):
        return "documents.manage"
    if operation.startswith("photo."):
        return "photos.manage"
    if operation.startswith("devotional.plan.") or operation in {"devotional.create", "devotional.update", "devotional.archive"}:
        return "devotional.manage"
    if operation == "prayer.create":
        return "prayer.create.self"
    if operation in {"prayer.update", "prayer.answer", "prayer.archive"}:
        return "prayer.manage.self" if role == "child" else "devotional.manage"
    if operation.startswith("calendar."):
        return "calendar.write"
    if operation in {"chore.complete", "chore.step.toggle"}:
        return "chore.complete.assigned" if role == "child" else "chores.manage"
    if operation.startswith("chore."):
        return "chores.manage"
    if operation.startswith("shopping."):
        if operation == "shopping.list.create":
            return "shopping.lists.manage"
        return "shopping.write"
    if operation == "reward.request":
        return "reward.request"
    if operation.startswith("reward."):
        return "rewards.manage"
    if operation == "announcement.ack":
        return "announcements.read"
    if operation == "recipe.favorite":
        return "recipe.favorite.self"
    if operation.startswith("announcement."):
        return "announcements.manage"
    if operation == "habit.check":
        return "habit.check.self"
    if operation.startswith("habit."):
        return "habit.manage.self" if role == "child" else "habits.manage"
    if operation.startswith("allowance."):
        return "allowance.manage"
    if operation.startswith("inventory."):
        return "inventory.manage"
    if operation.startswith("maintenance."):
        return "maintenance.manage"
    if operation.startswith("vehicle."):
        return "vehicles.manage"
    if operation.startswith("budget."):
        return "budget.manage"
    if operation.startswith("meal.") or operation.startswith("recipe."):
        return "meals.manage"
    if operation.startswith("six."):
        return "assistant.use"
    return None


def enforce_domain_write_permission(operation, role):
    """Reject both forbidden and unmapped writes before dispatching a mutation."""
    permission = write_permission(operation, role)
    if permission is None:
        raise DomainError(403, "This account cannot access that household information.")
    if not permissions.allowed(role, permission):
        raise DomainError(403, "This account cannot access that household information.")


@app.exception_handler(DomainError)
async def domain_error(_, error):
    return JSONResponse({"error": error.public_message}, status_code=error.status)


@app.get("/api/shopping")
def shopping_read(request: Request, list: str = "default"):
    user = authorized(RequestContext(request))
    require_permission(user, "shopping.read")
    return shopping.load(database.engine(DB_PATH), user, list)


async def domain_write(request, service, kind, *, limit=32768):
    context = RequestContext(request)
    if not context.origin_ok():
        raise DomainError(403, "Request origin was not accepted.")
    data = await context.body(limit)
    operation = request.scope["route"].name
    target = request.path_params.get("target")

    def save():
        user = authorized(context, mutation=data)
        enforce_domain_write_permission(operation, user["role"])
        status, result, entity = service.write(database.engine(DB_PATH), user, operation, target, data)
        if entity:
            EVENTS.publish(user["household_id"], {"kind": kind, "id": entity, "action": operation})
        return Response(status_code=204) if status == 204 else JSONResponse(result, status_code=status)

    return await run_in_threadpool(save)


async def shopping_write(request: Request):
    return await domain_write(request, shopping, "shopping")


for path, method, operation in (
    ("/lists", "POST", "shopping.list.create"),
    ("/lists/{target}/items", "POST", "shopping.item.create"),
    ("/items/{target}", "PUT", "shopping.item.update"),
    ("/items/{target}", "DELETE", "shopping.item.delete"),
):
    app.add_api_route("/api/shopping" + path, shopping_write, methods=[method], name=operation)


@app.get("/api/calendar")
def calendar_read(request: Request, member: str | None = None):
    user = authorized(RequestContext(request))
    require_permission(user, "calendar.read")
    query = request.query_params
    return calendar_service.load(database.engine(DB_PATH), user, query.get("from"), query.get("to"), member,
                                 query.get("calendar"), include_maintenance=True)


@app.get("/api/calendars")
def calendars_read(request: Request):
    user = authorized(RequestContext(request))
    require_permission(user, "calendar.read")
    return {"calendars": calendar_service.list_calendars(database.engine(DB_PATH), user)}


@app.get("/api/calendar/export")
def calendar_export(request: Request):
    user = authorized(RequestContext(request))
    require_permission(user, "calendar.read")
    return Response(calendar_service.export_ics(database.engine(DB_PATH), user), media_type="text/calendar",
                    headers={"Content-Disposition": 'attachment; filename="household-six.ics"'})


def _require_calendar_subscription_feature(source_type=None):
    sources = calendar_subscription_sources_enabled()
    if (not sources or (source_type is not None
                        and (not isinstance(source_type, str) or source_type not in sources))):
        raise DomainError(404, "That calendar resource was not found.")


@app.get("/api/calendar/subscriptions", name="calendar.subscription.list")
def calendar_subscriptions_read(request: Request):
    user = authorized(RequestContext(request))
    require_permission(user, "calendar.read")
    _require_calendar_subscription_feature()
    data = calendar_subscriptions.load_subscriptions(database.engine(DB_PATH), user)
    provider_accounts = ({"providers": []} if user["role"] not in PRIVILEGED else
                         calendar_providers.load_provider_accounts(database.engine(DB_PATH), dict(user)))
    return {**data, "icsEnabled": calendar_ics_subscriptions_enabled(),
            "caldavEnabled": calendar_caldav_subscriptions_enabled(),
            "caldavBidirectionalEnabled": calendar_caldav_bidirectional_enabled(),
            "googleEnabled": calendar_google_subscriptions_enabled(),
            "microsoftEnabled": calendar_microsoft_subscriptions_enabled(),
            **provider_accounts}


def _provider_feature(provider):
    configuration = calendar_providers.provider_configuration(provider)
    if configuration is None:
        raise DomainError(404, "That calendar provider was not found.")
    return configuration


def _provider_adult(user):
    if user["role"] not in PRIVILEGED:
        raise DomainError(403, "Only an adult can manage calendar providers.")


@app.post("/api/calendar/providers/{provider}/connect", name="calendar.provider.connect")
async def calendar_provider_connect(request: Request, provider: str):
    context = RequestContext(request)
    if not context.origin_ok():
        raise DomainError(403, "Request origin was not accepted.")
    data = await context.body(8192)
    user = authorized(context, mutation=data)
    _provider_adult(user)
    if set(data) != {"csrf"}:
        raise DomainError(422, "Check the calendar provider request and try again.")
    configuration = _provider_feature(provider)
    redirect_uri = calendar_providers.provider_redirect_uri(provider)

    def begin():
        state, _verifier, challenge = calendar_providers.create_oauth_state(
            database.engine(DB_PATH), dict(user), user["id_hash"], provider)
        authorization_url = calendar_providers.provider_authorization_url(
            provider, configuration["client_id"], redirect_uri, state, challenge)
        return JSONResponse({"authorizationUrl": authorization_url}, headers={
            "Cache-Control": "private, no-store", "Pragma": "no-cache",
        })

    return await run_in_threadpool(begin)


@app.get("/api/calendar/providers/{provider}/callback", name="calendar.provider.callback")
async def calendar_provider_callback(request: Request, provider: str):
    context = RequestContext(request)
    user = authorized(context)
    require_permission(user, "calendar.write")
    _provider_adult(user)
    _provider_feature(provider)
    query = request.query_params
    states = query.getlist("state")
    codes = query.getlist("code")
    errors = query.getlist("error")
    if len(states) != 1 or len(codes) > 1 or len(errors) > 1:
        raise DomainError(400, "Calendar authorization could not be completed.")
    provider_user = dict(user)
    verifier = await run_in_threadpool(
        calendar_providers.consume_oauth_state, database.engine(DB_PATH), states[0], provider,
        provider_user, user["id_hash"])
    base = os.environ.get("APP_URL", "").rstrip("/")
    if not verifier:
        raise DomainError(400, "Calendar authorization could not be completed.")
    if errors:
        return RedirectResponse(base + "/?calendarProvider=cancelled", status_code=303)
    code = codes[0] if codes else ""
    redirect_uri = calendar_providers.provider_redirect_uri(provider)
    try:
        tokens = await run_in_threadpool(
            calendar_providers.exchange_authorization_code, provider, code, verifier, redirect_uri)
        saved = await run_in_threadpool(
            calendar_providers.save_provider_account, database.engine(DB_PATH), provider_user, provider, tokens)
    except (FeedFetchError, DomainError):
        return RedirectResponse(base + "/?calendarProvider=error", status_code=303)
    EVENTS.publish(user["household_id"], {
        "kind": "calendar", "id": saved["id"], "action": "provider.connected",
    })
    return RedirectResponse(base + "/?calendarProvider=connected", status_code=303)


@app.get("/api/calendar/providers/{provider}/calendars", name="calendar.provider.calendars")
async def calendar_provider_calendars(request: Request, provider: str):
    user = authorized(RequestContext(request))
    require_permission(user, "calendar.read")
    _provider_adult(user)
    _provider_feature(provider)

    def load():
        records = calendar_providers.load_provider_accounts(database.engine(DB_PATH), dict(user))["providers"]
        account = next((item for item in records if item["provider"] == provider), None)
        if not account:
            raise DomainError(404, "That calendar provider account was not found.")
        access_token = calendar_providers.provider_access_token(
            database.engine(DB_PATH), user["household_id"], account["id"], provider)
        try:
            calendars = calendar_providers.provider_calendar_list(provider, access_token)
        except FeedFetchError:
            raise DomainError(503, "Calendar provider calendars could not be loaded.") from None
        return JSONResponse({"calendars": calendars}, headers={
            "Cache-Control": "private, no-store", "Pragma": "no-cache",
        })

    return await run_in_threadpool(load)


@app.delete("/api/calendar/providers/accounts/{account_id}", name="calendar.provider.disconnect")
async def calendar_provider_disconnect(request: Request, account_id: str):
    context = RequestContext(request)
    if not context.origin_ok():
        raise DomainError(403, "Request origin was not accepted.")
    data = await context.body(8192)
    user = authorized(context, mutation=data)
    _provider_adult(user)
    if set(data) != {"csrf"}:
        raise DomainError(422, "Check the calendar provider request and try again.")
    await run_in_threadpool(calendar_providers.disconnect_provider_account,
                            database.engine(DB_PATH), dict(user), account_id)
    EVENTS.publish(user["household_id"], {"kind": "calendar", "action": "provider.disconnected"})
    return Response(status_code=204, headers={"Cache-Control": "private, no-store"})


async def _subscription_write_context(request):
    context = RequestContext(request)
    if not context.origin_ok():
        raise DomainError(403, "Request origin was not accepted.")
    data = await context.body(32768)
    user = authorized(context, mutation=data)
    enforce_domain_write_permission(request.scope["route"].name, user["role"])
    _require_calendar_subscription_feature()
    return context, data, user


@app.post("/api/calendar/subscriptions", name="calendar.subscription.create")
async def calendar_subscription_create(request: Request):
    context, data, user = await _subscription_write_context(request)

    def save():
        source_type = data.get("sourceType", "ics") if isinstance(data, dict) else "ics"
        _require_calendar_subscription_feature(source_type)
        status, result, entity = calendar_subscriptions.create_subscription(
            database.engine(DB_PATH), user, data,
            allow_bidirectional=calendar_caldav_bidirectional_enabled())
        if entity:
            EVENTS.publish(user["household_id"], {"kind": "calendar", "id": entity, "action": "subscription.create"})
        return JSONResponse(result, status_code=status)

    return await run_in_threadpool(save)


@app.post("/api/calendar/subscriptions/discover", name="calendar.subscription.discover")
async def calendar_subscription_discover(request: Request):
    _context, data, user = await _subscription_write_context(request)

    def discover():
        _require_calendar_subscription_feature("caldav")
        allowed_fields = {"csrf", "mutationId", "url", "username", "appPassword"}
        if (not isinstance(data, dict) or set(data) - allowed_fields
                or not {"url", "username", "appPassword"}.issubset(data)):
            raise DomainError(422, "Check the calendar server details and try again.")
        try:
            calendars = calendar_subscriptions.discover_caldav_calendars(
                data["url"], data["username"], data["appPassword"])
        except calendar_subscriptions.FeedFetchError:
            raise DomainError(422, "Calendar discovery failed. Check the server address and credentials.") from None
        return JSONResponse({"calendars": calendars}, headers={
            "Cache-Control": "private, no-store", "Pragma": "no-cache",
        })

    return await run_in_threadpool(discover)


@app.post("/api/calendar/subscriptions/{subscription_id}/sync", name="calendar.subscription.sync")
async def calendar_subscription_sync(request: Request, subscription_id: str):
    context, _data, user = await _subscription_write_context(request)

    def sync():
        subscription = calendar_subscriptions.get_subscription_for_household(
            database.engine(DB_PATH), user, subscription_id)
        _require_calendar_subscription_feature(subscription["sourceType"])
        result = calendar_subscriptions.sync_subscription(
            database.engine(DB_PATH), subscription_id, household_id=user["household_id"])
        EVENTS.publish(user["household_id"], {"kind": "calendar", "id": subscription_id, "action": "subscription.sync"})
        return JSONResponse(result, status_code=200)

    return await run_in_threadpool(sync)


@app.get("/api/calendar/subscriptions/{subscription_id}/conflicts", name="calendar.subscription.conflicts")
def calendar_subscription_conflicts(request: Request, subscription_id: str):
    user = authorized(RequestContext(request))
    require_permission(user, "calendar.write")
    _require_calendar_subscription_feature("caldav")
    result = calendar_subscriptions.load_outbound_conflicts(database.engine(DB_PATH), user, subscription_id)
    return JSONResponse(result, headers={"Cache-Control": "private, no-store", "Pragma": "no-cache"})


@app.post("/api/calendar/subscriptions/{subscription_id}/conflicts/{job_id}/resolve",
          name="calendar.subscription.conflict.resolve")
async def calendar_subscription_conflict_resolve(request: Request, subscription_id: str, job_id: str):
    context = RequestContext(request)
    if not context.origin_ok():
        raise DomainError(403, "Request origin was not accepted.")
    data = await context.body(8192)
    user = authorized(context, mutation=data)
    require_permission(user, "calendar.write")
    _require_calendar_subscription_feature("caldav")
    result = await run_in_threadpool(calendar_subscriptions.resolve_outbound_conflict,
        database.engine(DB_PATH), user, subscription_id, job_id, data)
    EVENTS.publish(user["household_id"], {"kind": "calendar", "id": subscription_id,
                                           "action": "subscription.conflict.resolved"})
    return JSONResponse(result, headers={"Cache-Control": "private, no-store", "Pragma": "no-cache"})


@app.delete("/api/calendar/subscriptions/{subscription_id}", name="calendar.subscription.delete")
async def calendar_subscription_delete(request: Request, subscription_id: str):
    _context, data, user = await _subscription_write_context(request)

    def delete():
        status, result, entity = calendar_subscriptions.delete_subscription(
            database.engine(DB_PATH), user, subscription_id, data)
        if entity:
            EVENTS.publish(user["household_id"], {"kind": "calendar", "id": entity, "action": "subscription.delete"})
        return Response(status_code=status) if status == 204 else JSONResponse(result, status_code=status)

    return await run_in_threadpool(delete)


async def calendar_write(request: Request):
    limit = 256_000 if request.scope["route"].name == "calendar.import" else 32_768
    return await domain_write(request, calendar_service, "event", limit=limit)


for path, method, operation in (
    ("", "POST", "calendar.create"),
    ("/import", "POST", "calendar.import"),
    ("/{target}", "PUT", "calendar.update"),
    ("/{target}", "DELETE", "calendar.delete"),
):
    app.add_api_route("/api/calendar" + path, calendar_write, methods=[method], name=operation)

app.add_api_route("/api/calendars", calendar_write, methods=["POST"], name="calendar.collection.create")


@app.get("/api/dashboard")
def dashboard_read(request: Request):
    user = authorized(RequestContext(request))
    require_permission(user, "display.read")
    return dashboard.load(database.engine(DB_PATH), user)


@app.get("/api/dashboard/preferences")
def dashboard_preferences_read(request: Request):
    user = authorized(RequestContext(request))
    require_permission(user, "dashboard.preferences.read.self")
    return dashboard.get_preferences(database.engine(DB_PATH), user)


@app.get("/api/dashboard/display-preferences")
def wall_display_preferences_read(request: Request):
    user = authorized(RequestContext(request))
    require_permission(user, "display.read")
    return dashboard.get_wall_preferences(database.engine(DB_PATH), user)


@app.get("/api/chores")
def chores_read(request: Request, date: str | None = None):
    user = authorized(RequestContext(request))
    require_permission(user, "chores.read")
    return chores.load(database.engine(DB_PATH), user, date)


@app.get("/api/chores/history")
def chore_history_read(request: Request, date_from: str | None = None, date_to: str | None = None,
                       status: str = "all", member: str = "", limit: int = 50, cursor: str | None = None):
    user = authorized(RequestContext(request))
    require_permission(user, "chores.read")
    return chores.load_history(database.engine(DB_PATH), user, date_from=date_from, date_to=date_to,
                               status=status, member=member, limit=limit, cursor=cursor)


@app.get("/api/rewards")
def rewards_read(request: Request):
    user = authorized(RequestContext(request))
    require_permission(user, "rewards.read")
    return rewards.load(database.engine(DB_PATH), user)


async def chores_write(request: Request):
    return await domain_write(request, chores, "task")


async def rewards_write(request: Request):
    return await domain_write(request, rewards, "reward")


for path, method, operation in (
    ("/routines/order", "PUT", "chore.routines.order"),
    ("", "POST", "chore.create"),
    ("/{target}", "PUT", "chore.update"),
    ("/{target}", "DELETE", "chore.archive"),
    ("/{target}/complete", "POST", "chore.complete"),
    ("/{target}/steps/toggle", "POST", "chore.step.toggle"),
    ("/occurrences/{target}/review", "POST", "chore.review"),
):
    app.add_api_route("/api/chores" + path, chores_write, methods=[method], name=operation)

for path, method, operation in (
    ("", "POST", "reward.create"),
    ("/{target}", "PUT", "reward.update"),
    ("/{target}", "DELETE", "reward.archive"),
    ("/{target}/request", "POST", "reward.request"),
    ("/redemptions/{target}/review", "POST", "reward.review"),
):
    app.add_api_route("/api/rewards" + path, rewards_write, methods=[method], name=operation)


@app.get("/api/recipes")
def recipes_read(request: Request, q: str = "", tag: str = ""):
    user = authorized(RequestContext(request))
    require_permission(user, "meals.read")
    return meals.recipes(database.engine(DB_PATH), user, q, tag)


@app.get("/api/meals")
def meals_read(request: Request, date: str | None = None):
    user = authorized(RequestContext(request))
    require_permission(user, "meals.read")
    return meals.plan(database.engine(DB_PATH), user, date)


async def meals_write(request: Request):
    return await domain_write(request, meals, "meal")


for base, kind in (("/api/recipes", "recipe"), ("/api/meals", "meal")):
    app.add_api_route(base, meals_write, methods=["POST"], name=f"{kind}.create")
    app.add_api_route(base + "/{target}", meals_write, methods=["PUT"], name=f"{kind}.update")
    app.add_api_route(base + "/{target}", meals_write, methods=["DELETE"], name=f"{kind}.archive")
app.add_api_route("/api/recipes/{target}/favorite", meals_write, methods=["POST"], name="recipe.favorite")
app.add_api_route("/api/meals/groceries", meals_write, methods=["POST"], name="meal.groceries")


@app.get("/api/six")
def six_read(request: Request):
    user = authorized(RequestContext(request))
    require_permission(user, "assistant.use")
    return assistant.list_jobs(database.engine(DB_PATH), user)


async def six_write(request: Request):
    return await domain_write(request, assistant, "six", limit=800_000)


app.add_api_route("/api/six", six_write, methods=["POST"], name="six.enqueue")
app.add_api_route("/api/six/{target}/decision", six_write, methods=["POST"], name="six.decision")
app.add_api_route("/api/six/{target}/proposal", six_write, methods=["POST"], name="six.proposal.update")


@app.get("/api/inventory")
def inventory_read(request: Request, location: str = ""):
    user = authorized(RequestContext(request))
    require_permission(user, "inventory.read")
    return inventory.load(database.engine(DB_PATH), user, location)


@app.get("/api/inventory/history")
def inventory_history_read(request: Request, date_from: str = "", date_to: str = "", item: str = "",
                           location: str = "", direction: str = "all", limit: int = 50, cursor: str | None = None):
    user = authorized(RequestContext(request))
    require_permission(user, "inventory.read")
    return inventory.search_history(database.engine(DB_PATH), user, date_from=date_from, date_to=date_to,
                                    item=item, location=location, direction=direction, limit=limit, cursor=cursor)


@app.get("/api/maintenance/templates")
def maintenance_templates_read(request: Request):
    user = authorized(RequestContext(request))
    require_permission(user, "maintenance.read")
    return {"templates": property_care.maintenance_templates()}


@app.get("/api/maintenance")
def maintenance_read(request: Request):
    user = authorized(RequestContext(request))
    require_permission(user, "maintenance.read")
    return property_care.load(database.engine(DB_PATH), user)


@app.get("/api/maintenance/history")
def maintenance_history_read(request: Request, date_from: str | None = None, date_to: str | None = None,
                             category: str = "", asset: str = "", limit: int = 50,
                             cursor: str | None = None):
    user = authorized(RequestContext(request))
    require_permission(user, "maintenance.read")
    return property_care.search_maintenance_history(database.engine(DB_PATH), user, date_from=date_from,
        date_to=date_to, category=category, asset=asset, limit=limit, cursor=cursor)


@app.get("/api/vehicles")
def vehicles_read(request: Request):
    user = authorized(RequestContext(request))
    require_permission(user, "vehicles.read")
    return property_care.load(database.engine(DB_PATH), user)


@app.get("/api/vehicles/history")
def vehicle_history_read(request: Request, date_from: str | None = None, date_to: str | None = None,
                         vehicle: str = "", service_type: str = "", limit: int = 50,
                         cursor: str | None = None):
    user = authorized(RequestContext(request))
    require_permission(user, "vehicles.read")
    return property_care.search_vehicle_history(database.engine(DB_PATH), user, date_from=date_from,
        date_to=date_to, vehicle=vehicle, service_type=service_type, limit=limit, cursor=cursor)


@app.get("/api/budget")
def budget_read(request: Request, month: str | None = None):
    user = authorized(RequestContext(request))
    require_permission(user, "budget.read")
    return budget.load(database.engine(DB_PATH), user, month)


@app.get("/api/budget/report")
def budget_range_report(request: Request, startMonth: str | None = None, endMonth: str | None = None):
    user = authorized(RequestContext(request))
    require_permission(user, "budget.read")
    return budget.range_report(database.engine(DB_PATH), user, startMonth, endMonth)


@app.post("/api/budget/archive-search")
async def budget_archive_search(request: Request):
    context = RequestContext(request)
    if not context.origin_ok():
        raise DomainError(403, "Request origin was not accepted.")
    data = await context.body(4096)
    user = authorized(context, mutation={
        "csrf": request.headers.get("x-csrf-token", data.get("csrf", "")),
    })
    require_permission(user, "budget.read")
    if set(data) - {"csrf", "query", "kind", "startMonth", "endMonth", "limit", "cursor"}:
        raise DomainError(422, "Check the archive search filters and try again.")
    result = await run_in_threadpool(
        lambda: budget.search_archives(database.engine(DB_PATH), user,
            query=data.get("query", ""), kind=data.get("kind", "all"),
            start_month=data.get("startMonth"), end_month=data.get("endMonth"),
            limit=data.get("limit", 50), cursor=data.get("cursor")))
    return JSONResponse(result, headers={"Cache-Control": "no-store, private"})


@app.get("/api/budget/export")
def budget_export(request: Request, month: str | None = None,
                  startMonth: str | None = None, endMonth: str | None = None):
    user = authorized(RequestContext(request))
    require_permission(user, "budget.read")
    if startMonth is not None or endMonth is not None:
        if month is not None or not startMonth or not endMonth:
            raise DomainError(422, "Choose a complete custom budget date range.")
        content = budget.csv_range_export(database.engine(DB_PATH), user, startMonth, endMonth)
    else:
        content = budget.csv_export(database.engine(DB_PATH), user, month)
    return Response(content, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="household-budget.csv"',
                             "Cache-Control": "no-store, private"})


async def budget_write(request: Request):
    return await domain_write(request, budget, "budget")


for path, method, operation in (
    ("/income", "POST", "budget.income.record"),
    ("/income/{target}", "PUT", "budget.income.update"),
    ("/income/{target}", "DELETE", "budget.income.archive"),
    ("/income/{target}/restore", "POST", "budget.income.restore"),
    ("/bills", "POST", "budget.bill.create"),
    ("/bills/{target}", "PUT", "budget.bill.update"),
    ("/bills/{target}", "DELETE", "budget.bill.archive"),
    ("/bills/{target}/pay", "POST", "budget.bill.pay"),
    ("/expenses", "POST", "budget.expense.create"),
    ("/expenses/{target}", "PUT", "budget.expense.update"),
    ("/expenses/{target}", "DELETE", "budget.expense.archive"),
    ("/expenses/{target}/restore", "POST", "budget.expense.restore"),
    ("/targets", "POST", "budget.target.create"),
    ("/targets/{target}", "PUT", "budget.target.update"),
    ("/targets/{target}", "DELETE", "budget.target.archive"),
    ("/goals", "POST", "budget.goal.create"),
    ("/goals/{target}", "PUT", "budget.goal.update"),
    ("/goals/{target}", "DELETE", "budget.goal.archive"),
    ("/goals/{target}/deposit", "POST", "budget.goal.deposit"),
):
    app.add_api_route("/api/budget" + path, budget_write, methods=[method], name=operation)


@app.get("/api/devotional")
def devotional_read(request: Request):
    user = authorized(RequestContext(request))
    require_permission(user, "devotional.private.read")
    return devotional.load(database.engine(DB_PATH), user)


async def devotional_write(request: Request):
    return await domain_write(request, devotional, "devotional")


for path, method, operation in (
    ("", "POST", "devotional.create"),
    ("/{target}", "PUT", "devotional.update"),
    ("/{target}", "DELETE", "devotional.archive"),
    ("/plans", "POST", "devotional.plan.create"),
    ("/plans/{target}", "PUT", "devotional.plan.update"),
    ("/plans/{target}", "DELETE", "devotional.plan.archive"),
    ("/plans/{target}/reminder", "PUT", "devotional.plan.reminder"),
    ("/progress", "POST", "devotional.progress"),
    ("/notes", "POST", "devotional.note"),
    ("/prayers", "POST", "prayer.create"),
    ("/prayers/{target}", "PUT", "prayer.update"),
    ("/prayers/{target}", "DELETE", "prayer.archive"),
    ("/prayers/{target}/answer", "POST", "prayer.answer"),
):
    app.add_api_route("/api/devotional" + path, devotional_write, methods=[method], name=operation)


@app.get("/api/emergency")
def emergency_read(request: Request):
    user = authorized(RequestContext(request))
    require_permission(user, "emergency.read")
    return emergency.load(database.engine(DB_PATH), user)


async def emergency_write(request: Request):
    return await domain_write(request, emergency, "emergency")


for path, method, operation in (
    ("", "POST", "emergency.create"),
    ("/{target}", "PUT", "emergency.update"),
    ("/{target}", "DELETE", "emergency.archive"),
):
    app.add_api_route("/api/emergency" + path, emergency_write, methods=[method], name=operation)


DOCUMENTS_DIR = Path(os.environ.get("DOCUMENTS_DIR", DATA_DIR / "documents"))
PHOTOS_DIR = Path(os.environ.get("PHOTOS_DIR", DATA_DIR / "photos"))


@app.get("/api/documents/targets")
def document_targets_read(request: Request):
    user = authorized(RequestContext(request))
    require_permission(user, "documents.manage")
    return {"targets": documents.targets(database.engine(DB_PATH), user)}


@app.get("/api/documents")
def documents_read(request: Request):
    user = authorized(RequestContext(request))
    require_permission(user, "documents.read")
    return documents.load(database.engine(DB_PATH), user)


@app.post("/api/documents/search")
async def documents_search(request: Request):
    context = RequestContext(request)
    if not context.origin_ok():
        raise DomainError(403, "Request origin was not accepted.")
    user = authorized(context)
    require_permission(user, "documents.read")
    if not context.csrf_ok(request.headers.get("x-csrf-token", "")):
        raise DomainError(403, "Refresh the page and try again.")
    data = await context.body(limit=4096)
    if set(data) - {"q", "category"}:
        raise DomainError(422, "Choose valid document search filters.")
    return documents.load(database.engine(DB_PATH), user, data.get("q", ""), data.get("category", ""))


async def document_upload(request: Request):
    context = RequestContext(request)
    if not context.origin_ok():
        raise DomainError(403, "Request origin was not accepted.")
    user = authorized(context)
    require_permission(user, "documents.manage")
    csrf = request.headers.get("x-csrf-token", "")
    if not context.csrf_ok(csrf):
        raise DomainError(403, "Refresh the page and try again.")
    length = request.headers.get("content-length", "")
    max_request = documents.MAX_SIZE + 16 * 1024
    if length:
        try:
            if int(length) > max_request:
                raise DomainError(413, "The uploaded file exceeds the 10 MB limit.")
        except ValueError:
            raise DomainError(400, "The upload request was not valid.") from None
    chunks, total = [], 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > max_request:
            raise DomainError(413, "The uploaded file exceeds the 10 MB limit.")
        chunks.append(chunk)
    payload = b"".join(chunks)
    separator = payload.find(b"\n", 0, 16 * 1024)
    if separator < 2:
        raise DomainError(400, "The upload request was not valid.")
    try:
        metadata = json.loads(payload[:separator])
    except (ValueError, RecursionError):
        raise DomainError(400, "The upload request was not valid.") from None
    if not isinstance(metadata, dict) or set(metadata) - {
        "title", "description", "category", "accessScope", "originalName", "contentType", "targetType", "targetId",
    }:
        raise DomainError(400, "The upload request was not valid.")
    file_bytes = payload[separator + 1:]
    if len(file_bytes) > documents.MAX_SIZE:
        raise DomainError(413, "The uploaded file exceeds the 10 MB limit.")
    data = {
        "csrf": csrf,
        "mutationId": request.headers.get("x-mutation-id", ""),
        **metadata,
        "contentType": metadata.get("contentType", "").lower() if isinstance(metadata.get("contentType"), str) else "",
        "fileSize": len(file_bytes),
    }
    status, result, entity = await run_in_threadpool(
        documents.write, database.engine(DB_PATH), user, "document.create", None, data,
        file_bytes=file_bytes, file_root=DOCUMENTS_DIR)
    if entity:
        EVENTS.publish(user["household_id"], {"kind": "document", "id": entity, "action": "document.create"})
    return JSONResponse(result, status_code=status, headers={"Cache-Control": "no-store, private"})


async def document_write(request: Request):
    return await domain_write(request, documents, "document")


app.add_api_route("/api/documents", document_upload, methods=["POST"], name="document.create")
app.add_api_route("/api/documents/{target}", document_write, methods=["PUT"], name="document.update")
app.add_api_route("/api/documents/{target}", document_write, methods=["DELETE"], name="document.archive")


@app.get("/api/documents/{target}/preview")
def document_preview(request: Request, target: str):
    user = authorized(RequestContext(request))
    require_permission(user, "documents.read")
    record = documents.read_file(database.engine(DB_PATH), user, target, DOCUMENTS_DIR, preview=True)
    extension = record["extension"]
    return FileResponse(record["path"], media_type=record["contentType"],
        headers={"Content-Disposition": f'inline; filename="preview{extension}"',
                 "Cache-Control": "no-store, private",
                 "Content-Security-Policy": "default-src 'none'; sandbox; frame-ancestors 'self'",
                 "X-Frame-Options": "SAMEORIGIN"})


@app.get("/api/documents/{target}/download")
def document_download(request: Request, target: str):
    user = authorized(RequestContext(request))
    require_permission(user, "documents.read")
    record = documents.read_file(database.engine(DB_PATH), user, target, DOCUMENTS_DIR, preview=False)
    extension = record["extension"]
    return FileResponse(record["path"], media_type=record["contentType"],
        headers={"Content-Disposition": f'attachment; filename="household-document{extension}"',
                 "Cache-Control": "no-store, private", "X-Frame-Options": "DENY"})


@app.get("/api/photos")
def photos_read(request: Request):
    user = authorized(RequestContext(request))
    require_permission(user, "photos.read")
    return photos.load(database.engine(DB_PATH), user)


@app.post("/api/photos/search")
async def photos_search(request: Request):
    context = RequestContext(request)
    if not context.origin_ok():
        raise DomainError(403, "Request origin was not accepted.")
    user = authorized(context)
    require_permission(user, "photos.read")
    if not context.csrf_ok(request.headers.get("x-csrf-token", "")):
        raise DomainError(403, "Refresh the page and try again.")
    data = await context.body(limit=4096)
    if not isinstance(data, dict) or set(data) - {"q", "album", "favoritesOnly"}:
        raise DomainError(422, "Choose valid photo search filters.")
    return photos.load(database.engine(DB_PATH), user, query=data.get("q", ""),
                       album=data.get("album", ""), favorites_only=data.get("favoritesOnly", False))


@app.get("/api/photos/display")
def photos_display_read(request: Request):
    user = authorized(RequestContext(request))
    require_permission(user, "photos.display.read")
    return photos.display(database.engine(DB_PATH), user)


@app.put("/api/photos/preferences", name="photo.preferences.update")
async def photo_preferences_write(request: Request):
    context = RequestContext(request)
    if not context.origin_ok():
        raise DomainError(403, "Request origin was not accepted.")
    data = await context.body(limit=4096)
    user = authorized(context, mutation=data)
    require_permission(user, "photos.manage")
    result = await run_in_threadpool(photos.update_preferences, database.engine(DB_PATH), user, data)
    EVENTS.publish(user["household_id"], {"kind": "photo", "id": user["household_id"], "action": "photo.preferences.update"})
    return JSONResponse(result, headers={"Cache-Control": "no-store, private"})


async def photo_upload(request: Request):
    context = RequestContext(request)
    if not context.origin_ok():
        raise DomainError(403, "Request origin was not accepted.")
    user = authorized(context)
    require_permission(user, "photos.manage")
    csrf = request.headers.get("x-csrf-token", "")
    if not context.csrf_ok(csrf):
        raise DomainError(403, "Refresh the page and try again.")
    max_request = photos.MAX_VIDEO_SIZE + photos.MAX_THUMBNAIL_SIZE + 16 * 1024
    length = request.headers.get("content-length", "")
    if length:
        try:
            if int(length) > max_request:
                raise DomainError(413, "The uploaded media exceeds the size limit.")
        except ValueError:
            raise DomainError(400, "The upload request was not valid.") from None
    chunks, total = [], 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > max_request:
            raise DomainError(413, "The uploaded media exceeds the size limit.")
        chunks.append(chunk)
    payload = b"".join(chunks)
    separator = payload.find(b"\n", 0, 16 * 1024)
    if separator < 2:
        raise DomainError(400, "The upload request was not valid.")
    try:
        metadata = json.loads(payload[:separator])
    except (ValueError, RecursionError):
        raise DomainError(400, "The upload request was not valid.") from None
    fields = {"album", "caption", "accessScope", "displayAllowed", "originalName", "contentType", "fileSize", "thumbnailSize"}
    if not isinstance(metadata, dict) or set(metadata) - fields:
        raise DomainError(400, "The upload request was not valid.")
    file_size, thumbnail_size = metadata.get("fileSize"), metadata.get("thumbnailSize")
    body_offset = separator + 1
    body_size = len(payload) - body_offset
    if (type(file_size) is not int or type(thumbnail_size) is not int or file_size < 1
            or thumbnail_size < 1 or file_size + thumbnail_size != body_size):
        raise DomainError(400, "The upload request was not valid.")
    file_bytes = payload[body_offset:body_offset + file_size]
    thumbnail_bytes = payload[body_offset + file_size:]
    content_type = metadata.get("contentType")
    if isinstance(content_type, str):
        content_type = content_type.lower()
    max_file_size = photos.MAX_VIDEO_SIZE if content_type in photos.VIDEO_EXTENSIONS else photos.MAX_SIZE
    if len(file_bytes) > max_file_size or len(thumbnail_bytes) > photos.MAX_THUMBNAIL_SIZE:
        raise DomainError(413, "The uploaded media exceeds the size limit.")
    data = {"csrf": csrf, "mutationId": request.headers.get("x-mutation-id", ""), **metadata}
    if isinstance(data.get("contentType"), str):
        data["contentType"] = data["contentType"].lower()
    status, result, entity = await run_in_threadpool(photos.write, database.engine(DB_PATH), user, "photo.create", None,
        data, file_bytes=file_bytes, thumbnail_bytes=thumbnail_bytes, file_root=PHOTOS_DIR)
    if entity:
        EVENTS.publish(user["household_id"], {"kind": "photo", "id": entity, "action": "photo.create"})
    return JSONResponse(result, status_code=status, headers={"Cache-Control": "no-store, private"})


async def photo_write(request: Request):
    return await domain_write(request, photos, "photo")


app.add_api_route("/api/photos", photo_upload, methods=["POST"], name="photo.create")
app.add_api_route("/api/photos/{target}", photo_write, methods=["PUT"], name="photo.update")
app.add_api_route("/api/photos/{target}", photo_write, methods=["DELETE"], name="photo.archive")


@app.get("/api/photos/{target}/thumbnail")
def photo_thumbnail(request: Request, target: str):
    user = authorized(RequestContext(request))
    require_permission(user, "photos.display.read" if user["role"] == "display" else "photos.read")
    record = photos.read_file(database.engine(DB_PATH), user, target, PHOTOS_DIR, thumbnail=True)
    return FileResponse(record["path"], media_type=record["contentType"],
        headers={"Content-Disposition": 'inline; filename="household-thumbnail.jpg"', "Cache-Control": "no-store, private",
                 "Content-Security-Policy": "default-src 'none'; sandbox", "X-Frame-Options": "DENY",
                 "Cross-Origin-Resource-Policy": "same-origin", "Referrer-Policy": "no-referrer"})


@app.get("/api/photos/{target}/image")
def photo_image(request: Request, target: str):
    user = authorized(RequestContext(request))
    require_permission(user, "photos.display.read" if user["role"] == "display" else "photos.read")
    record = photos.read_file(database.engine(DB_PATH), user, target, PHOTOS_DIR, thumbnail=False)
    return FileResponse(record["path"], media_type=record["contentType"],
        headers={"Content-Disposition": f'inline; filename="household-media{record["extension"]}"',
                 "Cache-Control": "no-store, private", "Content-Security-Policy": "default-src 'none'; sandbox",
                 "X-Frame-Options": "DENY", "Cross-Origin-Resource-Policy": "same-origin",
                 "Referrer-Policy": "no-referrer"})


async def property_care_write(request: Request):
    return await domain_write(request, property_care, "property-care")


for base, operations in (
    ("/api/maintenance", (("", "POST", "maintenance.create"),
                           ("/{target}", "PUT", "maintenance.update"),
                           ("/{target}", "DELETE", "maintenance.archive"),
                           ("/{target}/complete", "POST", "maintenance.complete"))),
    ("/api/vehicles", (("", "POST", "vehicle.create"),
                        ("/{target}", "PUT", "vehicle.update"),
                        ("/{target}", "DELETE", "vehicle.archive"),
                        ("/services", "POST", "vehicle.service.create"))),
):
    for path, method, operation in operations:
        app.add_api_route(base + path, property_care_write, methods=[method], name=operation)


async def inventory_write(request: Request):
    return await domain_write(request, inventory, "inventory")


for path, method, operation in (
    ("", "POST", "inventory.create"),
    ("/{target}", "PUT", "inventory.update"),
    ("/{target}", "DELETE", "inventory.archive"),
    ("/{target}/stock", "POST", "inventory.stock"),
):
    app.add_api_route("/api/inventory" + path, inventory_write, methods=[method], name=operation)


@app.get("/api/announcements")
def announcements_read(request: Request, include_expired: bool = False):
    user = authorized(RequestContext(request))
    require_permission(user, "announcements.read")
    return announcements.load(database.engine(DB_PATH), user, archive=include_expired)


async def announcements_write(request: Request):
    return await domain_write(request, announcements, "announcement")


for path, method, operation in (
    ("", "POST", "announcement.create"),
    ("/{target}", "PUT", "announcement.update"),
    ("/{target}", "DELETE", "announcement.archive"),
    ("/{target}/ack", "POST", "announcement.ack"),
):
    app.add_api_route("/api/announcements" + path, announcements_write, methods=[method], name=operation)


@app.get("/api/habits")
def habits_read(request: Request):
    user = authorized(RequestContext(request))
    require_permission(user, "habits.read")
    return habits.load(database.engine(DB_PATH), user)


@app.get("/api/allowance")
def allowance_read(request: Request):
    user = authorized(RequestContext(request))
    require_permission(user, "allowance.read")
    return allowance.load(database.engine(DB_PATH), user)


async def habits_write(request: Request):
    return await domain_write(request, habits, "habit")


async def allowance_write(request: Request):
    return await domain_write(request, allowance, "allowance")


for path, method, operation in (
    ("", "POST", "habit.create"),
    ("/{target}", "PUT", "habit.update"),
    ("/{target}", "DELETE", "habit.archive"),
    ("/{target}/check", "POST", "habit.check"),
):
    app.add_api_route("/api/habits" + path, habits_write, methods=[method], name=operation)
app.add_api_route("/api/allowance", allowance_write, methods=["POST"], name="allowance.record")
app.add_api_route("/api/allowance/schedules", allowance_write, methods=["POST"],
                  name="allowance.schedule.create")
app.add_api_route("/api/allowance/schedules/{target}", allowance_write, methods=["DELETE"],
                  name="allowance.schedule.cancel")
app.add_api_route("/api/dashboard/preferences", write_api, methods=["PUT"],
                  name="dashboard.preferences.update.self")
app.add_api_route("/api/dashboard/display-preferences", write_api, methods=["PUT"],
                  name="display.preferences.update")


STATIC_TYPES = {
    "index.html": "text/html", "app.js": "text/javascript", "offline.js": "text/javascript", "trusted-offline.js": "text/javascript", "budget.js": "text/javascript", "devotional.js": "text/javascript", "emergency.js": "text/javascript", "documents.js": "text/javascript", "photos.js": "text/javascript", "notifications.js": "text/javascript",
    "shopping.js": "text/javascript", "html.js": "text/javascript", "recipe-units.js": "text/javascript",
    "chores.js": "text/javascript", "rewards.js": "text/javascript", "meals.js": "text/javascript", "six.js": "text/javascript", "members-life.js": "text/javascript", "announcements.js": "text/javascript", "inventory.js": "text/javascript", "barcode.js": "text/javascript", "property-care.js": "text/javascript", "calendar.js": "text/javascript", "dashboard.js": "text/javascript", "dates.js": "text/javascript", "style.css": "text/css",
    "manifest.webmanifest": "application/manifest+json", "sw.js": "text/javascript",
    "logo.svg": "image/svg+xml", "icon.svg": "image/svg+xml",
    **dict.fromkeys(("apple-touch-icon.png", "pwa-192.png", "pwa-512.png", "pwa-maskable-512.png"), "image/png"),
}
STATIC_FILES = {
    name: (ROOT / "app" / "static" / name, media_type, "no-cache" if name in {"index.html", "sw.js"} else "public, max-age=3600")
    for name, media_type in STATIC_TYPES.items()
}


@app.get("/")
@app.get("/{filename}")
def static(filename: str = "index.html"):
    entry = STATIC_FILES.get(filename)
    if entry is None:
        raise HTTPException(404, "Page not found.")
    path, media_type, cache = entry
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": cache})


if __name__ == "__main__":
    proxy_headers, forwarded_allow_ips = proxy.trusted_proxy_settings(os.environ.get("TRUSTED_PROXY_IPS"))
    uvicorn.run(app, host=os.environ.get("BIND_ADDRESS", "127.0.0.1"),
                port=int(os.environ.get("APP_PORT", "3000")), access_log=False,
                proxy_headers=proxy_headers, forwarded_allow_ips=forwarded_allow_ips, workers=1)
