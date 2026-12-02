"""Build the household's Today view at the server's local date boundary."""
from datetime import datetime, timedelta
import json
import re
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
WALL_WIDGETS = ["appointments", "chores", "meals", "announcements", "photos"]
_WALL_TIME = re.compile(r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")


def _read_wall_preferences(connection, household):
    record = statement(connection, """SELECT enabled_widgets,show_clock,show_calendar,screensaver_enabled,
        display_start,display_end,quiet_start,quiet_end,version FROM wall_display_preferences
        WHERE household_id=:household""", household=household).mappings().first()
    if not record:
        return {"enabledWidgets": WALL_WIDGETS.copy(), "showClock": True, "showCalendar": True,
                "screensaverEnabled": True, "displayStart": None, "displayEnd": None,
                "quietStart": None, "quietEnd": None, "version": 0}
    return {"enabledWidgets": json.loads(record["enabled_widgets"]),
            "showClock": bool(record["show_clock"]), "showCalendar": bool(record["show_calendar"]),
            "screensaverEnabled": bool(record["screensaver_enabled"]),
            "displayStart": record["display_start"], "displayEnd": record["display_end"],
            "quietStart": record["quiet_start"], "quietEnd": record["quiet_end"],
            "version": record["version"]}


def get_wall_preferences(database, user):
    if not allowed(user["role"], "display.read"):
        raise DomainError(403, "This account cannot access household display preferences.")
    with database.connect() as connection:
        return _read_wall_preferences(connection, user["household_id"])


def _valid_time_window(start, end):
    if (start is None) != (end is None):
        return False
    if start is None:
        return True
    if not isinstance(start, str) or not isinstance(end, str):
        return False
    return bool(_WALL_TIME.fullmatch(start) and _WALL_TIME.fullmatch(end) and start != end)


def update_wall_preferences(database, user, data):
    if not allowed(user["role"], "display.configure"):
        raise DomainError(403, "This account cannot change household display preferences.")
    fields = {"enabledWidgets", "showClock", "showCalendar", "screensaverEnabled", "displayStart",
              "displayEnd", "quietStart", "quietEnd", "expectedVersion", "mutationId"}
    if not isinstance(data, dict) or set(data) - fields:
        raise DomainError(422, "Check the household display settings and try again.")
    widgets = data.get("enabledWidgets")
    expected = data.get("expectedVersion")
    flags = (data.get("showClock"), data.get("showCalendar"), data.get("screensaverEnabled"))
    display_start, display_end = data.get("displayStart"), data.get("displayEnd")
    quiet_start, quiet_end = data.get("quietStart"), data.get("quietEnd")
    if (not isinstance(widgets, list) or len(widgets) > len(WALL_WIDGETS)
            or any(not isinstance(widget, str) or widget not in WALL_WIDGETS for widget in widgets)
            or len(widgets) != len(set(widgets)) or any(type(flag) is not bool for flag in flags)
            or not _valid_time_window(display_start, display_end)
            or not _valid_time_window(quiet_start, quiet_end)):
        raise DomainError(422, "Choose valid household display settings.")
    if type(expected) is not int or expected < 0:
        raise DomainError(422, "Refresh household display settings and try again.")
    selected = [widget for widget in WALL_WIDGETS if widget in set(widgets)]
    encoded = json.dumps(selected, separators=(",", ":"))
    household = user["household_id"]
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        mutation = Mutation(connection, user, "display.preferences.update", data, household)
        if mutation.replay_id:
            result = _read_wall_preferences(connection, household)
            connection.commit()
            return result
        existing = statement(connection, """SELECT version FROM wall_display_preferences
            WHERE household_id=:household""", household=household).mappings().first()
        current = existing["version"] if existing else 0
        if current != expected:
            raise DomainError(409, "Household display settings changed. Refresh and try again.")
        values = {"household": household, "widgets": encoded, "clock": flags[0], "calendar": flags[1],
                  "screensaver": flags[2], "display_start": display_start, "display_end": display_end,
                  "quiet_start": quiet_start, "quiet_end": quiet_end}
        if existing:
            statement(connection, """UPDATE wall_display_preferences SET enabled_widgets=:widgets,
                show_clock=:clock,show_calendar=:calendar,screensaver_enabled=:screensaver,
                display_start=:display_start,display_end=:display_end,quiet_start=:quiet_start,
                quiet_end=:quiet_end,version=version+1,updated_at=CURRENT_TIMESTAMP
                WHERE household_id=:household AND version=:version""", **values, version=expected)
        else:
            statement(connection, """INSERT INTO wall_display_preferences
                (household_id,enabled_widgets,show_clock,show_calendar,screensaver_enabled,
                 display_start,display_end,quiet_start,quiet_end,version)
                VALUES(:household,:widgets,:clock,:calendar,:screensaver,:display_start,:display_end,
                       :quiet_start,:quiet_end,1)""", **values)
        result = _read_wall_preferences(connection, household)
        mutation.finish(household, result["version"])
        connection.commit()
    return result


def _read_preferences(connection, household, member):
    record = statement(connection, """SELECT visible_sections,section_order,version FROM dashboard_preferences
        WHERE household_id=:household AND member_id=:member""",
        household=household, member=member).mappings().first()
    if not record:
        return {"visibleSections": TODAY_SECTIONS.copy(), "sectionOrder": TODAY_SECTIONS.copy(), "version": 0}
    try:
        order = json.loads(record["section_order"])
    except (TypeError, json.JSONDecodeError):
        order = TODAY_SECTIONS.copy()
    if not _valid_section_order(order):
        order = TODAY_SECTIONS.copy()
    return {"visibleSections": json.loads(record["visible_sections"]),
            "sectionOrder": order, "version": record["version"]}


def _valid_section_order(order):
    return (isinstance(order, list) and len(order) == len(TODAY_SECTIONS)
            and all(isinstance(section, str) and section in TODAY_SECTIONS for section in order)
            and len(order) == len(set(order)) and set(order) == set(TODAY_SECTIONS))


def get_preferences(database, user):
    if not allowed(user["role"], "dashboard.preferences.read.self"):
        raise DomainError(403, "This account cannot access Today dashboard preferences.")
    with database.connect() as connection:
        return _read_preferences(connection, user["household_id"], user["id"])


def update_preferences(database, user, data):
    if not allowed(user["role"], "dashboard.preferences.update.self"):
        raise DomainError(403, "This account cannot change Today dashboard preferences.")
    if not isinstance(data, dict) or set(data) - {"visibleSections", "sectionOrder", "expectedVersion", "mutationId"}:
        raise DomainError(422, "Check the Today dashboard preferences and try again.")
    visible = data.get("visibleSections")
    section_order = data.get("sectionOrder")
    expected = data.get("expectedVersion")
    if (not isinstance(visible, list) or len(visible) > len(TODAY_SECTIONS)
            or any(not isinstance(section, str) or section not in TODAY_SECTIONS for section in visible)
            or len(visible) != len(set(visible))):
        raise DomainError(422, "Choose valid Today dashboard sections.")
    if section_order is not None and not _valid_section_order(section_order):
        raise DomainError(422, "Choose a valid Today dashboard section order.")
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
        existing = statement(connection, """SELECT version,section_order FROM dashboard_preferences
            WHERE household_id=:household AND member_id=:member""",
            household=user["household_id"], member=user["id"]).mappings().first()
        current = existing["version"] if existing else 0
        if current != expected:
            raise DomainError(409, "Today dashboard preferences changed. Refresh and try again.")
        if section_order is None:
            section_order = _read_preferences(connection, user["household_id"], user["id"])["sectionOrder"]
        if existing:
            statement(connection, """UPDATE dashboard_preferences SET visible_sections=:visible,
                section_order=:section_order,
                version=version+1,updated_at=CURRENT_TIMESTAMP
                WHERE household_id=:household AND member_id=:member AND version=:version""",
                visible=encoded, section_order=json.dumps(section_order, separators=(",", ":")),
                household=user["household_id"], member=user["id"], version=expected)
        else:
            statement(connection, """INSERT INTO dashboard_preferences
                (household_id,member_id,visible_sections,section_order,version)
                VALUES(:household,:member,:visible,:section_order,1)""",
                household=user["household_id"], member=user["id"], visible=encoded,
                section_order=json.dumps(section_order, separators=(",", ":")))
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
        result["wallPreferences"] = _read_wall_preferences(connection, household)
        if user["role"] == "display":
            result.pop("shopping", None)
            result.pop("balances", None)
        if allowed(user["role"], "dashboard.preferences.read.self"):
            result["preferences"] = _read_preferences(connection, household, user["id"])
        return result
