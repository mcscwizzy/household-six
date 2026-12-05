"""Adult-only, household-local emergency information records."""
from datetime import datetime, timezone
import uuid

from app import permissions
from app.mutations import DomainError, Mutation, clean, expected_version, row, statement

ADULT_ROLES = {"owner", "admin", "adult"}
CONTACTS = {"emergency_contact", "trusted_contact"}
CATEGORIES = CONTACTS | {"utility", "procedure", "medical"}


def _adult(user):
    if user["role"] not in ADULT_ROLES or not permissions.allowed(user["role"], "emergency.read"):
        raise DomainError(403, "This account cannot access emergency information.")


def _category(value):
    if value not in CATEGORIES:
        raise DomainError(422, "Choose an emergency information category.")
    return value


def _fields(data):
    category = _category(data.get("category"))
    fields = {
        "category": category,
        "title": clean(data.get("title"), 120, required=True),
        "details": clean(data.get("details", ""), 8000),
        "contact_name": clean(data.get("contactName", ""), 100),
        "relationship": clean(data.get("relationship", ""), 100),
        "phone": clean(data.get("phone", ""), 80),
        "address": clean(data.get("address", ""), 300),
    }
    if category in CONTACTS and (not fields["contact_name"] or not fields["phone"]):
        raise DomainError(422, "A contact name and phone number are required.")
    if category not in CONTACTS and not fields["details"]:
        raise DomainError(422, "Add the emergency instruction or medical information.")
    return fields


def _json(record):
    return {"id": record["id"], "category": record["category"], "title": record["title"],
            "details": record["details"], "contactName": record["contact_name"],
            "relationship": record["relationship"], "phone": record["phone"],
            "address": record["address"], "version": record["version"],
            "updatedAt": record["updated_at"]}


def load(database, user):
    _adult(user)
    with database.connect() as connection:
        records = statement(connection, """SELECT * FROM emergency_records WHERE household_id=:household
            AND archived_at IS NULL ORDER BY CASE category WHEN 'emergency_contact' THEN 0
            WHEN 'trusted_contact' THEN 1 WHEN 'utility' THEN 2 WHEN 'procedure' THEN 3 ELSE 4 END,
            title,id""", household=user["household_id"]).mappings()
        return {"records": [_json(record) for record in records]}


def _get(connection, user, identifier, *, archived=False):
    query = "SELECT * FROM emergency_records WHERE id=:id AND household_id=:household"
    if not archived:
        query += " AND archived_at IS NULL"
    record = row(connection, query, id=identifier, household=user["household_id"])
    if not record:
        raise DomainError(404, "This emergency record was not found.")
    return record


def write(database, user, operation, target, data):
    _adult(user)
    household, actor = user["household_id"], user["id"]
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        mutation = Mutation(connection, user, operation, data, target)
        entity = mutation.replay_id or target or str(uuid.uuid4())

        if operation == "emergency.create":
            if mutation.replay_id:
                return 201, _json(_get(connection, user, entity, archived=True)), None
            fields = _fields(data)
            statement(connection, """INSERT INTO emergency_records(id,household_id,category,title,details,contact_name,
                relationship,phone,address,created_by) VALUES(:id,:household,:category,:title,:details,:contact_name,
                :relationship,:phone,:address,:actor)""", id=entity, household=household, actor=actor, **fields)
            mutation.finish(entity, 1)
            connection.commit()
            return 201, _json(_get(connection, user, entity)), entity

        previous = _get(connection, user, target, archived=operation == "emergency.archive" or bool(mutation.replay_id))
        if mutation.replay_id:
            return 200, _json(previous), None
        version = expected_version(data)
        if version != previous["version"]:
            raise DomainError(409, "This emergency record changed. Refresh and try again.")
        version += 1
        if operation == "emergency.update":
            fields = _fields(data)
            statement(connection, """UPDATE emergency_records SET category=:category,title=:title,details=:details,
                contact_name=:contact_name,relationship=:relationship,phone=:phone,address=:address,
                updated_at=:updated,version=:version WHERE id=:id AND household_id=:household""",
                **fields, updated=datetime.now(timezone.utc).isoformat(), version=version,
                id=target, household=household)
        elif operation == "emergency.archive":
            statement(connection, """UPDATE emergency_records SET archived_at=:at,updated_at=:at,version=:version
                WHERE id=:id AND household_id=:household""", at=datetime.now(timezone.utc).isoformat(),
                version=version, id=target, household=household)
        else:
            raise DomainError(404, "This emergency operation was not found.")
        mutation.finish(target, version)
        connection.commit()
        if operation == "emergency.archive":
            return 204, None, target
        return 200, _json(_get(connection, user, target)), target
