"""Household-scoped profile, access, password, and device-session administration."""

from datetime import datetime, timedelta, timezone
import hashlib
import re
import secrets
import uuid

from sqlalchemy.exc import IntegrityError

from app import permissions
from app.mutations import DomainError, clean, statement
from app.security import hash_password, verify_password

COLORS = {"#233C32", "#78937D", "#C69A5D", "#54768C", "#9B6B72", "#7B6C9B"}
AVATARS = {"person", "fox", "bear", "rabbit", "sun", "leaf", "star"}
ADMIN_TARGET_ROLES = {"adult", "child", "display"}
INVITABLE_ROLES = {"adult", "child", "display"}
PIN_PATTERN = re.compile(r"^[0-9]{6,12}$")
INVITATION_PATTERN = re.compile(r"^[A-Za-z0-9_-]{40,64}$")


def _audit(connection, actor, action):
    statement(connection, """INSERT INTO audit_log(id,household_id,actor_id,action)
        VALUES(:id,:household,:actor,:action)""", id=str(uuid.uuid4()),
        household=actor["household_id"], actor=actor["id"], action=action)


def _member(connection, actor, target_id):
    if not isinstance(target_id, str) or not target_id or len(target_id) > 64:
        raise DomainError(404, "This household member was not found.")
    result = statement(connection, """SELECT id,role,display_name,color,avatar_key,disabled_at
        FROM users WHERE id=:id AND household_id=:household""", id=target_id,
                      household=actor["household_id"]).mappings().first()
    if not result:
        raise DomainError(404, "This household member was not found.")
    return result


def _may_manage_target(actor, target, permission):
    if actor["id"] == target["id"]:
        return False
    if not permissions.allowed(actor["role"], permission):
        return False
    if actor["role"] == "admin" and target["role"] not in ADMIN_TARGET_ROLES:
        return False
    return target["role"] != "owner"


def update_profile(database, actor, target_id, data):
    if not isinstance(data, dict):
        raise DomainError(422, "Check the profile fields and try again.")
    data = {key: value for key, value in data.items() if key != "csrf"}
    if not data or set(data) - {"displayName", "color", "avatar"}:
        raise DomainError(422, "Check the profile fields and try again.")
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        target = _member(connection, actor, target_id)
        self_edit = actor["id"] == target_id and permissions.allowed(actor["role"], "profile.self.edit")
        managed_edit = _may_manage_target(actor, target, "members.manage")
        if not self_edit and not managed_edit:
            raise DomainError(403, "You are not allowed to edit this household profile.")
        name = clean(data["displayName"], 70, required=True) if "displayName" in data else target["display_name"]
        color = data.get("color", target["color"])
        avatar = data.get("avatar", target["avatar_key"])
        if not isinstance(color, str) or color not in COLORS or not isinstance(avatar, str) or avatar not in AVATARS:
            raise DomainError(422, "Choose an available profile color and avatar.")
        statement(connection, """UPDATE users SET display_name=:name,color=:color,avatar_key=:avatar
            WHERE id=:id AND household_id=:household""", name=name, color=color, avatar=avatar,
                  id=target_id, household=actor["household_id"])
        _audit(connection, actor, "member.profile.update")
        connection.commit()
    return {"id": target_id, "displayName": name, "role": target["role"], "color": color, "avatar": avatar}


def set_disabled(database, actor, target_id, disabled):
    if type(disabled) is not bool:
        raise DomainError(422, "Choose whether the account is active.")
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        target = _member(connection, actor, target_id)
        if not _may_manage_target(actor, target, "members.access.manage"):
            raise DomainError(403, "You are not allowed to change this account.")
        disabled_at = datetime.now(timezone.utc).isoformat() if disabled else None
        statement(connection, """UPDATE users SET disabled_at=:disabled WHERE id=:id AND household_id=:household""",
                  disabled=disabled_at, id=target_id, household=actor["household_id"])
        if disabled:
            statement(connection, """DELETE FROM sessions WHERE (user_id=:id OR parent_user_id=:id)
                AND EXISTS (SELECT 1 FROM users u WHERE u.id=sessions.user_id
                    AND u.household_id=:household)""",
                id=target_id, household=actor["household_id"])
        _audit(connection, actor, "member.disable" if disabled else "member.reactivate")
        connection.commit()
    return {"id": target_id, "active": not disabled}


