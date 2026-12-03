"""Persistent SQLite reminders and private in-app notification delivery."""
import json
import calendar
import os
import re
import threading
import time
import uuid
from datetime import date, datetime, time as datetime_time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import text

from app.mutations import DomainError, Mutation, clean, expected_version, row, statement
from app.permissions import allowed

ADULT_ROLES = {"owner", "admin", "adult"}
CATEGORIES = {
    "calendar", "chore", "routine", "habit", "meal", "inventory.expiration",
    "inventory.low_stock", "maintenance", "vehicle", "reward.approval", "announcement",
}
CHILD_CATEGORIES = {"chore", "routine", "habit", "meal"}
RECURRENCES = {"once", "daily", "weekly", "monthly", "yearly"}
MAX_RECIPIENTS = 50
MAX_BATCH = 100
MAX_ATTEMPTS = 5
MAX_ACTIVE_HOUSEHOLD_REMINDERS = 200
MAX_ACTIVE_PERSONAL_REMINDERS = 20
BUDGET_BILL_SOURCE_PREFIX = "budget.bill:"
BUDGET_BILL_CATEGORY = "budget.obligation"
DEVOTIONAL_PLAN_SOURCE_PREFIX = "devotional.plan:"
DEVOTIONAL_PLAN_CATEGORY = "devotional"


def _public_category(record):
    """Expose bill-source reminders distinctly while retaining the v020 DB allowlist."""
    if str(record.get("source_key") or "").startswith(BUDGET_BILL_SOURCE_PREFIX):
        return BUDGET_BILL_CATEGORY
    if str(record.get("source_key") or "").startswith(DEVOTIONAL_PLAN_SOURCE_PREFIX):
        return DEVOTIONAL_PLAN_CATEGORY
    return record["category"]


def _require(actor, permission, message):
    try:
        role = actor["role"]
    except (TypeError, KeyError, IndexError):
        role = None
    if not allowed(role, permission):
        raise DomainError(403, message)


def _parse_time(value, *, required=True):
    if value is None and not required:
        return None
    if not isinstance(value, str):
        raise DomainError(422, "Choose a valid reminder date and time.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise DomainError(422, "Choose a valid reminder date and time.") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise DomainError(422, "Reminder times must include a timezone.")
    return parsed.astimezone(timezone.utc)


def _iso(value):
    utc_value = value.astimezone(timezone.utc)
    precision = "microseconds" if utc_value.microsecond else "seconds"
    return utc_value.isoformat(timespec=precision)


def _clean_clock(value):
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
        raise DomainError(422, "Quiet hours must use 24-hour HH:MM times.")
    return value


def _zone(value):
    try:
        return ZoneInfo(value)
    except (TypeError, ValueError, ZoneInfoNotFoundError):
        raise DomainError(422, "Choose a supported household timezone.") from None


def _quiet_end(now, quiet_start, quiet_end, tz_name):
    if not quiet_start or not quiet_end or quiet_start == quiet_end:
        return now
    zone = _zone(tz_name)
    local = now.astimezone(zone)
    current_clock = local.strftime("%H:%M")
    if quiet_start < quiet_end:
        in_quiet = quiet_start <= current_clock < quiet_end
        end_day = local.date()
    else:
        in_quiet = current_clock >= quiet_start or current_clock < quiet_end
        end_day = local.date() if current_clock < quiet_end else (local + timedelta(days=1)).date()
    if not in_quiet:
        return now
    hour, minute = map(int, quiet_end.split(":"))
    end_local = datetime(end_day.year, end_day.month, end_day.day, hour, minute, tzinfo=zone)
    return end_local.astimezone(timezone.utc)


def _first_valid_local_minute(candidate):
    """Move a recurring wall-clock time through a DST gap to its first valid minute."""
    zone = candidate.tzinfo
    local = candidate.replace(tzinfo=None)
    for _ in range(181):
        aware = local.replace(tzinfo=zone, fold=0)
        if aware.astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None) == local:
            return aware
        local += timedelta(minutes=1)
    return candidate


def _advance_occurrence(due, now, recurrence, interval, tz_name):
    if recurrence == "once":
        return None
    zone = _zone(tz_name)
    candidate = due.astimezone(zone)
    now_local = now.astimezone(zone)
    for _ in range(4096):
        if recurrence == "daily":
            candidate += timedelta(days=interval)
        elif recurrence == "weekly":
            candidate += timedelta(weeks=interval)
        elif recurrence == "monthly":
            month = candidate.month - 1 + interval
            year = candidate.year + month // 12
            month = month % 12 + 1
            day = min(candidate.day, calendar.monthrange(year, month)[1])
            candidate = candidate.replace(year=year, month=month, day=day)
        elif recurrence == "yearly":
            year = candidate.year + interval
            day = min(candidate.day, calendar.monthrange(year, candidate.month)[1])
            candidate = candidate.replace(year=year, day=day)
        candidate = _first_valid_local_minute(candidate)
        if candidate > now_local:
            return candidate.astimezone(timezone.utc)
    # The bounded catch-up prevents a very old recurring job monopolizing the
    # worker. Resume from the current time while keeping its scheduled cadence.
    base = now_local
    if recurrence == "daily":
        candidate = base + timedelta(days=interval)
    elif recurrence == "weekly":
        candidate = base + timedelta(weeks=interval)
    elif recurrence == "monthly":
        month = base.month - 1 + interval
        year = base.year + month // 12
        month = month % 12 + 1
        day = min(base.day, calendar.monthrange(year, month)[1])
        candidate = base.replace(year=year, month=month, day=day)
    else:
        year = base.year + interval
        day = min(base.day, calendar.monthrange(year, base.month)[1])
        candidate = base.replace(year=year, day=day)
    candidate = _first_valid_local_minute(candidate)
    return candidate.astimezone(timezone.utc)


