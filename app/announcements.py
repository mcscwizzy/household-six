"""Household announcements and versioned member acknowledgments."""
from datetime import datetime, timezone
import uuid
from zoneinfo import ZoneInfo

from app import notifications
from app.calendar_service import parse_date
from app.ledger import ADULT_ROLES
from app.mutations import DomainError, Mutation, clean, expected_version, row, statement

NOTES = """SELECT i.id,i.title,i.details,i.version,i.created_at,a.expires_on,
    COALESCE(a.pinned,0) AS pinned,r.read_version=i.version AS acknowledged,
    (SELECT COUNT(*) FROM announcement_reads ar
     WHERE ar.household_id=i.household_id AND ar.announcement_id=i.id AND ar.read_version=i.version
     AND (NOT EXISTS (SELECT 1 FROM announcement_targets any_target
          WHERE any_target.household_id=i.household_id AND any_target.announcement_id=i.id)
       OR EXISTS (SELECT 1 FROM announcement_targets current_target
          WHERE current_target.household_id=i.household_id AND current_target.announcement_id=i.id
          AND current_target.member_id=ar.member_id))) AS ack_count
    FROM items i LEFT JOIN announcement_settings a ON a.id=i.id AND a.household_id=i.household_id
    LEFT JOIN announcement_reads r ON r.announcement_id=i.id AND r.household_id=i.household_id AND r.member_id=:actor
    WHERE i.household_id=:h AND i.kind='announcement' AND i.deleted_at IS NULL"""


def current_day(user):
    return datetime.now(ZoneInfo(user["timezone"])).date().isoformat()


def visible(record, date):
    return not record["expires_on"] or record["expires_on"] >= date


def payload(item, target_ids=()):
    return {**item, "pinned": bool(item["pinned"]), "acknowledged": bool(item["acknowledged"]),
            "ackCount": item["ack_count"], "targetedMemberIds": list(target_ids)}


def targets(connection, household, announcement):
    return [record["member_id"] for record in statement(connection, """SELECT member_id FROM announcement_targets
        WHERE household_id=:h AND announcement_id=:id ORDER BY member_id""", h=household, id=announcement).mappings()]


def validate_targets(connection, household, data, announcement=None):
    member_ids = data.get("memberIds", [])
    if (not isinstance(member_ids, list) or len(member_ids) > 100
            or not all(isinstance(member_id, str) and 1 <= len(member_id) <= 64 for member_id in member_ids)
            or len(set(member_ids)) != len(member_ids)):
        raise DomainError(422, "Choose valid household announcement recipients.")
    clear_inactive = data.get("clearInactiveTargets", False)
    if type(clear_inactive) is not bool:
        raise DomainError(422, "Choose valid household announcement recipients.")
    if announcement and "memberIds" not in data:
        return targets(connection, household, announcement)
    existing_inactive = set()
    if announcement:
        existing_inactive = {record["member_id"] for record in statement(connection, """SELECT t.member_id
            FROM announcement_targets t JOIN users u ON u.id=t.member_id AND u.household_id=t.household_id
            WHERE t.household_id=:h AND t.announcement_id=:id AND u.disabled_at IS NOT NULL AND u.role<>'display'""",
            h=household, id=announcement).mappings()}
    inactive_targets = set() if clear_inactive else existing_inactive
    requested = set(member_ids) - existing_inactive if clear_inactive else set(member_ids)
    if not member_ids:
        return sorted(inactive_targets)
    params = {"h": household}
    placeholders = []
    for index, member_id in enumerate(member_ids):
        key = f"member{index}"
        placeholders.append(f":{key}")
        params[key] = member_id
    matches = {record["id"] for record in statement(connection, """SELECT id FROM users
        WHERE household_id=:h AND disabled_at IS NULL AND role<>'display' AND id IN ("""
        + ",".join(placeholders) + ")", **params).mappings()}
    if requested - (matches | inactive_targets):
        raise DomainError(422, "Choose active recipients from this household.")
    return sorted(requested | inactive_targets)


def can_view(connection, user, announcement):
    if user["role"] in ADULT_ROLES:
        return True
    selected = row(connection, """SELECT 1 FROM announcement_targets WHERE household_id=:h
        AND announcement_id=:id LIMIT 1""", h=user["household_id"], id=announcement)
    if not selected:
        return True
    if user["role"] == "display":
        return False
    return bool(row(connection, """SELECT 1 FROM announcement_targets WHERE household_id=:h
        AND announcement_id=:id AND member_id=:member""", h=user["household_id"], id=announcement,
                 member=user["id"]))