def reset_password(database, actor, target_id, password):
    if not isinstance(password, str) or not 12 <= len(password) <= 200:
        raise DomainError(422, "Choose a password between 12 and 200 characters.")
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        target = _member(connection, actor, target_id)
        if not _may_manage_target(actor, target, "members.password.reset"):
            raise DomainError(403, "You are not allowed to reset this account password.")
        statement(connection, """UPDATE users SET password_hash=:password WHERE id=:id AND household_id=:household""",
                  password=hash_password(password), id=target_id, household=actor["household_id"])
        statement(connection, """DELETE FROM sessions WHERE (user_id=:id OR parent_user_id=:id)
            AND EXISTS (SELECT 1 FROM users u WHERE u.id=sessions.user_id
                AND u.household_id=:household)""",
            id=target_id, household=actor["household_id"])
        _audit(connection, actor, "member.password.reset")
        connection.commit()
    return {"id": target_id, "sessionsRevoked": True}


def list_sessions(database, actor, target_id=None, current_id=None):
    target_id = target_id or actor["id"]
    with database.connect() as connection:
        target = _member(connection, actor, target_id)
        if actor["id"] != target_id and not _may_manage_target(actor, target, "sessions.manage.household"):
            raise DomainError(403, "You are not allowed to view this account's sessions.")
        rows = statement(connection, """SELECT device_id,created_at,expires_at,device_name FROM sessions
            WHERE (user_id=:member OR parent_user_id=:member) AND device_id IS NOT NULL AND expires_at>:now
            AND EXISTS (SELECT 1 FROM users u WHERE u.id=sessions.user_id AND u.household_id=:household)
            ORDER BY created_at DESC,device_id""",
                         member=target_id, household=actor["household_id"],
                         now=datetime.now(timezone.utc).isoformat()).mappings()
        return [{"id": row["device_id"], "createdAt": row["created_at"], "expiresAt": row["expires_at"],
                 "deviceName": row["device_name"], "current": row["device_id"] == current_id} for row in rows]


def revoke_session(database, actor, session_id, current_id=None):
    try:
        if not isinstance(session_id, str) or str(uuid.UUID(session_id)) != session_id:
            raise ValueError
    except ValueError:
        raise DomainError(404, "This session was not found.")
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        target = statement(connection, """SELECT u.id,u.role,s.parent_user_id,s.device_id FROM sessions s JOIN users u ON u.id=s.user_id
            WHERE s.device_id=:session AND u.household_id=:household""",
                            session=session_id, household=actor["household_id"]).mappings().first()
        if not target:
            raise DomainError(404, "This session was not found.")
        allowed = (target["id"] == actor["id"] or target["parent_user_id"] == actor["id"]
                   or _may_manage_target(actor, target, "sessions.manage.household"))
        if not allowed:
            raise DomainError(403, "You are not allowed to revoke this session.")
        statement(connection, """DELETE FROM sessions WHERE device_id=:session
            AND EXISTS (SELECT 1 FROM users u WHERE u.id=sessions.user_id AND u.household_id=:household)""",
            session=session_id, household=actor["household_id"])
        _audit(connection, actor, "session.revoke")
        connection.commit()
    return {"revoked": True, "current": session_id == current_id}


def _require_permission(actor, permission, message):
    try:
        role = actor["role"]
    except (TypeError, KeyError, IndexError):
        role = None
    if not permissions.allowed(role, permission):
        raise DomainError(403, message)


def _audit_invitation(connection, actor, action, object_id):
    statement(connection, """INSERT INTO audit_log(id,household_id,actor_id,action,object_id)
        VALUES(:id,:household,:actor,:action,:object)""", id=str(uuid.uuid4()),
        household=actor["household_id"], actor=actor["id"], action=action, object=object_id)


