"""Member habit tracking with household-local daily streaks."""
from datetime import date, datetime, time as datetime_time, timedelta
import uuid
from zoneinfo import ZoneInfo

from app import notifications
from app.ledger import ADULT_ROLES
from app.mutations import DomainError, Mutation, clean, expected_version, row, statement

HABITS = """SELECT a.id,a.member_id,a.title,a.details,a.version,u.display_name,a.frequency,a.weekdays
    FROM habits a JOIN users u ON u.id=a.member_id AND u.household_id=a.household_id
    WHERE a.household_id=:h AND a.archived_at IS NULL AND u.disabled_at IS NULL"""
MILESTONES = (7, 30, 100)


def local_today(user):
    return datetime.now(ZoneInfo(user["timezone"])).date()


def _weekdays(value):
    if isinstance(value, str):
        try:
            parsed = [int(day) for day in value.split(",")]
        except ValueError:
            return []
    elif isinstance(value, list) and all(type(day) is int for day in value):
        parsed = value
    else:
        return []
    if not parsed or len(parsed) > 7 or any(day < 0 or day > 6 for day in parsed) or len(set(parsed)) != len(parsed):
        return []
    return sorted(parsed)


def _previous_due(day, weekdays):
    if not weekdays:
        return None
    candidate = day - timedelta(days=1)
    while candidate.weekday() not in weekdays:
        candidate -= timedelta(days=1)
    return candidate


def _next_weekday(day, weekday):
    return day + timedelta(days=(weekday - day.weekday()) % 7)


def sync_reminders(connection, user, habit_id):
    household = user["household_id"]
    habit = row(connection, """SELECT a.id,a.member_id,a.title,a.version,a.frequency,a.weekdays,a.archived_at,u.disabled_at
        FROM habits a JOIN users u ON u.id=a.member_id AND u.household_id=a.household_id
        WHERE a.id=:habit AND a.household_id=:household""", habit=habit_id, household=household)
    prefix = f"habit.due:{habit_id}:"
    existing = [record[0] for record in statement(connection, """SELECT source_key FROM scheduled_reminders
        WHERE household_id=:household AND source_key LIKE :prefix""", household=household,
        prefix=prefix + "%").all()]
    desired = {}
    if habit and not habit["archived_at"] and not habit["disabled_at"]:
        today = local_today(user)
        zone = ZoneInfo(user["timezone"])
        weekdays = _weekdays(habit["weekdays"])
        schedules = [("daily", today, "daily")] if habit["frequency"] == "daily" else [
            (str(weekday), _next_weekday(today, weekday), "weekly") for weekday in weekdays]
        for key_suffix, due_day, recurrence in schedules:
            key = f"{prefix}{key_suffix}"
            signature = f"{habit['version']}:{habit['frequency']}:{','.join(map(str, weekdays))}:{habit['title']}:{habit['member_id']}:{key_suffix}"
            due_at = datetime.combine(due_day, datetime_time(9, 0), tzinfo=zone).isoformat()
            notifications.sync_source_reminder(
                connection, user, key=key, category="habit", signature=signature,
                title=f"Habit check-in: {habit['title']}", body="A scheduled habit is due today.",
                due_at=due_at, recipient_ids=[habit["member_id"]], recurrence=recurrence,
                created_by=habit["member_id"], preserve_due_when_same=True,
            )
            desired[key] = True
    for key in existing:
        if key not in desired:
            notifications.sync_source_reminder(
                connection, user, key=key, category="habit", signature=None,
                title="Habit check-in", body="", due_at=None,
            )


def habits_for(connection, user, entity=None):
    if user["role"] == "display":
        return []
    household, member = user["household_id"], user["id"]
    sql = HABITS
    if user["role"] not in ADULT_ROLES:
        sql += " AND a.member_id=:member"
    if entity:
        sql += " AND a.id=:entity"
    records = statement(connection, sql + " ORDER BY a.title,a.id",
                        h=household, member=member, entity=entity).mappings()
    today = local_today(user)
    result = []
    for habit in records:
        dates = [date.fromisoformat(record["day"]) for record in statement(connection, """SELECT day
             FROM habit_checkins WHERE household_id=:h AND habit_id=:id ORDER BY day DESC""",
             h=household, id=habit["id"]).mappings()]
        weekdays = _weekdays(habit["weekdays"])
        due_today = today.weekday() in weekdays
        checked_days = set(dates)
        expected = today if due_today else _previous_due(today, weekdays)
        if expected == today and expected not in checked_days:
            expected = _previous_due(expected, weekdays)
        streak = 0
        while expected is not None and expected in checked_days:
            streak += 1
            expected = _previous_due(expected, weekdays)
        achievements = [dict(record) for record in statement(connection, """SELECT milestone,unlocked_at AS unlockedAt
            FROM habit_achievements WHERE household_id=:h AND habit_id=:id ORDER BY milestone""",
            h=household, id=habit["id"]).mappings()]
        next_milestone = next((threshold for threshold in MILESTONES if threshold > streak), None)
        result.append({**habit, "weekdays": weekdays, "streak": streak, "checked": today in checked_days,
                       "dueToday": due_today, "achievements": achievements, "nextMilestone": next_milestone,
                       "days": [day.isoformat() for day in dates[:30]]})
    return result


