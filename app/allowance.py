"""Exact-cent allowance ledger with optional recurring credits."""
from calendar import monthrange
from datetime import date, datetime, timedelta, timezone
import os
import re
import threading
import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from decimal import Decimal

from app.ledger import ADULT_ROLES
from app.mutations import DomainError, Mutation, clean, expected_version, row, statement

MAX_SCHEDULE_BATCH = 100
WALLETS = """SELECT u.id,u.display_name,COALESCE(SUM(a.amount_cents),0) AS balance,COUNT(a.id)+1 AS version
    FROM users u LEFT JOIN allowance_entries a ON a.member_id=u.id AND a.household_id=u.household_id
    WHERE u.household_id=:h AND u.disabled_at IS NULL AND u.role<>'display'"""
ENTRIES = """SELECT a.id,a.member_id,a.amount_cents,a.note,a.created_at,u.display_name
    FROM allowance_entries a JOIN users u ON u.id=a.member_id AND u.household_id=a.household_id
    WHERE a.household_id=:h"""


def _local_today(user):
    try:
        return datetime.now(ZoneInfo(user["timezone"] or "UTC")).date()
    except (TypeError, ValueError, ZoneInfoNotFoundError):
        raise DomainError(422, "Choose a supported household timezone.") from None


def _next_monthly_date(current, anchor_day):
    year, month = current.year, current.month + 1
    if month == 13:
        year, month = year + 1, 1
    return date(year, month, min(anchor_day, monthrange(year, month)[1]))


def _month_occurrence(anchor, anchor_day, offset):
    index = (anchor.year * 12 + (anchor.month - 1)) + offset
    year, month_zero = divmod(index, 12)
    month = month_zero + 1
    return date(year, month, min(anchor_day, monthrange(year, month)[1]))


def _first_month_after(anchor, anchor_day, today):
    offset = max(0, (today.year - anchor.year) * 12 + today.month - anchor.month)
    candidate = _month_occurrence(anchor, anchor_day, offset)
    if candidate <= today:
        offset += 1
    return _month_occurrence(anchor, anchor_day, offset)


def amount_in_cents(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,2})?", value):
        raise DomainError(422, "Enter a positive amount with up to two decimal places.")
    cents = int(Decimal(value) * 100)
    if not cents:
        raise DomainError(422, "Enter a positive amount.")
    return cents


def _serialize_schedule(record):
    return {
        "id": record["id"], "memberId": record["member_id"], "displayName": record["display_name"],
        "createdBy": record["created_by"], "amountCents": record["amount_cents"], "note": record["note"],
        "recurrence": record["recurrence"], "anchorDate": record["anchor_date"],
        "nextDue": record["next_due"], "state": record["state"], "version": record["version"],
    }


def _schedule(database_connection, household, schedule_id):
    return row(database_connection, """SELECT s.*,u.display_name FROM allowance_schedules s
        JOIN users u ON u.id=s.member_id AND u.household_id=s.household_id
        WHERE s.id=:id AND s.household_id=:household""", id=schedule_id, household=household)


def load(database, user):
    if user["role"] == "display":
        raise DomainError(403, "This account cannot read allowance balances.")
    household, actor = user["household_id"], user["id"]
    adult = user["role"] in ADULT_ROLES
    with database.connect() as connection:
        wallets = statement(connection, WALLETS + " AND (:adult=1 OR u.id=:actor) "
                            "GROUP BY u.id ORDER BY u.display_name,u.id",
                            h=household, actor=actor, adult=int(adult)).mappings()
        entries = statement(connection, ENTRIES + " AND (:adult=1 OR a.member_id=:actor) "
                            "ORDER BY a.created_at DESC,a.rowid DESC LIMIT 75",
                            h=household, actor=actor, adult=int(adult)).mappings()
        schedules = statement(connection, """SELECT s.*,u.display_name FROM allowance_schedules s
            JOIN users u ON u.id=s.member_id AND u.household_id=s.household_id
            WHERE s.household_id=:household AND s.state='active'
              AND (:adult=1 OR s.member_id=:actor)
            ORDER BY s.next_due,s.id LIMIT 100""",
            household=household, adult=int(adult), actor=actor).mappings()
        return {
            "wallets": [dict(wallet) for wallet in wallets],
            "entries": [dict(entry) for entry in entries],
            "schedules": [_serialize_schedule(schedule) for schedule in schedules],
        }