def create_invitation(database, actor, role):
    _require_permission(actor, "invitations.manage", "You are not allowed to create household invitations.")
    if role == "admin":
        raise DomainError(403, "Invitations cannot grant administrator access.")
    if not isinstance(role, str) or role not in INVITABLE_ROLES:
        raise DomainError(422, "Choose an available household role.")
    code = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    invitation_id = str(uuid.uuid4())
    expires = (now + timedelta(days=7)).isoformat()
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        statement(connection, """INSERT INTO household_invitations
            (id,household_id,created_by,role,code_hash,created_at,expires_at)
            VALUES(:id,:household,:actor,:role,:code,:created,:expires)""",
            id=invitation_id, household=actor["household_id"], actor=actor["id"], role=role,
            code=hashlib.sha256(code.encode()).hexdigest(), created=now.isoformat(), expires=expires)
        _audit_invitation(connection, actor, "invitation.create", invitation_id)
        connection.commit()
    return {"id": invitation_id, "role": role, "code": code, "expiresAt": expires}


def list_invitations(database, actor):
    _require_permission(actor, "invitations.manage", "You are not allowed to view household invitations.")
    now = datetime.now(timezone.utc).isoformat()
    with database.connect() as connection:
        rows = statement(connection, """SELECT id,role,created_at,expires_at,consumed_at,revoked_at
            FROM household_invitations WHERE household_id=:household
            ORDER BY created_at DESC,id""", household=actor["household_id"]).mappings()
        return [{"id": row["id"], "role": row["role"], "createdAt": row["created_at"],
                 "expiresAt": row["expires_at"],
                 "status": "used" if row["consumed_at"] else "revoked" if row["revoked_at"]
                 else "expired" if row["expires_at"] <= now else "active"} for row in rows]


def revoke_invitation(database, actor, invitation_id):
    _require_permission(actor, "invitations.manage", "You are not allowed to revoke household invitations.")
    if not isinstance(invitation_id, str) or len(invitation_id) > 64:
        raise DomainError(404, "This invitation was not found.")
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        invitation = statement(connection, """SELECT id,consumed_at,revoked_at FROM household_invitations
            WHERE id=:id AND household_id=:household""", id=invitation_id,
                                household=actor["household_id"]).mappings().first()
        if not invitation:
            raise DomainError(404, "This invitation was not found.")
        if invitation["consumed_at"]:
            raise DomainError(409, "This invitation has already been used.")
        statement(connection, """UPDATE household_invitations SET revoked_at=:now
            WHERE id=:id AND household_id=:household AND revoked_at IS NULL""",
            now=datetime.now(timezone.utc).isoformat(), id=invitation_id,
            household=actor["household_id"])
        _audit_invitation(connection, actor, "invitation.revoke", invitation_id)
        connection.commit()
    return {"revoked": True}


def redeem_invitation(database, code, username, display_name, password, color="#78937D", avatar="person"):
    if (not isinstance(code, str) or not INVITATION_PATTERN.fullmatch(code)
            or not isinstance(username, str) or not isinstance(display_name, str)
            or not isinstance(password, str) or not 12 <= len(password) <= 200):
        raise DomainError(422, "Check the invitation and account details.")
    username = clean(username, 40)
    display_name = clean(display_name, 70)
    if not username or len(username) < 3 or not display_name:
        raise DomainError(422, "Enter a name and username with at least 3 characters.")
    if not isinstance(color, str) or color not in COLORS or not isinstance(avatar, str) or avatar not in AVATARS:
        raise DomainError(422, "Choose an available profile color and avatar.")
    now = datetime.now(timezone.utc).isoformat()
    code_hash = hashlib.sha256(code.encode()).hexdigest()
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        invitation = statement(connection, """SELECT id,household_id,created_by,role FROM household_invitations
            WHERE code_hash=:code AND consumed_at IS NULL AND revoked_at IS NULL AND expires_at>:now""",
            code=code_hash, now=now).mappings().first()
        if not invitation:
            raise DomainError(404, "This invitation is invalid or expired.")
        if statement(connection, "SELECT 1 FROM users WHERE username=:username COLLATE NOCASE",
                     username=username).first():
            raise DomainError(409, "That username is already in use.")
        user_id = str(uuid.uuid4())
        try:
            statement(connection, """INSERT INTO users
                (id,household_id,username,password_hash,display_name,role,color,avatar_key)
                VALUES(:id,:household,:username,:password,:name,:role,:color,:avatar)""",
                id=user_id, household=invitation["household_id"], username=username,
                password=hash_password(password), name=display_name, role=invitation["role"],
                color=color, avatar=avatar)
        except IntegrityError:
            raise DomainError(409, "That username is already in use.") from None
        statement(connection, """UPDATE household_invitations SET consumed_at=:now
            WHERE id=:id AND household_id=:household AND consumed_at IS NULL""",
            now=now, id=invitation["id"], household=invitation["household_id"])
        statement(connection, """INSERT INTO audit_log(id,household_id,actor_id,action,object_id)
            VALUES(:id,:household,:actor,'invitation.claim',:object)""", id=str(uuid.uuid4()),
            household=invitation["household_id"], actor=user_id, object=invitation["id"])
        connection.commit()
    return {"id": user_id, "displayName": display_name, "role": invitation["role"],
            "color": color, "avatar": avatar, "managedProfile": False}


