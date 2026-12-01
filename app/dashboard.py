"""Build the household's Today view at the server's local date boundary."""
from datetime import datetime, timedelta
import json
from zoneinfo import ZoneInfo

from app import calendar_service, chores as chore_service
from app.dates import local_day
from app.ledger import ADULT_ROLES
from app.mutations import DomainError, Mutation, statement
from app.permissions import allowed

TODAY_SECTION_OPTIONS = (
    ("appointments", "Today's appointments"),
    ("upcoming", "Upcoming events"),
    ("meals", "Planned meals"),
    ("chores", "Today's chores"),
    ("overdue", "Overdue chores"),
    ("unscheduled", "Chores without a due date"),
    ("maintenance", "Home maintenance due"),
    ("vehicles", "Vehicle reminders"),
    ("shopping", "Shopping summary"),
    ("rewards", "Reward balances"),
)
TODAY_SECTIONS = [section for section, _ in TODAY_SECTION_OPTIONS]


def _read_preferences(connection, household, member):
    record = statement(connection, """SELECT visible_sections,version FROM dashboard_preferences
        WHERE household_id=:household AND member_id=:member""",
        household=household, member=member).mappings().first()
    if not record:
        return {"visibleSections": TODAY_SECTIONS.copy(), "version": 0}
    return {"visibleSections": json.loads(record["visible_sections"]), "version": record["version"]}


def get_preferences(database, user):
    if not allowed(user["role"], "dashboard.preferences.read.self"):
        raise DomainError(403, "This account cannot access Today dashboard preferences.")
    with database.connect() as connection:
        return _read_preferences(connection, user["household_id"], user["id"])


def update_preferences(database, user, data):
    if not allowed(user["role"], "dashboard.preferences.update.self"):
        raise DomainError(403, "This account cannot change Today dashboard preferences.")
    if not isinstance(data, dict) or set(data) - {"visibleSections", "expectedVersion", "mutationId"}:
        raise DomainError(422, "Check the Today dashboard preferences and try again.")
    visible = data.get("visibleSections")
    expected = data.get("expectedVersion")
    if (not isinstance(visible, list) or len(visible) > len(TODAY_SECTIONS)
            or any(not isinstance(section, str) or section not in TODAY_SECTIONS for section in visible)
            or len(visible) != len(set(visible))):
        raise DomainError(422, "Choose valid Today dashboard sections.")
    if type(expected) is not int or expected < 0:
        raise DomainError(422, "Refresh the Today dashboard preferences and try again.")
    selected = [section for section in TODAY_SECTIONS if section in set(visible)]
    encoded = json.dumps(selected, separators=(",", ":"))
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        mutation = Mutation(connection, user, "dashboard.preferences.update.self", data, user["id"])
        if mutation.replay_id:
            result = _read_preferences(connection, user["household_id"], user["id"])
            connection.commit()
            return result
        existing = statement(connection, """SELECT version FROM dashboard_preferences
            WHERE household_id=:household AND member_id=:member""",
            household=user["household_id"], member=user["id"]).mappings().first()
        current = existing["version"] if existing else 0
        if current != expected:
            raise DomainError(409, "Today dashboard preferences changed. Refresh and try again.")
        if existing:
            statement(connection, """UPDATE dashboard_preferences SET visible_sections=:visible,
                version=version+1,updated_at=CURRENT_TIMESTAMP
                WHERE household_id=:household AND member_id=:member AND version=:version""",
                visible=encoded, household=user["household_id"], member=user["id"], version=expected)
        else:
            statement(connection, """INSERT INTO dashboard_preferences
                (household_id,member_id,visible_sections,version)
                VALUES(:household,:member,:visible,1)""",
                household=user["household_id"], member=user["id"], visible=encoded)
        result = _read_preferences(connection, user["household_id"], user["id"])
        mutation.finish(user["id"], result["version"])
        connection.commit()
    return result