def _create_schedule(database, user, operation, data):
    if set(data) - {"csrf", "mutationId", "memberId", "amount", "note", "recurrence", "startDate"}:
        raise DomainError(422, "Check the allowance schedule fields and try again.")
    member = clean(data.get("memberId"), 64, required=True)
    note = clean(data.get("note"), 200, required=True)
    amount = amount_in_cents(data.get("amount"))
    recurrence = data.get("recurrence")
    if recurrence not in ("weekly", "monthly"):
        raise DomainError(422, "Choose a weekly or monthly schedule.")
    raw_start = data.get("startDate")
    try:
        start = date.fromisoformat(raw_start)
    except (TypeError, ValueError):
        raise DomainError(422, "Choose a valid allowance start date.") from None
    if start.isoformat() != raw_start:
        raise DomainError(422, "Choose a valid allowance start date.")
    identifier = str(uuid.uuid4())
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        mutation = Mutation(connection, user, operation, data, None)
        if mutation.replay_id:
            record = _schedule(connection, user["household_id"], mutation.replay_id)
            if not record:
                raise DomainError(409, "This allowance schedule request could not be replayed.")
            connection.commit()
            return 201, _serialize_schedule(record), record["id"]
        if start < _local_today(user):
            raise DomainError(422, "Choose today or a future allowance start date.")
        beneficiary = row(connection, """SELECT id FROM users WHERE id=:member AND household_id=:household
            AND disabled_at IS NULL AND role<>'display'""", member=member, household=user["household_id"])
        if not beneficiary:
            raise DomainError(404, "This allowance account was not found.")
        statement(connection, """INSERT INTO allowance_schedules
            (id,household_id,member_id,created_by,amount_cents,note,recurrence,anchor_date,anchor_day,next_due)
            VALUES(:id,:household,:member,:actor,:amount,:note,:recurrence,:anchor,:anchor_day,:due)""",
            id=identifier, household=user["household_id"], member=member, actor=user["id"],
            amount=amount, note=note, recurrence=recurrence, anchor=start.isoformat(),
            anchor_day=start.day, due=start.isoformat())
        record = _schedule(connection, user["household_id"], identifier)
        mutation.finish(identifier, 1)
        connection.commit()
    return 201, _serialize_schedule(record), identifier


def _cancel_schedule(database, user, operation, target, data):
    if set(data) - {"csrf", "mutationId", "expectedVersion"}:
        raise DomainError(422, "Check the allowance schedule cancellation fields and try again.")
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        record = _schedule(connection, user["household_id"], target)
        if not record:
            raise DomainError(404, "This allowance schedule was not found.")
        mutation = Mutation(connection, user, operation, data, target)
        if mutation.replay_id:
            connection.commit()
            return 200, _serialize_schedule(record), target
        version = expected_version(data)
        if record["version"] != version or record["state"] != "active":
            raise DomainError(409, "This allowance schedule changed. Refresh and try again.")
        statement(connection, """UPDATE allowance_schedules SET state='cancelled',version=version+1,
            updated_at=CURRENT_TIMESTAMP WHERE id=:id AND household_id=:household""",
            id=target, household=user["household_id"])
        result = _schedule(connection, user["household_id"], target)
        mutation.finish(target, version + 1)
        connection.commit()
    return 200, _serialize_schedule(result), target


def write(database, user, operation, target, data):
    if user["role"] not in ADULT_ROLES:
        raise DomainError(403, "Only an adult can manage allowance records.")
    if operation == "allowance.schedule.create":
        return _create_schedule(database, user, operation, data)
    if operation == "allowance.schedule.cancel":
        return _cancel_schedule(database, user, operation, target, data)
    if operation != "allowance.record":
        raise DomainError(404, "This allowance operation was not found.")
    member = clean(data.get("memberId"), 64, required=True)
    note = clean(data.get("note"), 200, required=True)
    direction = data.get("direction")
    if direction not in ("credit", "paid"):
        raise DomainError(422, "Choose an allowance credit or payout.")
    amount = amount_in_cents(data.get("amount")) * (1 if direction == "credit" else -1)
    values = {"h": user["household_id"], "member": member, "actor": user["id"]}
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        mutation = Mutation(connection, user, operation, data, member)
        wallet = row(connection, WALLETS + " AND u.id=:member GROUP BY u.id", **values)
        if not wallet:
            raise DomainError(404, "This allowance account was not found.")
        if mutation.replay_id:
            return 201, dict(wallet), None
        version = expected_version(data)
        if wallet["version"] != version:
            raise DomainError(409, "This allowance balance changed. Refresh and try again.")
        if wallet["balance"] + amount < 0:
            raise DomainError(409, "This payout exceeds the current allowance balance.")
        entry = str(uuid.uuid4())
        statement(connection, """INSERT INTO allowance_entries(id,household_id,member_id,actor_id,note,amount_cents)
            VALUES(:id,:h,:member,:actor,:note,:amount)""", **values, id=entry, note=note, amount=amount)
        mutation.finish(entry, version + 1)
        connection.commit()
        return 201, dict(wallet, balance=wallet["balance"] + amount, version=version + 1), entry


def _local_date(timezone_name, override):
    if override is not None:
        if isinstance(override, date) and not isinstance(override, datetime):
            return override
        if isinstance(override, str):
            try:
                parsed = date.fromisoformat(override)
                if parsed.isoformat() == override:
                    return parsed
            except ValueError:
                pass
        raise ValueError("invalid_allowance_worker_date")
    return datetime.now(ZoneInfo(timezone_name)).date()