def create_managed_child(database, actor, display_name, color="#78937D", avatar="person"):
    _require_permission(actor, "members.manage", "You are not allowed to create a managed profile.")
    display_name = clean(display_name, 70) if isinstance(display_name, str) else ""
    if not display_name:
        raise DomainError(422, "Enter a name for the managed profile.")
    if not isinstance(color, str) or color not in COLORS or not isinstance(avatar, str) or avatar not in AVATARS:
        raise DomainError(422, "Choose an available profile color and avatar.")
    user_id = str(uuid.uuid4())
    username = "managed-" + uuid.uuid4().hex
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        statement(connection, """INSERT INTO users
            (id,household_id,username,password_hash,display_name,role,color,avatar_key,managed_profile)
            VALUES(:id,:household,:username,:password,:name,'child',:color,:avatar,1)""",
            id=user_id, household=actor["household_id"], username=username,
            password=hash_password(secrets.token_urlsafe(48)), name=display_name,
            color=color, avatar=avatar)
        _audit(connection, actor, "member.managed.create")
        connection.commit()
    return {"id": user_id, "displayName": display_name, "role": "child",
            "color": color, "avatar": avatar, "managedProfile": True}


def set_parent_pin(database, actor, pin):
    _require_permission(actor, "parent_pin.manage", "You are not allowed to manage the parent PIN.")
    if not isinstance(pin, str) or not PIN_PATTERN.fullmatch(pin):
        raise DomainError(422, "Choose a numeric parent PIN between 6 and 12 digits.")
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        statement(connection, "UPDATE households SET parent_pin_hash=:pin WHERE id=:household",
                  pin=hash_password(pin), household=actor["household_id"])
        statement(connection, "DELETE FROM parent_pin_attempts WHERE household_id=:household",
                  household=actor["household_id"])
        _audit(connection, actor, "parent_pin.set")
        connection.commit()
    return {"configured": True}


def parent_pin_status(database, actor):
    _require_permission(actor, "parent_pin.manage", "You are not allowed to view parent PIN status.")
    with database.connect() as connection:
        configured = statement(connection, "SELECT parent_pin_hash IS NOT NULL FROM households WHERE id=:household",
                               household=actor["household_id"]).scalar_one()
    return {"configured": bool(configured)}