def load(database, user):
    with database.connect() as connection:
        return {"habits": habits_for(connection, user), "date": local_today(user).isoformat()}


def write(database, user, operation, target, data):
    if user["role"] == "display":
        raise DomainError(403, "This account cannot change habits.")
    household, actor = user["household_id"], user["id"]
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        mutation = Mutation(connection, user, operation, data, target)
        entity = mutation.replay_id
        if not entity:
            entity = target or str(uuid.uuid4())
            params = {"h": household, "actor": actor, "id": entity}
            version = 1
            previous = None
            if target:
                matches = habits_for(connection, user, entity)
                if not matches:
                    raise DomainError(404, "This habit was not found.")
                previous = matches[0]
                version = previous["version"]
                if expected_version(data) != version:
                    raise DomainError(409, "This habit changed. Refresh and try again.")
            if operation == "habit.check":
                day = local_today(user).isoformat()
                if data.get("date") != day:
                    raise DomainError(409, "The household date changed. Refresh and check in again.")
                if date.fromisoformat(day).weekday() not in _weekdays(previous["weekdays"]):
                    raise DomainError(409, "This habit is not scheduled for today.")
                statement(connection, """INSERT INTO habit_checkins(habit_id,day,household_id,actor_id)
                    VALUES(:id,:day,:h,:actor) ON CONFLICT(habit_id,day) DO NOTHING""", **params, day=day)
                streak = habits_for(connection, user, entity)[0]["streak"]
                for threshold in MILESTONES:
                    if streak >= threshold:
                        statement(connection, """INSERT INTO habit_achievements(household_id,habit_id,milestone)
                            VALUES(:h,:id,:milestone) ON CONFLICT(household_id,habit_id,milestone) DO NOTHING""",
                                  h=household, id=entity, milestone=threshold)
            elif operation == "habit.archive":
                version += 1
                statement(connection, "UPDATE habits SET archived_at=CURRENT_TIMESTAMP,version=:v WHERE id=:id AND household_id=:h",
                          **params, v=version)
            else:
                member = clean(data.get("memberId", ""), 64) or actor
                if (user["role"] not in ADULT_ROLES and member != actor) or not row(connection,
                    "SELECT 1 FROM users WHERE id=:member AND household_id=:h AND disabled_at IS NULL AND role<>'display'",
                    **params, member=member):
                    raise DomainError(422, "Choose an enabled member in this household.")
                if previous and previous["member_id"] != member:
                    raise DomainError(422, "Keep the original member for this habit.")
                fields = {"member": member, "title": clean(data.get("title"), 120, required=True),
                          "details": clean(data.get("details", ""), 1000)}
                frequency = data.get("frequency", previous["frequency"] if previous else "daily")
                if not isinstance(frequency, str) or frequency not in {"daily", "weekly"}:
                    raise DomainError(422, "Choose a supported habit frequency.")
                raw_weekdays = data.get("weekdays", _weekdays(previous["weekdays"]) if previous else list(range(7)))
                if frequency == "daily":
                    weekdays = list(range(7))
                else:
                    if (not isinstance(raw_weekdays, list) or not raw_weekdays or len(raw_weekdays) > 7
                            or any(type(value) is not int or value < 0 or value > 6 for value in raw_weekdays)
                            or len(set(raw_weekdays)) != len(raw_weekdays)):
                        raise DomainError(422, "Select one or more unique weekdays.")
                    weekdays = sorted(raw_weekdays)
                fields["frequency"], fields["weekdays"] = frequency, ",".join(str(day) for day in weekdays)
                if previous:
                    version += 1
                    statement(connection, """UPDATE habits SET title=:title, details=:details,frequency=:frequency,
                        weekdays=:weekdays,version=:v
                        WHERE household_id=:h AND id=:id""", **params, **fields, v=version)
                else:
                    statement(connection, """INSERT INTO habits(id,household_id,member_id,title,details,frequency,weekdays)
                        VALUES(:id,:h,:member,:title,:details,:frequency,:weekdays)""", **params, **fields)
            if operation in {"habit.create", "habit.update", "habit.archive"}:
                sync_reminders(connection, user, entity)
            mutation.finish(entity, version)
            connection.commit()
        changed = None if mutation.replay_id else entity
        if operation == "habit.archive":
            return 204, None, changed
        result = habits_for(connection, user, entity)
        if not result:
            raise DomainError(404, "This habit was not found.")
        return 201 if operation == "habit.create" else 200, result[0], changed