def _serialize_reminder(record):
    return {"id": record["id"], "title": record["title"], "body": record["body"],
            "category": _public_category(record), "dueAt": record["due_at"],
            "recurrence": record["recurrence"], "interval": record["interval_count"],
            "memberIds": json.loads(record["member_ids"]), "state": record["state"],
            "version": record["version"], "createdBy": record["created_by"],
            "editable": record["source_key"] is None,
            "createdAt": record["created_at"]}


def _serialize_notification(record):
    return {"id": record["id"], "category": record["category"], "title": record["title"],
            "body": record["body"], "availableAt": record["available_at"],
            "createdAt": record["created_at"], "readAt": record["read_at"]}


def sync_source_reminder(connection, actor, *, key, category, signature, title, body, due_at,
                         recipient_roles=None, recipient_ids=None, recurrence="once", interval=1,
                         created_by=None, preserve_due_when_same=False):
    household = actor["household_id"]
    created_by = created_by or actor["id"]
    if recurrence not in RECURRENCES or type(interval) is not int or not 1 <= interval <= 365:
        raise DomainError(422, "Choose a supported reminder schedule.")
    if recurrence == "once" and interval != 1:
        raise DomainError(422, "One-time reminders use a single interval.")
    existing = row(connection, """SELECT * FROM scheduled_reminders
        WHERE household_id=:household AND source_key=:key""", household=household, key=key)
    recipients = []
    if signature is not None:
        if recipient_ids is not None:
            requested = sorted(set(recipient_ids))
            if any(not isinstance(member_id, str) or not member_id for member_id in requested):
                raise DomainError(422, "Choose valid reminder recipients.")
            if requested:
                params = {"household": household}
                placeholders = []
                for index, member_id in enumerate(requested):
                    key_name = f"member_{index}"
                    params[key_name] = member_id
                    placeholders.append(f":{key_name}")
                eligible = statement(connection, f"""SELECT id,role,disabled_at FROM users
                    WHERE household_id=:household AND id IN ({','.join(placeholders)})""",
                    **params).mappings().all()
                by_id = {member["id"]: member for member in eligible}
                if set(by_id) != set(requested) or any(member["role"] == "display" for member in eligible):
                    raise DomainError(404, "A selected reminder recipient was not found.")
                recipients = [member_id for member_id in requested if by_id[member_id]["disabled_at"] is None]
        else:
            params = {"household": household}
            if recipient_roles is None:
                role_clause = "role!='display'"
            else:
                roles = sorted(set(recipient_roles))
                if roles:
                    params.update({f"role_{index}": role for index, role in enumerate(roles)})
                    role_clause = "role IN (" + ",".join(f":role_{index}" for index in range(len(roles))) + ")"
                else:
                    role_clause = "0"
            recipients = [member[0] for member in statement(connection, f"""SELECT id FROM users
                WHERE household_id=:household AND disabled_at IS NULL AND {role_clause} ORDER BY id""",
                **params).all()]
        if not recipients:
            signature = None
    if signature is None:
        if existing and existing["source_signature"] is not None:
            state = "cancelled" if existing["state"] == "active" else existing["state"]
            statement(connection, """UPDATE scheduled_reminders SET source_signature=NULL,state=:state,
                retry_at=NULL,last_error=NULL,version=version+1,updated_at=CURRENT_TIMESTAMP
                WHERE id=:id AND household_id=:household""",
                state=state, id=existing["id"], household=household)
        return
    members_json = json.dumps(recipients, separators=(",", ":"))
    if not existing:
        statement(connection, """INSERT INTO scheduled_reminders
            (id,household_id,created_by,title,body,category,due_at,recurrence,interval_count,
             member_ids,state,source_key,source_signature)
            VALUES(:id,:household,:created_by,:title,:body,:category,:due,:recurrence,:interval,:members,
                   'active',:key,:signature)""",
            id=str(uuid.uuid4()), household=household, created_by=created_by, title=title,
            body=body, category=category, due=due_at, recurrence=recurrence, interval=interval, members=members_json,
            key=key, signature=signature)
        return

    if existing["source_signature"] == signature:
        keep_due = existing["due_at"] if preserve_due_when_same else due_at
        if existing["state"] == "active" and (
            existing["created_by"] != created_by or existing["title"] != title or existing["body"] != body
            or existing["member_ids"] != members_json or existing["due_at"] != keep_due
            or existing["recurrence"] != recurrence or existing["interval_count"] != interval
        ):
            statement(connection, """UPDATE scheduled_reminders SET created_by=:created_by,title=:title,body=:body,
                member_ids=:members,due_at=:due,recurrence=:recurrence,interval_count=:interval,
                version=version+1,updated_at=CURRENT_TIMESTAMP WHERE id=:id AND household_id=:household""",
                created_by=created_by, title=title, body=body, members=members_json, due=keep_due,
                recurrence=recurrence, interval=interval, id=existing["id"], household=household)
        return

    statement(connection, """UPDATE scheduled_reminders SET created_by=:created_by,title=:title,body=:body,
        category=:category,due_at=:due,recurrence=:recurrence,interval_count=:interval,member_ids=:members,state='active',
        attempts=0,retry_at=NULL,last_error=NULL,source_signature=:signature,version=version+1,
        updated_at=CURRENT_TIMESTAMP WHERE id=:id AND household_id=:household""",
        created_by=created_by, title=title, body=body, category=category, due=due_at,
        recurrence=recurrence, interval=interval,
        members=members_json, signature=signature, id=existing["id"], household=household)