def _verify_parent_pin(connection, household_id, pin):
    if not isinstance(pin, str) or not PIN_PATTERN.fullmatch(pin):
        raise DomainError(422, "Enter the parent PIN.")
    household = statement(connection, "SELECT parent_pin_hash FROM households WHERE id=:household",
                          household=household_id).mappings().first()
    if not household or not household["parent_pin_hash"]:
        connection.commit()
        raise DomainError(409, "A parent PIN has not been configured.")
    now = datetime.now(timezone.utc)
    now_text = now.isoformat()
    attempt = statement(connection, """SELECT failed_count,window_started,blocked_until FROM parent_pin_attempts
        WHERE household_id=:household""", household=household_id).mappings().first()
    if attempt and attempt["blocked_until"] and attempt["blocked_until"] > now_text:
        connection.commit()
        raise DomainError(429, "Too many incorrect PIN attempts. Try again later.")
    started = datetime.fromisoformat(attempt["window_started"]) if attempt else now
    failures = attempt["failed_count"] if attempt else 0
    if now - started >= timedelta(minutes=15):
        started, failures = now, 0
    if not verify_password(pin, household["parent_pin_hash"]):
        failures += 1
        blocked_until = (now + timedelta(minutes=15)).isoformat() if failures >= 5 else None
        statement(connection, """INSERT INTO parent_pin_attempts(household_id,failed_count,window_started,blocked_until)
            VALUES(:household,:failures,:started,:blocked)
            ON CONFLICT(household_id) DO UPDATE SET failed_count=excluded.failed_count,
            window_started=excluded.window_started,blocked_until=excluded.blocked_until""",
            household=household_id, failures=failures, started=started.isoformat(), blocked=blocked_until)
        connection.commit()
        raise DomainError(429 if failures >= 5 else 403,
                          "Too many incorrect PIN attempts. Try again later." if failures >= 5
                          else "The parent PIN did not match.")
    statement(connection, "DELETE FROM parent_pin_attempts WHERE household_id=:household",
              household=household_id)


def switch_profile(database, actor, session_hash, target_id, pin):
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        session = statement(connection, """SELECT s.user_id,s.parent_user_id,u.household_id,u.role,u.managed_profile
            FROM sessions s JOIN users u ON u.id=s.user_id
            WHERE s.id_hash=:session AND u.household_id=:household AND u.disabled_at IS NULL""",
            session=session_hash, household=actor["household_id"]).mappings().first()
        if not session or session["user_id"] != actor["id"]:
            raise DomainError(401, "Sign in to continue.")
        if target_id is None:
            if not session["managed_profile"] or session["role"] != "child" or not session["parent_user_id"]:
                raise DomainError(403, "This profile cannot switch back to an adult account.")
            parent = statement(connection, """SELECT id FROM users WHERE id=:parent AND household_id=:household
                AND role IN ('owner','admin','adult') AND disabled_at IS NULL""",
                parent=session["parent_user_id"], household=actor["household_id"]).first()
            if not parent:
                raise DomainError(403, "The linked adult profile is not available.")
            _verify_parent_pin(connection, actor["household_id"], pin)
            statement(connection, """UPDATE sessions SET user_id=:parent,parent_user_id=NULL WHERE id_hash=:session
                AND EXISTS (SELECT 1 FROM users u WHERE u.id=sessions.user_id AND u.household_id=:household)""",
                      parent=parent[0], session=session_hash, household=actor["household_id"])
            new_user_id = parent[0]
        else:
            _require_permission(actor, "parent_pin.manage", "You are not allowed to switch managed profiles.")
            if session["parent_user_id"] is not None or session["role"] not in {"owner", "admin", "adult"}:
                raise DomainError(403, "Only an adult profile can switch to a managed child profile.")
            target = statement(connection, """SELECT id FROM users WHERE id=:target AND household_id=:household
                AND role='child' AND managed_profile=1 AND disabled_at IS NULL""",
                target=target_id, household=actor["household_id"]).first()
            if not target:
                raise DomainError(404, "This managed household profile was not found.")
            _verify_parent_pin(connection, actor["household_id"], pin)
            statement(connection, """UPDATE sessions SET user_id=:target,parent_user_id=:parent WHERE id_hash=:session
                AND EXISTS (SELECT 1 FROM users u WHERE u.id=sessions.user_id AND u.household_id=:household)""",
                      target=target_id, parent=actor["id"], session=session_hash,
                      household=actor["household_id"])
            new_user_id = target_id
        _audit(connection, actor, "member.profile.switch")
        connection.commit()
    return {"id": new_user_id}