def load(database, user, *, archive=False):
    if archive and user["role"] not in ADULT_ROLES:
        raise DomainError(403, "Only an adult can read expired announcements.")
    day = current_day(user)
    condition = "" if archive else " AND (a.expires_on IS NULL OR a.expires_on>=:day)"
    if user["role"] == "display":
        condition += " AND NOT EXISTS (SELECT 1 FROM announcement_targets t WHERE t.household_id=i.household_id AND t.announcement_id=i.id)"
    elif user["role"] not in ADULT_ROLES:
        condition += " AND (NOT EXISTS (SELECT 1 FROM announcement_targets t WHERE t.household_id=i.household_id AND t.announcement_id=i.id)"
        condition += " OR EXISTS (SELECT 1 FROM announcement_targets t WHERE t.household_id=i.household_id AND t.announcement_id=i.id AND t.member_id=:actor))"
    with database.connect() as connection:
        notes = list(statement(connection, NOTES + condition + " ORDER BY pinned DESC,i.created_at DESC,i.id",
                               actor=user["id"], h=user["household_id"], day=day).mappings())
        audience = {}
        if user["role"] in ADULT_ROLES and notes:
            for record in statement(connection, """SELECT announcement_id,member_id FROM announcement_targets
                WHERE household_id=:h ORDER BY announcement_id,member_id""", h=user["household_id"]).mappings():
                audience.setdefault(record["announcement_id"], []).append(record["member_id"])
        return {"items": [payload(item, audience.get(item["id"], [])) for item in notes], "date": day}


def write(database, user, operation, target, data):
    if operation != "announcement.ack" and user["role"] not in ADULT_ROLES:
        raise DomainError(403, "Only an adult can publish household announcements.")
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        mutation = Mutation(connection, user, operation, data, target)
        entity = mutation.replay_id
        household, actor = user["household_id"], user["id"]
        record = None
        if not entity:
            entity = target or str(uuid.uuid4())
            keys = {"id": entity, "h": household, "actor": actor}
            version = 1
            if target:
                record = row(connection, NOTES + " AND i.id=:id", **keys)
                if (not record or operation == "announcement.ack" and
                        (not visible(record, current_day(user)) or not can_view(connection, user, entity))):
                    raise DomainError(404, "This announcement was not found.")
                if record["version"] != expected_version(data):
                    raise DomainError(409, "This announcement changed. Refresh and try again.")
                version = record["version"] + (operation != "announcement.ack")
            if operation == "announcement.ack":
                statement(connection, """INSERT INTO announcement_reads(announcement_id,member_id,household_id,read_version)
                    VALUES(:id,:actor,:h,:v) ON CONFLICT(announcement_id,member_id) DO UPDATE SET
                    read_version=:v,read_at=CURRENT_TIMESTAMP WHERE household_id=:h""", **keys, v=version)
            elif operation == "announcement.archive":
                statement(connection, "UPDATE items SET deleted_at=CURRENT_TIMESTAMP,version=:v WHERE id=:id AND household_id=:h",
                          **keys, v=version)
                notifications.sync_source_reminder(
                    connection, user, key=f"announcement:{entity}", category="announcement",
                    signature=None, title="New family announcement", body="", due_at=None,
                )
            else:
                pinned = data.get("pinned", False)
                expiry = data.get("expiresOn", "")
                if type(pinned) is not bool or not isinstance(expiry, str):
                    raise DomainError(422, "Check the pinned status and expiration date.")
                member_ids = validate_targets(connection, household, data, entity if target else None)
                fields = {"title": clean(data.get("title"), 120, required=True),
                          "details": clean(data.get("details"), 1000, required=True), "pinned": int(pinned),
                          "expiry": parse_date(expiry).isoformat() if expiry else None, "v": version}
                if target:
                    statement(connection, """UPDATE items SET title=:title,details=:details,version=:v,
                        updated_at=CURRENT_TIMESTAMP WHERE id=:id AND household_id=:h""", **keys, **fields)
                else:
                    statement(connection, """INSERT INTO items(id,household_id,kind,title,details,created_by)
                        VALUES(:id,:h,'announcement',:title,:details,:actor)""", **keys, **fields)
                statement(connection, """INSERT INTO announcement_settings(id,household_id,pinned,expires_on)
                    VALUES(:id,:h,:pinned,:expiry) ON CONFLICT(id) DO UPDATE SET pinned=:pinned,expires_on=:expiry
                    WHERE household_id=:h""", **keys, **fields)
                statement(connection, "DELETE FROM announcement_targets WHERE household_id=:h AND announcement_id=:id",
                          h=household, id=entity)
                for member_id in member_ids:
                    statement(connection, """INSERT INTO announcement_targets(household_id,announcement_id,member_id)
                        VALUES(:h,:id,:member)""", h=household, id=entity, member=member_id)
                notifications.sync_source_reminder(
                    connection, user, key=f"announcement:{entity}", category="announcement",
                    signature="published", title="New family announcement",
                    body="Open Announcements to read a new message.",
                    due_at=datetime.now(timezone.utc).isoformat(timespec="microseconds"),
                    recipient_ids=member_ids if member_ids else None, preserve_due_when_same=True,
                )
            mutation.finish(entity, version)
            connection.commit()
        event = None if mutation.replay_id else entity
        if operation == "announcement.archive":
            return 204, None, event
        record = row(connection, NOTES + " AND i.id=:id", id=entity, h=household, actor=actor)
        if not record:
            raise DomainError(404, "This announcement was not found.")
        audience = targets(connection, household, entity) if user["role"] in ADULT_ROLES else []
        return 201 if operation == "announcement.create" else 200, payload(record, audience), event