def sync_date_reminder(connection, actor, *, key, category, title, local_date, body="",
                       recipient_roles=None):
    """Create or update a one-time reminder for 9 a.m. in the household timezone."""
    if not local_date:
        signature = None
        due_at = None
    else:
        try:
            parsed_date = datetime.strptime(str(local_date)[:10], "%Y-%m-%d").date()
            zone = _zone(actor["timezone"])
        except (ValueError, TypeError):
            raise DomainError(422, "Choose a supported household reminder date.") from None
        signature = f"date:{parsed_date.isoformat()}"
        due_at = _iso(datetime.combine(parsed_date, datetime_time(9, 0), tzinfo=zone))
    sync_source_reminder(connection, actor, key=key, category=category, signature=signature,
                         title=title, body=body, due_at=due_at, recipient_roles=recipient_roles)


def sync_daily_reminder(connection, actor, *, key, category, title, body, local_date, local_time,
                        local_end_date, recipient_roles=None, recipient_ids=None):
    """Create/update a generic daily job between household-local dates."""
    if not local_date or not local_time or not local_end_date:
        sync_source_reminder(connection, actor, key=key, category=category, signature=None,
                             title=title, body=body, due_at=None, recurrence="daily",
                             recipient_roles=recipient_roles, recipient_ids=recipient_ids)
        return
    if not isinstance(local_time, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", local_time):
        raise DomainError(422, "Choose a valid reminder time.")
    try:
        start_date = date.fromisoformat(local_date)
        end_date = date.fromisoformat(local_end_date)
        zone = _zone(actor["timezone"])
    except (TypeError, ValueError):
        raise DomainError(422, "Choose a valid reminder date and time.") from None
    if end_date < start_date:
        raise DomainError(422, "Choose a valid reminder date range.")
    try:
        hour, minute = map(int, local_time.split(":"))
        local_now = datetime.now(timezone.utc).astimezone(zone).date()
        first_date = max(start_date, local_now)
        if first_date > local_now + timedelta(days=3650):
            raise DomainError(422, "Choose a reminder date within the supported ten-year range.")
        due = datetime.combine(first_date, datetime_time(hour, minute), tzinfo=zone)
    except (OverflowError, ValueError):
        raise DomainError(422, "Choose a valid reminder date and time.") from None
    signature = f"daily:{start_date.isoformat()}:{local_time}:{end_date.isoformat()}"
    if first_date > end_date:
        signature = None
        due_at = None
    else:
        due_at = _iso(due)
    sync_source_reminder(connection, actor, key=key, category=category, signature=signature,
                         title=title, body=body, due_at=due_at, recipient_roles=recipient_roles,
                         recipient_ids=recipient_ids, recurrence="daily", interval=1,
                         preserve_due_when_same=True)


def sync_inventory_reminders(connection, actor, item, *, archived=False):
    """Synchronize local expiry/low-stock jobs in the caller's inventory transaction."""
    item_id = item["id"]
    title = item["title"]
    expiry = item.get("expires_on")
    if archived or not expiry:
        expiry_signature = None
    else:
        expiry_signature = str(expiry)[:10]
    sync_date_reminder(connection, actor, key=f"inventory.expiration:{item_id}",
                       category="inventory.expiration", title=f"Inventory expires today: {title}",
                       local_date=expiry_signature, body="Check this item’s date and stock.")

    low = bool(item.get("low")) and not archived
    low_signature = "low" if low else None
    low_due = datetime.now(timezone.utc).isoformat(timespec="microseconds") if low else None
    sync_source_reminder(connection, actor, key=f"inventory.low_stock:{item_id}",
                         category="inventory.low_stock", signature=low_signature,
                         title=f"Low stock: {title}", body="This item is at or below its stock threshold.",
                         due_at=low_due, preserve_due_when_same=True)


def preferences(database, actor):
    _require(actor, "notifications.read.self", "You are not allowed to view notifications.")
    with database.connect() as connection:
        record = row(connection, """SELECT p.enabled,p.quiet_start,p.quiet_end,p.timezone,h.timezone household_timezone
            FROM households h LEFT JOIN notification_preferences p
              ON p.household_id=h.id AND p.user_id=:user
            WHERE h.id=:household""", user=actor["id"], household=actor["household_id"])
    if not record:
        raise DomainError(404, "This household profile was not found.")
    return {"enabled": bool(record["enabled"]) if record["enabled"] is not None else True,
            "quietStart": record["quiet_start"], "quietEnd": record["quiet_end"],
            "timezone": record["timezone"] or record["household_timezone"]}


def set_preferences(database, actor, data):
    _require(actor, "notifications.preferences.self", "You are not allowed to change notification preferences.")
    if set(data) - {"enabled", "quietStart", "quietEnd", "timezone", "mutationId"}:
        raise DomainError(422, "Check the notification preference fields and try again.")
    enabled = data.get("enabled", True)
    if type(enabled) is not bool:
        raise DomainError(422, "Choose whether notifications are enabled.")
    quiet_start = _clean_clock(data.get("quietStart"))
    quiet_end = _clean_clock(data.get("quietEnd"))
    if (quiet_start is None) != (quiet_end is None):
        raise DomainError(422, "Set both quiet-hours times or clear both.")
    with database.connect() as connection:
        household = row(connection, "SELECT timezone FROM households WHERE id=:household", household=actor["household_id"])
        if not household:
            raise DomainError(404, "This household profile was not found.")
        tz_name = data.get("timezone", household["timezone"])
        if not isinstance(tz_name, str) or len(tz_name) > 64:
            raise DomainError(422, "Choose a supported household timezone.")
        _zone(tz_name)
        statement(connection, """INSERT INTO notification_preferences
            (household_id,user_id,enabled,quiet_start,quiet_end,timezone,updated_at)
            VALUES(:household,:user,:enabled,:start,:end,:timezone,CURRENT_TIMESTAMP)
            ON CONFLICT(household_id,user_id) DO UPDATE SET enabled=excluded.enabled,
            quiet_start=excluded.quiet_start,quiet_end=excluded.quiet_end,
            timezone=excluded.timezone,updated_at=CURRENT_TIMESTAMP""",
            household=actor["household_id"], user=actor["id"], enabled=int(enabled),
            start=quiet_start, end=quiet_end, timezone=tz_name)
        connection.commit()
    return preferences(database, actor)


def create_reminder(database, actor, data):
    adult = actor["role"] in ADULT_ROLES
    if adult:
        _require(actor, "reminders.manage", "You are not allowed to create household reminders.")
    else:
        _require(actor, "reminder.create.self", "This account cannot create reminders.")
    allowed_fields = {"mutationId", "title", "body", "category", "dueAt", "memberIds", "recurrence", "interval"}
    if set(data) - allowed_fields:
        raise DomainError(422, "Check the reminder fields and try again.")
    title = clean(data.get("title"), 120, required=True)
    body = clean(data.get("body", ""), 700)
    category = data.get("category")
    if not isinstance(category, str) or category not in CATEGORIES:
        raise DomainError(422, "Choose an available reminder category.")
    if not adult and category not in CHILD_CATEGORIES:
        raise DomainError(403, "This account can only create personal routine reminders.")
    due = _parse_time(data.get("dueAt"))
    now = datetime.now(timezone.utc)
    if due < now - timedelta(days=3650) or due > now + timedelta(days=3650):
        raise DomainError(422, "Choose a reminder time within the supported ten-year range.")
    recurrence = data.get("recurrence", "once")
    if not isinstance(recurrence, str) or recurrence not in RECURRENCES:
        raise DomainError(422, "Choose a supported reminder frequency.")
    interval = data.get("interval", 1)
    if type(interval) is not int or not 1 <= interval <= 52:
        raise DomainError(422, "Reminder frequency interval must be from 1 to 52.")
    if recurrence == "once" and interval != 1:
        raise DomainError(422, "One-time reminders use an interval of one.")
    requested_members = data.get("memberIds")
    if requested_members is None:
        if adult:
            with database.connect() as connection:
                requested_members = [record[0] for record in statement(connection, """SELECT id FROM users
                    WHERE household_id=:household AND disabled_at IS NULL AND role!='display' ORDER BY id""",
                    household=actor["household_id"]).all()]
        else:
            requested_members = [actor["id"]]
    if not isinstance(requested_members, list) or len(requested_members) > MAX_RECIPIENTS or any(
        not isinstance(member, str) or not member for member in requested_members
    ):
        raise DomainError(422, "Choose household members for this reminder.")
    recipient_ids = sorted(set(requested_members))
    if not recipient_ids:
        raise DomainError(422, "Choose at least one household member.")
    if not adult and recipient_ids != [actor["id"]]:
        raise DomainError(403, "This account can only create reminders for itself.")
    identifier = str(uuid.uuid4())
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        mutation = Mutation(connection, actor, "reminder.create", data, None)
        if mutation.replay_id:
            record = row(connection, """SELECT * FROM scheduled_reminders WHERE id=:id
                AND household_id=:household""", id=mutation.replay_id, household=actor["household_id"])
            if not record:
                raise DomainError(409, "This reminder request could not be replayed.")
            connection.commit()
            return 201, _serialize_reminder(record)
        active_limit = MAX_ACTIVE_HOUSEHOLD_REMINDERS if adult else MAX_ACTIVE_PERSONAL_REMINDERS
        active_count = statement(connection, """SELECT count(*) FROM scheduled_reminders
            WHERE household_id=:household AND state='active' AND source_key IS NULL
            AND (:adult=1 OR created_by=:actor)""",
            household=actor["household_id"], adult=int(adult), actor=actor["id"]).scalar_one()
        if active_count >= active_limit:
            raise DomainError(429, "This household has reached its active reminder limit.")
        members = statement(connection, """SELECT id,role FROM users WHERE household_id=:household
            AND disabled_at IS NULL""", household=actor["household_id"]).all()
        eligible_members = {record[0] for record in members if record[1] != "display"}
        found = set(recipient_ids) & eligible_members
        if found != set(recipient_ids):
            raise DomainError(404, "A selected household member was not found.")
        record = {"id": identifier, "household_id": actor["household_id"], "created_by": actor["id"],
                  "title": title, "body": body, "category": category, "due_at": _iso(due),
                  "recurrence": recurrence, "interval_count": interval,
                  "member_ids": json.dumps(recipient_ids), "state": "active", "version": 1}
        statement(connection, """INSERT INTO scheduled_reminders
            (id,household_id,created_by,title,body,category,due_at,recurrence,interval_count,member_ids,state)
            VALUES(:id,:household_id,:created_by,:title,:body,:category,:due_at,:recurrence,:interval_count,:member_ids,:state)""",
            **record)
        record = row(connection, """SELECT * FROM scheduled_reminders
            WHERE id=:id AND household_id=:household""",
            id=identifier, household=actor["household_id"])
        mutation.finish(identifier, 1)
        connection.commit()
    return 201, _serialize_reminder(record)


def update_reminder(database, actor, reminder_id, data):
    adult = actor["role"] in ADULT_ROLES
    if adult:
        _require(actor, "reminders.manage", "You are not allowed to edit household reminders.")
    else:
        _require(actor, "reminder.create.self", "This account cannot edit reminders.")
    allowed_fields = {"mutationId", "expectedVersion", "title", "body", "category", "dueAt",
                      "memberIds", "recurrence", "interval"}
    if set(data) - allowed_fields:
        raise DomainError(422, "Check the reminder fields and try again.")
    expected = expected_version(data)
    title = clean(data.get("title"), 120, required=True)
    body = clean(data.get("body", ""), 700)
    category = data.get("category")
    if not isinstance(category, str) or category not in CATEGORIES:
        raise DomainError(422, "Choose an available reminder category.")
    if not adult and category not in CHILD_CATEGORIES:
        raise DomainError(403, "This account can only create personal routine reminders.")
    due = _parse_time(data.get("dueAt"))
    now = datetime.now(timezone.utc)
    if due < now - timedelta(days=3650) or due > now + timedelta(days=3650):
        raise DomainError(422, "Choose a reminder time within the supported ten-year range.")
    recurrence = data.get("recurrence", "once")
    if not isinstance(recurrence, str) or recurrence not in RECURRENCES:
        raise DomainError(422, "Choose a supported reminder frequency.")
    interval = data.get("interval", 1)
    if type(interval) is not int or not 1 <= interval <= 52:
        raise DomainError(422, "Reminder frequency interval must be from 1 to 52.")
    if recurrence == "once" and interval != 1:
        raise DomainError(422, "One-time reminders use an interval of one.")
    requested_members = data.get("memberIds")
    if not isinstance(requested_members, list) or len(requested_members) > MAX_RECIPIENTS or any(
        not isinstance(member, str) or not member for member in requested_members
    ):
        raise DomainError(422, "Choose household members for this reminder.")
    recipient_ids = sorted(set(requested_members))
    if not recipient_ids:
        raise DomainError(422, "Choose at least one household member.")
    if not adult and recipient_ids != [actor["id"]]:
        raise DomainError(403, "This account can only create reminders for itself.")

    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        record = row(connection, """SELECT * FROM scheduled_reminders
            WHERE id=:id AND household_id=:household""",
            id=reminder_id, household=actor["household_id"])
        if not record:
            raise DomainError(404, "This reminder was not found.")
        if not adult and record["created_by"] != actor["id"]:
            raise DomainError(404, "This reminder was not found.")
        mutation = Mutation(connection, actor, "reminder.update", data, reminder_id)
        if mutation.replay_id:
            replay = row(connection, """SELECT * FROM scheduled_reminders
                WHERE id=:id AND household_id=:household""",
                id=mutation.replay_id, household=actor["household_id"])
            if not replay:
                raise DomainError(409, "This reminder request could not be replayed.")
            connection.commit()
            return _serialize_reminder(replay)
        if record["source_key"] is not None:
            raise DomainError(409, "Edit this reminder from its household record.")
        if record["state"] != "active":
            raise DomainError(409, "This reminder is no longer active.")
        try:
            existing_members = json.loads(record["member_ids"])
        except (TypeError, ValueError):
            raise DomainError(409, "This reminder needs to be refreshed before editing.") from None
        if not adult and (existing_members != [actor["id"]] or record["category"] not in CHILD_CATEGORIES):
            raise DomainError(404, "This reminder was not found.")
        creator = row(connection, "SELECT role FROM users WHERE id=:id AND household_id=:household",
                      id=record["created_by"], household=actor["household_id"])
        if creator and creator["role"] == "child" and (
            recipient_ids != [record["created_by"]] or category not in CHILD_CATEGORIES
        ):
            raise DomainError(403, "Child-created reminders must remain personal low-risk reminders.")
        if record["version"] != expected:
            raise DomainError(409, "This reminder changed. Refresh and try again.")
        eligible = {member[0] for member in statement(connection, """SELECT id FROM users
            WHERE household_id=:household AND disabled_at IS NULL AND role!='display'""",
            household=actor["household_id"]).all()}
        if not set(recipient_ids).issubset(eligible):
            raise DomainError(404, "A selected household member was not found.")
        statement(connection, """UPDATE scheduled_reminders SET title=:title,body=:body,category=:category,
            due_at=:due,recurrence=:recurrence,interval_count=:interval,member_ids=:members,
            attempts=0,retry_at=NULL,last_error=NULL,version=version+1,updated_at=CURRENT_TIMESTAMP
            WHERE id=:id AND household_id=:household AND source_key IS NULL AND state='active' AND version=:version""",
            title=title, body=body, category=category, due=_iso(due), recurrence=recurrence,
            interval=interval, members=json.dumps(recipient_ids, separators=(",", ":")),
            id=reminder_id, household=actor["household_id"], version=expected)
        updated = row(connection, """SELECT * FROM scheduled_reminders
            WHERE id=:id AND household_id=:household""",
            id=reminder_id, household=actor["household_id"])
        if not updated or updated["version"] != expected + 1:
            raise DomainError(409, "This reminder changed. Refresh and try again.")
        mutation.finish(reminder_id, expected + 1)
        connection.commit()
    return _serialize_reminder(updated)


def load(database, actor, *, now=None):
    _require(actor, "notifications.read.self", "You are not allowed to view notifications.")
    now_text = _iso(_parse_time(now)) if now else _iso(datetime.now(timezone.utc))
    role = actor["role"]
    with database.connect() as connection:
        inbox = statement(connection, """SELECT id,category,title,body,available_at,created_at,read_at
            FROM notifications WHERE household_id=:household AND user_id=:user AND available_at<=:now
            ORDER BY created_at DESC,id DESC LIMIT 100""", household=actor["household_id"],
            user=actor["id"], now=now_text).mappings().all()
        unread = statement(connection, """SELECT count(*) FROM notifications
            WHERE household_id=:household AND user_id=:user AND available_at<=:now AND read_at IS NULL""",
            household=actor["household_id"], user=actor["id"], now=now_text).scalar_one()
        if role in ADULT_ROLES:
            reminder_records = statement(connection, """SELECT r.* FROM scheduled_reminders r
                WHERE r.household_id=:household AND r.state='active'
                AND NOT (r.source_key LIKE 'devotional.plan:%' AND r.created_by<>:user AND EXISTS (
                    SELECT 1 FROM reading_plans p WHERE p.household_id=r.household_id
                    AND r.source_key='devotional.plan:' || p.id AND p.visibility='private'))
                ORDER BY r.due_at,r.id LIMIT 100""",
                household=actor["household_id"], user=actor["id"]).mappings().all()
        else:
            reminder_records = statement(connection, """SELECT * FROM scheduled_reminders
                WHERE household_id=:household AND created_by=:user AND state='active' AND member_ids=:members
                ORDER BY due_at,id LIMIT 100""", household=actor["household_id"], user=actor["id"],
                members=json.dumps([actor["id"]], separators=(",", ":"))).mappings().all()
    return {"notifications": [_serialize_notification(record) for record in inbox],
            "unreadCount": unread, "reminders": [_serialize_reminder(record) for record in reminder_records],
            "preferences": preferences(database, actor)}


def mark_read(database, actor, notification_id):
    _require(actor, "notifications.read.self", "You are not allowed to update notification state.")
    if not isinstance(notification_id, str):
        raise DomainError(404, "This notification was not found.")
    with database.connect() as connection:
        result = statement(connection, """UPDATE notifications SET read_at=COALESCE(read_at,:now)
            WHERE id=:id AND household_id=:household AND user_id=:user""",
            now=_iso(datetime.now(timezone.utc)), id=notification_id,
            household=actor["household_id"], user=actor["id"])
        if not result.rowcount:
            raise DomainError(404, "This notification was not found.")
        connection.commit()
    return {"read": True, "id": notification_id}


def cancel_reminder(database, actor, reminder_id, data):
    if actor["role"] not in ADULT_ROLES:
        _require(actor, "reminder.create.self", "This account cannot cancel reminders.")
    if set(data) - {"mutationId", "expectedVersion"}:
        raise DomainError(422, "Check the reminder cancellation fields and try again.")
    expected = data.get("expectedVersion")
    if type(expected) is not int or expected < 1:
        raise DomainError(422, "Refresh this reminder and try again.")
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        record = row(connection, """SELECT id,created_by,state,version FROM scheduled_reminders
            WHERE id=:id AND household_id=:household""", id=reminder_id, household=actor["household_id"])
        if not record:
            raise DomainError(404, "This reminder was not found.")
        if actor["role"] not in ADULT_ROLES and record["created_by"] != actor["id"]:
            raise DomainError(404, "This reminder was not found.")
        mutation = Mutation(connection, actor, "reminder.cancel", data, reminder_id)
        if mutation.replay_id:
            connection.commit()
            return {"cancelled": True, "id": reminder_id}
        if record["version"] != expected:
            raise DomainError(409, "This reminder changed. Refresh and try again.")
        statement(connection, """UPDATE scheduled_reminders SET state='cancelled',version=version+1,
            updated_at=CURRENT_TIMESTAMP WHERE id=:id AND household_id=:household""",
            id=reminder_id, household=actor["household_id"])
        mutation.finish(reminder_id, expected + 1)
        connection.commit()
    return {"cancelled": True, "id": reminder_id}


def process_due(database, *, now=None, limit=100):
    if type(limit) is not int or not 1 <= limit <= MAX_BATCH:
        limit = MAX_BATCH
    now_dt = now.astimezone(timezone.utc) if isinstance(now, datetime) else _parse_time(now) if now else datetime.now(timezone.utc)
    now_text = _iso(now_dt)
    result = {"processed": 0, "notificationsCreated": 0, "failures": 0, "households": []}
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        jobs = statement(connection, """SELECT r.*,h.timezone household_timezone FROM scheduled_reminders r
            JOIN households h ON h.id=r.household_id WHERE r.state='active'
            AND COALESCE(r.retry_at,r.due_at)<=:now ORDER BY COALESCE(r.retry_at,r.due_at),r.id LIMIT :limit""",
            now=now_text, limit=limit).mappings().all()
        for job in jobs:
            occurrence = job["due_at"]
            created_for_job = 0
            try:
                with connection.begin_nested():
                    recipients = json.loads(job["member_ids"])
                    if job["source_key"] and job["source_key"].startswith("calendar.event:") \
                            and _calendar_occurrence_expired(job, now_dt):
                        recipients = []
                    for recipient in recipients:
                        if _source_occurrence_completed(connection, job, recipient, occurrence):
                            continue
                        member = row(connection, """SELECT u.id,h.timezone FROM users u
                            JOIN households h ON h.id=u.household_id
                            WHERE u.id=:user AND u.household_id=:household AND u.disabled_at IS NULL AND u.role!='display'""",
                            user=recipient, household=job["household_id"])
                        if not member:
                            continue
                        pref = row(connection, """SELECT enabled,quiet_start,quiet_end,timezone
                            FROM notification_preferences WHERE household_id=:household AND user_id=:user""",
                            household=job["household_id"], user=recipient)
                        if pref and not pref["enabled"]:
                            continue
                        tz_name = (pref["timezone"] if pref else None) or member["timezone"]
                        available = _quiet_end(now_dt, pref["quiet_start"] if pref else None,
                                               pref["quiet_end"] if pref else None, tz_name)
                        inserted = statement(connection, """INSERT INTO notifications
                            (id,household_id,user_id,reminder_id,occurrence_at,available_at,category,title,body)
                            VALUES(:id,:household,:user,:reminder,:occurrence,:available,:category,:title,:body)
                            ON CONFLICT(reminder_id,user_id,occurrence_at) DO NOTHING""",
                            id=str(uuid.uuid4()), household=job["household_id"], user=recipient,
                            reminder=job["id"], occurrence=occurrence, available=_iso(available),
                            category=_public_category(job),
                            title=job["title"], body=job["body"])
                        created_for_job += max(0, inserted.rowcount)
                    if job["source_key"] and job["source_key"].startswith("calendar.event:"):
                        from app.calendar_service import sync_event_reminder

                        signature = job["source_signature"]
                        if signature.startswith("all-day:"):
                            event_day = datetime.fromisoformat(signature.removeprefix("all-day:")).date()
                            event_start = datetime.combine(event_day, datetime_time.min, _zone(job["household_timezone"]))
                        else:
                            event_start = datetime.fromisoformat(signature)
                            if event_start.tzinfo is None or event_start.utcoffset() is None:
                                raise ValueError("invalid_calendar_occurrence")
                        source_actor = {"id": job["created_by"], "household_id": job["household_id"],
                                        "timezone": job["household_timezone"]}
                        event_id = job["source_key"].removeprefix("calendar.event:")
                        if not event_id:
                            raise ValueError("invalid_calendar_source")
                        sync_event_reminder(connection, source_actor, event_id, now=now_dt, after_start=event_start)
                    else:
                        due_dt = _parse_time(occurrence)
                        next_due = _advance_occurrence(due_dt, now_dt, job["recurrence"],
                                                       job["interval_count"], job["household_timezone"])
                        finished_devotional = (
                            str(job["source_key"] or "").startswith(DEVOTIONAL_PLAN_SOURCE_PREFIX)
                            and _devotional_plan_after(connection, job, next_due)
                        )
                        if next_due is None or finished_devotional:
                            statement(connection, """UPDATE scheduled_reminders SET state='complete',attempts=0,
                                retry_at=NULL,last_error=NULL,version=version+1,updated_at=CURRENT_TIMESTAMP
                                WHERE id=:id AND household_id=:household""",
                                id=job["id"], household=job["household_id"])
                        else:
                            statement(connection, """UPDATE scheduled_reminders SET due_at=:due,attempts=0,
                                retry_at=NULL,last_error=NULL,version=version+1,updated_at=CURRENT_TIMESTAMP
                                WHERE id=:id AND household_id=:household""",
                                due=_iso(next_due), id=job["id"], household=job["household_id"])
                result["processed"] += 1
                result["notificationsCreated"] += created_for_job
                if created_for_job and job["household_id"] not in result["households"]:
                    result["households"].append(job["household_id"])
            except Exception:
                attempts = job["attempts"] + 1
                if attempts >= MAX_ATTEMPTS:
                    statement(connection, """UPDATE scheduled_reminders SET attempts=:attempts,state='dead',
                        last_error='delivery_failed',updated_at=CURRENT_TIMESTAMP
                        WHERE id=:id AND household_id=:household""",
                        attempts=attempts, id=job["id"], household=job["household_id"])
                else:
                    delay = min(300, 2 ** attempts)
                    statement(connection, """UPDATE scheduled_reminders SET attempts=:attempts,
                        retry_at=:due,last_error='delivery_failed',updated_at=CURRENT_TIMESTAMP
                        WHERE id=:id AND household_id=:household""",
                        attempts=attempts, due=_iso(now_dt + timedelta(seconds=delay)),
                        id=job["id"], household=job["household_id"])
                result["failures"] += 1
        connection.commit()
    return result


def _source_occurrence_completed(connection, job, recipient, occurrence):
    source_key = job["source_key"]
    if not source_key:
        return False
    due_date = _parse_time(occurrence).astimezone(_zone(job["household_timezone"])).date().isoformat()
    if source_key.startswith("chore.due:"):
        chore_id = source_key.removeprefix("chore.due:")
        return row(connection, """SELECT 1 FROM chore_completions c
            WHERE c.household_id=:household AND c.chore_id=:chore AND c.due_date=:due_date
              AND c.status IN ('pending','approved')
              AND (c.beneficiary=:recipient OR NOT EXISTS (
                  SELECT 1 FROM chore_assignments a
                  WHERE a.household_id=c.household_id AND a.chore_id=c.chore_id))
            LIMIT 1""", household=job["household_id"], chore=chore_id,
            due_date=due_date, recipient=recipient) is not None
    if source_key.startswith("habit.due:"):
        parts = source_key.split(":")
        if len(parts) != 3:
            return False
        return row(connection, """SELECT 1 FROM habit_checkins c
            JOIN habits a ON a.id=c.habit_id AND a.household_id=c.household_id
            WHERE c.household_id=:household AND c.habit_id=:habit AND c.day=:due_date
              AND a.member_id=:recipient LIMIT 1""", household=job["household_id"],
            habit=parts[1], due_date=due_date, recipient=recipient) is not None
    if source_key.startswith(DEVOTIONAL_PLAN_SOURCE_PREFIX):
        plan_id = source_key.removeprefix(DEVOTIONAL_PLAN_SOURCE_PREFIX)
        day_number = _devotional_day_number(connection, job, occurrence, plan_id)
        if day_number is None:
            return True
        return row(connection, """SELECT 1 FROM reading_progress WHERE household_id=:household
            AND plan_id=:plan AND member_id=:recipient AND day_number=:day AND completed_at IS NOT NULL""",
            household=job["household_id"], plan=plan_id, recipient=recipient, day=day_number) is not None
    return False


def _devotional_plan_record(connection, job, plan_id):
    return row(connection, """SELECT p.start_on,
        (SELECT MAX(day_number) FROM reading_plan_days d
         WHERE d.household_id=p.household_id AND d.plan_id=p.id) last_day
        FROM reading_plans p WHERE p.id=:plan AND p.household_id=:household AND p.archived_at IS NULL""",
        plan=plan_id, household=job["household_id"])


def _devotional_day_number(connection, job, occurrence, plan_id):
    plan = _devotional_plan_record(connection, job, plan_id)
    if not plan or not plan["last_day"]:
        return None
    due_date = _parse_time(occurrence).astimezone(_zone(job["household_timezone"])).date()
    day_number = (due_date - date.fromisoformat(plan["start_on"])).days + 1
    return day_number if 1 <= day_number <= plan["last_day"] else None


def _devotional_plan_after(connection, job, next_due):
    plan_id = str(job["source_key"] or "").removeprefix(DEVOTIONAL_PLAN_SOURCE_PREFIX)
    if not plan_id:
        return False
    plan = _devotional_plan_record(connection, job, plan_id)
    if not plan or not plan["last_day"] or next_due is None:
        return True
    end_date = date.fromisoformat(plan["start_on"]) + timedelta(days=plan["last_day"] - 1)
    return next_due.astimezone(_zone(job["household_timezone"])).date() > end_date


def _calendar_occurrence_expired(job, now):
    signature = job["source_signature"]
    if not isinstance(signature, str):
        raise ValueError("invalid_calendar_occurrence")
    if signature.startswith("all-day:"):
        event_day = date.fromisoformat(signature.removeprefix("all-day:"))
        return now.astimezone(_zone(job["household_timezone"])).date() > event_day
    event_start = datetime.fromisoformat(signature)
    if event_start.tzinfo is None or event_start.utcoffset() is None:
        raise ValueError("invalid_calendar_occurrence")
    return event_start.astimezone(timezone.utc) <= now


def start_worker(database, poll_seconds=None, on_delivery=None):
    stop = threading.Event()
    try:
        delay = float(poll_seconds if poll_seconds is not None else os.environ.get("REMINDER_POLL_SECONDS", "5"))
    except (TypeError, ValueError):
        delay = 5.0
    delay = max(1.0, min(60.0, delay))

    def loop():
        while not stop.is_set():
            try:
                result = process_due(database, limit=MAX_BATCH)
                if on_delivery and result["notificationsCreated"]:
                    for household_id in result["households"]:
                        try:
                            on_delivery(household_id)
                        except Exception:
                            pass
            except Exception:
                pass
            stop.wait(delay)

    threading.Thread(target=loop, name="household-reminders", daemon=True).start()
    return stop