def load(database, user):
    zone = ZoneInfo(user["timezone"])
    day = datetime.now(zone).date()
    today = day.isoformat()
    end = (day + timedelta(days=8)).isoformat()
    calendar = calendar_service.load(database, user, today, end)
    appointments, upcoming = [], []
    for entry in calendar["events"]:
        start = entry["occurrenceStart"][:10]
        collection = appointments if start <= today else upcoming
        collection.append(entry)

    board = chore_service.load_dates(database, user, [day - timedelta(days=offset) for offset in range(29, -1, -1)])
    scheduled = [entry for entry in board['scheduled'] if entry['date'] == today]
    scheduled_overdue = [entry for entry in board['scheduled'] if entry['date'] < today and entry['status'] in {'open', 'declined'}]
    routine_rank = {routine: position for position, routine in enumerate(board["routineOrder"])}
    scheduled.sort(key=lambda entry: (routine_rank.get(entry["routine"], len(routine_rank)),
                                      entry["title"].casefold(), entry["memberName"] or ""))
    scheduled_overdue.sort(key=lambda entry: (entry["date"], routine_rank.get(entry["routine"], len(routine_rank)),
                                              entry["title"].casefold(), entry["memberName"] or ""))
    chores, overdue, unscheduled, meals = [], [], [], []
    household = user["household_id"]
    with database.connect() as connection:
        records = statement(connection, """SELECT i.id,i.kind,i.title,i.details,i.due_at,i.assigned_to,
             i.completed,i.value,i.version,u.display_name AS assigned_name,ms.slot,ms.servings
             FROM items i LEFT JOIN users u ON u.id=i.assigned_to AND u.household_id=i.household_id
             LEFT JOIN meal_slots ms ON ms.id=i.id AND ms.household_id=i.household_id
             WHERE i.household_id=:h AND i.kind IN ('task','meal') AND i.deleted_at IS NULL
             AND NOT EXISTS (SELECT 1 FROM chore_completions c WHERE c.id=i.id AND c.household_id=i.household_id)
             ORDER BY i.completed,i.due_at,i.created_at,i.id""", h=household).mappings()
        for record in records:
            due = local_day(record["due_at"], zone)
            if record["kind"] == "meal":
                if due == day:
                    meals.append(dict(record))
            elif due == day:
                chores.append(dict(record))
            elif not record["completed"]:
                if due is None:
                    unscheduled.append(dict(record))
                elif due < day:
                    overdue.append(dict(record))
        shopping = statement(connection, """SELECT COALESCE(s.name,'Groceries') AS name,
            COALESCE(s.id,'default') AS id,COUNT(*) AS total,SUM(i.completed=0) AS open
            FROM items i LEFT JOIN shopping_lists s ON s.id=i.shopping_list_id AND s.household_id=i.household_id
            WHERE i.household_id=:h AND i.kind='shopping' AND i.deleted_at IS NULL
            GROUP BY s.id,s.name ORDER BY name,id""", h=household).mappings()
        balances = statement(connection, """SELECT u.id,u.display_name,u.role,u.color,COALESCE(SUM(p.amount),0) AS points
            FROM users u LEFT JOIN points_ledger p ON p.member_id=u.id AND p.household_id=u.household_id
            WHERE u.household_id=:h AND u.disabled_at IS NULL AND u.role<>'display'
            GROUP BY u.id ORDER BY u.created_at,u.id""", h=household).mappings()
        care = {"maintenance": [], "vehicleReminders": []}
        if user["role"] in ADULT_ROLES:
            maintenance = statement(connection, """SELECT s.id,s.title,s.due_on dueOn,s.season,
                a.category,u.display_name assignedName FROM maintenance_schedules s
                JOIN maintenance_assets a ON a.id=s.asset_id AND a.household_id=s.household_id
                LEFT JOIN users u ON u.id=s.assigned_to AND u.household_id=s.household_id
                WHERE s.household_id=:h AND s.active=1 AND a.archived_at IS NULL AND s.due_on<=:end
                ORDER BY s.due_on,s.title LIMIT 30""", h=household, end=end).mappings()
            service_due = statement(connection, """SELECT v.id vehicleId,v.nickname,v.make,v.model,
                s.service_type serviceType,s.due_on dueOn,s.due_odometer dueOdometer,v.odometer
                FROM vehicle_services s JOIN vehicles v ON v.id=s.vehicle_id AND v.household_id=s.household_id
                WHERE s.household_id=:h AND v.archived_at IS NULL AND
                (s.due_on<=:end OR s.due_odometer IS NOT NULL AND s.due_odometer<=v.odometer+1000)
                ORDER BY COALESCE(s.due_on,'9999-12-31'),s.due_odometer LIMIT 30""", h=household, end=end).mappings()
            registrations = statement(connection, """SELECT id vehicleId,nickname,make,model,
                'Registration renewal' serviceType,registration_due dueOn,NULL dueOdometer,odometer
                FROM vehicles WHERE household_id=:h AND archived_at IS NULL AND registration_due<=:end
                ORDER BY registration_due LIMIT 30""", h=household, end=end).mappings()
            care = {"maintenance": [dict(entry) for entry in maintenance],
                    "vehicleReminders": [dict(entry) for entry in list(service_due) + list(registrations)]}
        result = {"date": today, "appointments": appointments, "upcoming": upcoming,
                  "routineOrder": board["routineOrder"],
                  "chores": chores, "overdue": overdue, "scheduledChores": scheduled,
                  "scheduledOverdue": scheduled_overdue, "unscheduled": unscheduled, "meals": meals,
                  "shopping": [dict(entry) for entry in shopping],
                  "balances": [dict(entry) for entry in balances], **care}
        if allowed(user["role"], "dashboard.preferences.read.self"):
            result["preferences"] = _read_preferences(connection, household, user["id"])
        return result