def process_due(database, *, today=None, limit=MAX_SCHEDULE_BATCH):
    if type(limit) is not int or not 1 <= limit <= MAX_SCHEDULE_BATCH:
        limit = MAX_SCHEDULE_BATCH
    override = today
    if isinstance(today, datetime):
        override = today.date()
    if isinstance(override, str):
        try:
            override = date.fromisoformat(override)
        except ValueError:
            raise ValueError("invalid_allowance_worker_date") from None
    if override is not None and not isinstance(override, date):
        raise ValueError("invalid_allowance_worker_date")
    counts = {"processed": 0, "credited": 0, "skipped": 0, "households": []}
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        maximum_day = override or (datetime.now(timezone.utc).date() + timedelta(days=1))
        due = statement(connection, """SELECT s.*,u.disabled_at,h.timezone FROM allowance_schedules s
            JOIN households h ON h.id=s.household_id
            JOIN users u ON u.id=s.member_id AND u.household_id=s.household_id
            WHERE s.state='active' AND s.next_due<=:max_day
            ORDER BY s.next_due,s.id LIMIT :scan_limit""",
            max_day=maximum_day.isoformat(), scan_limit=MAX_SCHEDULE_BATCH * 10).mappings().all()
        for schedule in due:
            local_today = _local_date(schedule["timezone"], override)
            next_due = date.fromisoformat(schedule["next_due"])
            if next_due > local_today or counts["processed"] >= limit:
                continue
            if schedule["disabled_at"]:
                if schedule["recurrence"] == "weekly":
                    weeks = (local_today - next_due).days // 7 + 1
                    next_due += timedelta(days=weeks * 7)
                else:
                    next_due = _first_month_after(date.fromisoformat(schedule["anchor_date"]),
                                                  schedule["anchor_day"], local_today)
                statement(connection, """UPDATE allowance_schedules SET next_due=:next_due,
                    version=version+1,updated_at=CURRENT_TIMESTAMP
                    WHERE id=:id AND household_id=:household AND state='active'""",
                    next_due=next_due.isoformat(), id=schedule["id"], household=schedule["household_id"])
                counts["processed"] += 1
                counts["skipped"] += 1
                continue
            scheduled_for = next_due.isoformat()
            previous = row(connection, """SELECT ledger_entry_id FROM allowance_schedule_runs
                WHERE household_id=:household AND schedule_id=:schedule AND scheduled_for=:scheduled_for""",
                household=schedule["household_id"], schedule=schedule["id"], scheduled_for=scheduled_for)
            if not previous:
                entry_id = str(uuid.uuid4())
                statement(connection, """INSERT INTO allowance_entries
                    (id,household_id,member_id,actor_id,amount_cents,note)
                    VALUES(:entry,:household,:member,:actor,:amount,:note)""",
                    entry=entry_id, household=schedule["household_id"], member=schedule["member_id"],
                    actor=schedule["created_by"], amount=schedule["amount_cents"], note=schedule["note"])
                statement(connection, """INSERT INTO allowance_schedule_runs
                    (id,household_id,schedule_id,scheduled_for,ledger_entry_id)
                    VALUES(:id,:household,:schedule,:scheduled_for,:entry)""",
                    id=str(uuid.uuid4()), household=schedule["household_id"], schedule=schedule["id"],
                    scheduled_for=scheduled_for, entry=entry_id)
                counts["credited"] += 1
                if schedule["household_id"] not in counts["households"]:
                    counts["households"].append(schedule["household_id"])
            next_due = (next_due + timedelta(days=7) if schedule["recurrence"] == "weekly" else
                        _next_monthly_date(next_due, schedule["anchor_day"]))
            statement(connection, """UPDATE allowance_schedules SET next_due=:next_due,
                version=version+1,updated_at=CURRENT_TIMESTAMP
                WHERE id=:id AND household_id=:household AND state='active'""",
                next_due=next_due.isoformat(), id=schedule["id"], household=schedule["household_id"])
            counts["processed"] += 1
        connection.commit()
    return counts


def start_worker(database, poll_seconds=None, on_credit=None):
    stop = threading.Event()
    try:
        delay = float(poll_seconds if poll_seconds is not None else os.environ.get("ALLOWANCE_POLL_SECONDS", "30"))
    except (TypeError, ValueError):
        delay = 30.0
    delay = max(1.0, min(300.0, delay))

    def loop():
        while not stop.is_set():
            try:
                result = process_due(database, limit=MAX_SCHEDULE_BATCH)
                if on_credit:
                    for household in result["households"]:
                        try:
                            on_credit(household)
                        except Exception:
                            pass
            except Exception:
                pass
            stop.wait(delay)

    threading.Thread(target=loop, name="household-allowance-schedules", daemon=True).start()
    return stop
