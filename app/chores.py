"""Schedule chores and review individual completion occurrences."""
from datetime import date, datetime, time as datetime_time, timedelta, timezone
import uuid
from zoneinfo import ZoneInfo

from app import notifications
from app.calendar_service import attach_zone, parse_date
from app.ledger import ADULT_ROLES, entry, point_value, reviewed_status
from app.mutations import DomainError, Mutation, clean, expected_version, row, statement

HISTORY = """SELECT c.id,c.chore_id,c.due_date,c.beneficiary,c.status,c.version,c.submitted_at,c.reviewed_at,
    i.title,i.details,i.assigned_to,i.value AS points,u.display_name AS member_name
    FROM chore_completions c JOIN items i ON i.id=c.id AND i.household_id=c.household_id
    JOIN users u ON u.id=c.beneficiary AND u.household_id=c.household_id
    WHERE c.household_id=:h"""
ROUTINE_ORDER = ("morning", "anytime", "bedtime")
ROUTINE_DEFAULT_TIMES = {"morning": "08:00", "anytime": "09:00", "bedtime": "19:00"}
ROUTINE_TIME_COLUMNS = {routine: f"{routine}_reminder_time" for routine in ROUTINE_ORDER}


def occurrence_id(chore_id, day, member):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"household-six:chore:{chore_id}:{day}:{member or ''}"))


def scheduled(chore, day):
    elapsed = (day - date.fromisoformat(chore["start_date"])).days
    return elapsed >= 0 and (chore["repeat"] == "daily" or elapsed == 0 or
                             (chore["repeat"] == "weekly" and elapsed % 7 == 0))


def get_assignments(connection, household):
    assignments = {}
    for record in statement(connection, """SELECT a.chore_id,a.member_id,u.display_name
        FROM chore_assignments a JOIN users u ON a.member_id=u.id AND a.household_id=u.household_id
        WHERE a.household_id=:h ORDER BY u.display_name,a.member_id""", h=household).mappings():
        assignments.setdefault(record["chore_id"], []).append(dict(record))
    return assignments


def get_routine_order(connection, household):
    order, _, version = get_routine_settings(connection, household)
    return order, version


def get_routine_settings(connection, household):
    preferences = row(connection, "SELECT * FROM household_chore_preferences WHERE household_id=:h", h=household)
    if not preferences:
        return list(ROUTINE_ORDER), dict(ROUTINE_DEFAULT_TIMES), 1
    order = preferences["routine_order"].split(",")
    # A malformed stored value should never hide chore groups or invent routines.
    if len(order) != len(ROUTINE_ORDER) or set(order) != set(ROUTINE_ORDER):
        order = list(ROUTINE_ORDER)
    times = {routine: preferences[ROUTINE_TIME_COLUMNS[routine]] for routine in ROUTINE_ORDER}
    if any(not isinstance(value, str) or len(value) != 5 or value[2] != ":"
           or not value[:2].isdigit() or not value[3:].isdigit()
           or not 0 <= int(value[:2]) <= 23 or not 0 <= int(value[3:]) <= 59
           for value in times.values()):
        times = dict(ROUTINE_DEFAULT_TIMES)
    return order, times, preferences["version"]


def save_routine_order(connection, user, target, data):
    order = data.get("order")
    if (not isinstance(order, list) or len(order) != len(ROUTINE_ORDER)
            or any(not isinstance(value, str) for value in order) or set(order) != set(ROUTINE_ORDER)):
        raise DomainError(422, "Choose each chore routine once.")
    household = user["household_id"]
    _, current_times, version = get_routine_settings(connection, household)
    if expected_version(data) != version:
        raise DomainError(409, "The chore routine order changed. Refresh and try again.")
    raw_times = data.get("reminderTimes", current_times)
    if (not isinstance(raw_times, dict) or set(raw_times) != set(ROUTINE_ORDER)
            or any(not isinstance(value, str) or len(value) != 5 or value[2] != ":"
                   or not value[:2].isdigit() or not value[3:].isdigit()
                   or not 0 <= int(value[:2]) <= 23 or not 0 <= int(value[3:]) <= 59
                   for value in raw_times.values())):
        raise DomainError(422, "Choose valid household routine reminder times.")
    reminder_times = dict(raw_times)
    times_changed = reminder_times != current_times
    next_version = version + 1
    statement(connection, """INSERT INTO household_chore_preferences
        (household_id,routine_order,morning_reminder_time,anytime_reminder_time,bedtime_reminder_time,version)
        VALUES(:h,:order,:morning,:anytime,:bedtime,:version)
        ON CONFLICT(household_id) DO UPDATE SET routine_order=excluded.routine_order,
        morning_reminder_time=excluded.morning_reminder_time,anytime_reminder_time=excluded.anytime_reminder_time,
        bedtime_reminder_time=excluded.bedtime_reminder_time,version=excluded.version,updated_at=CURRENT_TIMESTAMP""",
        h=household, order=",".join(order), morning=reminder_times["morning"],
        anytime=reminder_times["anytime"], bedtime=reminder_times["bedtime"], version=next_version)
    if times_changed:
        for chore in statement(connection, "SELECT id FROM chores WHERE household_id=:h", h=household).mappings():
            sync_due_reminder(connection, user, chore["id"])
    return household, next_version


def _routine_due_datetime(day, clock, zone):
    hour, minute = (int(value) for value in clock.split(":"))
    local = datetime.combine(day, datetime_time(hour, minute))
    for offset in range(181):
        try:
            return attach_zone(local + timedelta(minutes=offset), zone)
        except DomainError as error:
            if "daylight saving gap" not in str(error):
                raise
    raise DomainError(422, "Choose a routine reminder time outside the daylight saving gap.")


def occurrence_checklist(connection, household, chore_id, schedule_version, occurrence, *, include_template=True):
    progress = list(statement(connection, """SELECT step_id AS id,title,position,checked,version
        FROM chore_checklist_progress WHERE household_id=:h AND occurrence_id=:occurrence
        ORDER BY position,step_id""", h=household, occurrence=occurrence).mappings())
    if progress:
        return [{"id": step["id"], "title": step["title"], "checked": bool(step["checked"]),
                 "version": step["version"]} for step in progress]
    if not include_template:
        return []
    steps = statement(connection, """SELECT id,title,position FROM chore_checklist_steps
        WHERE household_id=:h AND chore_id=:chore AND schedule_version=:version
        ORDER BY position,id""", h=household, chore=chore_id, version=schedule_version).mappings()
    return [{"id": step["id"], "title": step["title"], "checked": False, "version": 1}
            for step in steps]


def _assigned_chore(connection, user, target, data):
    household, actor = user["household_id"], user["id"]
    day = parse_date(data.get("date"))
    if day > datetime.now(ZoneInfo(user["timezone"])).date():
        raise DomainError(422, "This chore is scheduled for a later day.")
    chore = row(connection, "SELECT * FROM chores WHERE household_id=:h AND id=:id AND archived_at IS NULL",
                h=household, id=target)
    if not chore or not scheduled(chore, day):
        raise DomainError(404, "This chore occurrence was not found.")
    selected = clean(data.get("assignedTo") or "", 64) or None
    assigned = [record["member_id"] for record in statement(connection,
        "SELECT member_id FROM chore_assignments WHERE household_id=:h AND chore_id=:target",
        h=household, target=target).mappings()]
    if selected not in (assigned or [None]) or (user["role"] == "child" and selected not in (None, actor)):
        raise DomainError(403, "This chore is assigned to a different member.")
    return chore, selected, day, occurrence_id(target, day.isoformat(), selected)


def load(database, user, day_value=None):
    day = parse_date(day_value) if day_value else datetime.now(ZoneInfo(user["timezone"])).date()
    return load_dates(database, user, [day], include_history=True)


def load_history(database, user, *, date_from=None, date_to=None, status="all", member="", limit=50, cursor=None):
    """Return household-scoped completion history with stable, bounded keyset paging."""
    household, actor = user["household_id"], user["id"]
    lower = parse_date(date_from).isoformat() if date_from else None
    upper = parse_date(date_to).isoformat() if date_to else None
    if lower and upper and lower > upper:
        raise DomainError(422, "Choose a valid completion date range.")
    if status not in {"all", "pending", "approved", "declined"}:
        raise DomainError(422, "Choose a valid completion status.")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise DomainError(422, "Choose a history page size from 1 to 100.")

    before_date = before_id = None
    if cursor is not None:
        if not isinstance(cursor, str) or ":" not in cursor:
            raise DomainError(422, "Choose a valid history page cursor.")
        before_date, before_id = cursor.split(":", 1)
        before_date = parse_date(before_date).isoformat()
        try:
            parsed_id = uuid.UUID(before_id)
        except (ValueError, AttributeError, TypeError):
            raise DomainError(422, "Choose a valid history page cursor.") from None
        if str(parsed_id) != before_id.lower():
            raise DomainError(422, "Choose a valid history page cursor.")
        before_id = str(parsed_id)

    child = user["role"] == "child"
    display = user["role"] == "display"
    if child:
        if member not in ("", actor):
            raise DomainError(403, "Chore history is limited to your own completions.")
        selected_member = actor
    elif member:
        selected_member = member
    else:
        selected_member = None

    if display:
        return {"entries": [], "nextCursor": None}

    clauses = ["c.household_id=:h"]
    parameters = {"h": household, "limit": limit + 1}
    if lower:
        clauses.append("c.due_date>=:date_from")
        parameters["date_from"] = lower
    if upper:
        clauses.append("c.due_date<=:date_to")
        parameters["date_to"] = upper
    if status != "all":
        clauses.append("c.status=:status")
        parameters["status"] = status
    if selected_member:
        clauses.append("c.beneficiary=:member")
        parameters["member"] = selected_member
    if before_date:
        clauses.append("(c.due_date<:before_date OR (c.due_date=:before_date AND c.id<:before_id))")
        parameters.update(before_date=before_date, before_id=before_id)
    where = " AND ".join(clauses)
    with database.connect() as connection:
        if member and not child:
            exists = row(connection, "SELECT id FROM users WHERE id=:member AND household_id=:h",
                         member=member, h=household)
            if not exists:
                raise DomainError(422, "Choose a household member.")
        records = statement(connection, HISTORY + f" AND {where} ORDER BY c.due_date DESC,c.id DESC LIMIT :limit",
                            **parameters).mappings().all()
    has_more = len(records) > limit
    entries = [dict(record) for record in records[:limit]]
    next_cursor = f"{entries[-1]['due_date']}:{entries[-1]['id']}" if has_more and entries else None
    return {"entries": entries, "nextCursor": next_cursor}


def load_dates(database, user, days, *, include_history=False):
    household, actor = user["household_id"], user["id"]
    child = user["role"] == "child"
    with database.connect() as connection:
        assignments = get_assignments(connection, household)
        templates = []
        for record in statement(connection, """SELECT * FROM chores
                WHERE household_id=:h AND archived_at IS NULL ORDER BY routine,title,id""", h=household).mappings():
            template = dict(record, assignees=assignments.get(record["id"], []))
            template["checklist"] = [dict(step) for step in statement(connection, """SELECT id,title,position
                FROM chore_checklist_steps WHERE household_id=:h AND chore_id=:chore AND schedule_version=:version
                ORDER BY position,id""", h=household, chore=record["id"], version=record["version"]).mappings()]
            templates.append(template)
        history_filter = " AND c.beneficiary=:actor" if child else ""
        minimum, maximum = min(days).isoformat(), max(days).isoformat()
        completions = statement(connection, HISTORY + " AND c.due_date BETWEEN :min AND :max",
                                h=household, min=minimum, max=maximum).mappings()
        status = {record["id"]: (record["status"], record["version"]) for record in completions}
        board = []
        for day in days:
            due = day.isoformat()
            for template in templates:
                if not scheduled(template, day):
                    continue
                for assignee in template["assignees"] or [{"member_id": None, "display_name": None}]:
                    member = assignee["member_id"]
                    if child and member and member != actor:
                        continue
                    item_id = occurrence_id(template["id"], due, member)
                    state, version = status.get(item_id, ("open", template["version"]))
                    checklist = occurrence_checklist(connection, household, template["id"], template["version"], item_id,
                                                     include_template=state not in ("pending", "approved"))
                    board.append({
                        "id": item_id, "choreId": template["id"], "title": template["title"],
                        "details": template["details"], "date": due, "routine": template["routine"],
                        "assignedTo": member, "memberName": assignee["display_name"], "points": template["points"],
                        "status": state, "version": version, "scheduleVersion": template["version"],
                        "approvalRequired": bool(template["requires_approval"]), "checklist": checklist,
                    })
        routine_order, routine_times, routine_order_version = get_routine_settings(connection, household)
        result = {"date": maximum, "scheduled": board, "routineOrder": routine_order,
                  "routineOrderVersion": routine_order_version, "routineTimes": routine_times}
        if include_history:
            if user["role"] == "display":
                history = []
            else:
                history = statement(connection, HISTORY + history_filter +
                                    " ORDER BY c.status<>'pending',c.submitted_at DESC,c.id LIMIT 150",
                                    h=household, actor=actor).mappings()
            result["history"] = [dict(record) for record in history]
            if user["role"] in ADULT_ROLES:
                result["templates"] = templates
        return result


def save_template(connection, user, operation, target, data):
    household = user["household_id"]
    version = 1
    entity = target or str(uuid.uuid4())
    if target:
        current = row(connection, "SELECT version FROM chores WHERE id=:id AND household_id=:h AND archived_at IS NULL",
                      id=target, h=household)
        if not current:
            raise DomainError(404, "That chore schedule was not found.")
        if current["version"] != expected_version(data):
            raise DomainError(409, "This chore has changed. Refresh and try again.")
        version = current["version"] + 1
    if operation == "chore.archive":
        statement(connection, "UPDATE chores SET archived_at=CURRENT_TIMESTAMP,version=:v WHERE id=:id AND household_id=:h",
                  v=version, id=entity, h=household)
        return entity, version

    repeat, routine = data.get("repeat", "once"), data.get("routine", "anytime")
    approval = data.get("approvalRequired", False)
    if repeat not in ("once", "daily", "weekly") or routine not in ("anytime", "morning", "bedtime") or type(approval) is not bool:
        raise DomainError(422, "Choose an available routine and repeat schedule.")
    assignees = data.get("assignees", [])
    if not isinstance(assignees, list) or len(assignees) > 30 or not all(isinstance(value, str) for value in assignees):
        raise DomainError(422, "Choose available household members.")
    assignees = list(dict.fromkeys(assignees))
    for member in assignees:
        if not row(connection, """SELECT 1 FROM users WHERE household_id=:h AND id=:member
                       AND disabled_at IS NULL AND role<>'display'""", h=household, member=member):
            raise DomainError(422, "Choose available household members.")
    params = {
        "id": entity, "h": household, "actor": user["id"], "title": clean(data.get("title"), 120, required=True),
        "details": clean(data.get("details", ""), 1000), "start": parse_date(data.get("start")).isoformat(),
        "repeat": repeat, "routine": routine, "points": point_value(data), "approval": int(approval), "v": version,
    }
    if target:
        statement(connection, """UPDATE chores SET title=:title,details=:details,start_date=:start,
            repeat=:repeat,routine=:routine,points=:points,requires_approval=:approval,version=:v
            WHERE id=:id AND household_id=:h""", **params)
        statement(connection, "DELETE FROM chore_assignments WHERE chore_id=:id AND household_id=:h", **params)
    else:
        statement(connection, """INSERT INTO chores
            (id,household_id,title,details,start_date,repeat,routine,points,requires_approval,created_by)
            VALUES(:id,:h,:title,:details,:start,:repeat,:routine,:points,:approval,:actor)""", **params)
    for member in assignees:
        statement(connection, "INSERT INTO chore_assignments(chore_id,member_id,household_id) VALUES(:id,:member,:h)",
                  **params, member=member)
    if "checklist" in data:
        raw_checklist = data["checklist"]
    elif target:
        raw_checklist = [record["title"] for record in statement(connection, """SELECT title
            FROM chore_checklist_steps WHERE household_id=:h AND chore_id=:id AND schedule_version=:version
            ORDER BY position,id""", h=household, id=entity, version=version - 1).mappings()]
    else:
        raw_checklist = []
    if not isinstance(raw_checklist, list) or len(raw_checklist) > 20 or not all(isinstance(value, str) for value in raw_checklist):
        raise DomainError(422, "Add no more than 20 checklist steps.")
    for position, value in enumerate(raw_checklist):
        title = clean(value, 160, required=True)
        statement(connection, """INSERT INTO chore_checklist_steps
            (id,household_id,chore_id,schedule_version,position,title)
            VALUES(:id,:h,:chore,:version,:position,:title)""",
                  id=str(uuid.uuid4()), h=household, chore=entity, version=version, position=position, title=title)
    return entity, version


def complete(connection, user, target, data):
    household, actor = user["household_id"], user["id"]
    chore, selected, day, item_id = _assigned_chore(connection, user, target, data)
    checklist = occurrence_checklist(connection, household, target, chore["version"], item_id)
    if any(not step["checked"] for step in checklist):
        raise DomainError(409, "Complete each chore checklist step first.")
    prior = row(connection, HISTORY + " AND c.id=:id", h=household, id=item_id)
    current_version = prior["version"] if prior else chore["version"]
    if expected_version(data) != current_version or prior and prior["status"] != "declined":
        raise DomainError(409, "This chore changed or has already been checked off.")
    state = "pending" if chore["requires_approval"] else "approved"
    if prior and data.get("expectedScheduleVersion") != chore["version"]:
        raise DomainError(409, "This chore schedule changed. Refresh and try again.")
    version = current_version + 1
    params = {"id": item_id, "h": household, "actor": actor, "beneficiary": selected or actor,
              "target": target, "title": chore["title"], "details": chore["details"], "day": day.isoformat(),
              "assigned": selected, "points": chore["points"], "state": state, "v": version, "done": int(state == "approved")}
    if prior:
        statement(connection, """UPDATE chore_completions SET beneficiary=:beneficiary,checked_by=:actor,
            status=:state,version=:v,submitted_at=CURRENT_TIMESTAMP,reviewed_at=NULL WHERE id=:id AND household_id=:h""",
                  **params)
        statement(connection, """UPDATE items SET title=:title,details=:details,value=:points,completed=:done,
            version=version+1,updated_at=CURRENT_TIMESTAMP WHERE id=:id AND household_id=:h""", **params)
    else:
        statement(connection, """INSERT INTO items
            (id,household_id,kind,title,details,due_at,assigned_to,value,completed,created_by)
            VALUES(:id,:h,'task',:title,:details,:day,:assigned,:points,:done,:actor)""", **params)
        statement(connection, """INSERT INTO chore_completions
            (id,chore_id,household_id,due_date,beneficiary,checked_by,status,version)
            VALUES(:id,:target,:h,:day,:beneficiary,:actor,:state,:v)""", **params)
    if state == "approved":
        entry(connection, household, selected or actor, item_id, chore["points"], "chore.complete")
    return item_id, version


def toggle_step(connection, user, target, data):
    household, actor = user["household_id"], user["id"]
    chore, _, _, occurrence = _assigned_chore(connection, user, target, data)
    step_id = clean(data.get("stepId"), 64, required=True)
    checked = data.get("checked")
    if type(checked) is not bool:
        raise DomainError(422, "Choose whether this checklist step is complete.")
    snapshot = list(statement(connection, """SELECT step_id FROM chore_checklist_progress
        WHERE household_id=:h AND occurrence_id=:occurrence ORDER BY position""",
                              h=household, occurrence=occurrence).mappings())
    if snapshot:
        existing = row(connection, """SELECT * FROM chore_checklist_progress WHERE household_id=:h
            AND occurrence_id=:occurrence AND step_id=:step""", h=household, occurrence=occurrence, step=step_id)
    else:
        schedule_version = data.get("expectedScheduleVersion")
        if type(schedule_version) is not int or schedule_version != chore["version"]:
            raise DomainError(409, "This chore schedule changed. Refresh and try again.")
        definitions = list(statement(connection, """SELECT id,title,position FROM chore_checklist_steps
            WHERE household_id=:h AND chore_id=:chore AND schedule_version=:version ORDER BY position,id""",
                                     h=household, chore=target, version=chore["version"]).mappings())
        if not definitions:
            raise DomainError(404, "This chore checklist step was not found.")
        for definition in definitions:
            statement(connection, """INSERT INTO chore_checklist_progress
                (household_id,occurrence_id,chore_id,step_id,title,position,checked,version)
                VALUES(:h,:occurrence,:chore,:step,:title,:position,0,1)""",
                      h=household, occurrence=occurrence, chore=target, step=definition["id"],
                      title=definition["title"], position=definition["position"])
        existing = row(connection, """SELECT * FROM chore_checklist_progress WHERE household_id=:h
            AND occurrence_id=:occurrence AND step_id=:step""", h=household, occurrence=occurrence, step=step_id)
    if not existing:
        raise DomainError(404, "This chore checklist step was not found.")
    if expected_version(data) != existing["version"]:
        raise DomainError(409, "This chore checklist changed. Refresh and try again.")
    version = existing["version"] + 1
    statement(connection, """UPDATE chore_checklist_progress SET checked=:checked,checked_by=:actor,
        version=:version,updated_at=CURRENT_TIMESTAMP WHERE household_id=:h AND occurrence_id=:occurrence
        AND step_id=:step""", checked=int(checked), actor=actor, version=version, h=household,
              occurrence=occurrence, step=step_id)
    return occurrence, step_id, version, checked


def review(connection, user, target, data):
    household = user["household_id"]
    current = row(connection, HISTORY + " AND c.id=:id", h=household, id=target)
    if not current:
        raise DomainError(404, "This chore completion was not found.")
    if current["status"] != "pending" or expected_version(data) != current["version"]:
        raise DomainError(409, "This chore completion has already changed.")
    status = reviewed_status(data)
    version = current["version"] + 1
    statement(connection, """UPDATE chore_completions SET status=:state,version=:v,reviewed_at=CURRENT_TIMESTAMP
        WHERE id=:id AND household_id=:h""", state=status, v=version, id=target, h=household)
    if status == "approved":
        statement(connection, "UPDATE items SET completed=1,version=version+1 WHERE id=:id AND household_id=:h",
                  id=target, h=household)
        entry(connection, household, current["beneficiary"], target, current["points"], "chore.complete")
    return target, version


def sync_approval_reminder(connection, user, occurrence_id):
    record = row(connection, """SELECT c.status,i.title,ch.created_by FROM chore_completions c
        JOIN items i ON i.id=c.id AND i.household_id=c.household_id
        JOIN chores ch ON ch.id=c.chore_id AND ch.household_id=c.household_id
        WHERE c.id=:occurrence AND c.household_id=:household""",
        occurrence=occurrence_id, household=user["household_id"])
    pending = bool(record and record["status"] == "pending")
    notifications.sync_source_reminder(
        connection, user, key=f"reward.approval:{occurrence_id}", category="reward.approval",
        signature="pending" if pending else None,
        title=f"Chore approval needed: {record['title']}" if record else "Chore approval needed",
        body="An assigned chore is waiting for an adult decision." if pending else "",
        due_at=(datetime.now(timezone.utc).isoformat(timespec="microseconds") if pending else None),
        recipient_roles=ADULT_ROLES, created_by=record["created_by"] if record else user["id"],
        preserve_due_when_same=True,
    )


def sync_due_reminder(connection, user, chore_id):
    household = user["household_id"]
    chore = row(connection, """SELECT * FROM chores
        WHERE id=:chore AND household_id=:household""", chore=chore_id, household=household)
    assignments = []
    if chore and not chore["archived_at"]:
        assignments = [item["member_id"] for item in statement(connection, """SELECT member_id
            FROM chore_assignments WHERE household_id=:household AND chore_id=:chore ORDER BY member_id""",
            household=household, chore=chore_id).mappings()]

    due_day = None
    if chore and not chore["archived_at"]:
        start = date.fromisoformat(chore["start_date"])
        today = datetime.now(ZoneInfo(user["timezone"])).date()
        if chore["repeat"] == "once":
            due_day = start if start >= today else None
        elif chore["repeat"] == "daily":
            due_day = max(start, today)
        elif chore["repeat"] == "weekly":
            elapsed = max(0, (today - start).days)
            due_day = start + timedelta(days=((elapsed + 6) // 7) * 7)

    if due_day and chore["repeat"] == "once":
        completed = row(connection, """SELECT 1 FROM chore_completions
            WHERE household_id=:household AND chore_id=:chore AND due_date=:due_date
              AND status IN ('pending','approved') LIMIT 1""", household=household,
            chore=chore_id, due_date=due_day.isoformat())
        if completed:
            due_day = None

    signature = None
    due_at = None
    recurrence = "once"
    if due_day:
        _, reminder_times, _ = get_routine_settings(connection, household)
        routine_time = reminder_times[chore["routine"]]
        signature = f"{chore['version']}:{chore['start_date']}:{chore['repeat']}:{chore['title']}:{','.join(assignments)}:{routine_time}"
        zone = ZoneInfo(user["timezone"])
        due_at = _routine_due_datetime(due_day, routine_time, zone).astimezone(timezone.utc).isoformat(timespec="seconds")
        recurrence = chore["repeat"] if chore["repeat"] in ("daily", "weekly") else "once"
    routine = chore["routine"] if chore else "anytime"
    category = "routine" if routine in ("morning", "bedtime") else "chore"
    label = f"{routine} routine" if routine in ("morning", "bedtime") else "chore"
    notifications.sync_source_reminder(
        connection, user, key=f"chore.due:{chore_id}", category=category, signature=signature,
        title=f"{label.title()} due: {chore['title']}" if chore else "Chore due",
        body=f"A scheduled household {label} is due today.", due_at=due_at,
        recipient_ids=assignments if assignments else None, recurrence=recurrence,
        created_by=chore["created_by"] if chore else user["id"],
        preserve_due_when_same=True,
    )


def write(database, user, operation, target, data):
    if operation not in {"chore.complete", "chore.step.toggle"} and user["role"] not in ADULT_ROLES:
        raise DomainError(403, "Only an adult can manage and review chores.")
    states = {"chore.complete": complete, "chore.review": review, "chore.step.toggle": toggle_step,
              "chore.routines.order": save_routine_order}
    household = user["household_id"]
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        mutation = Mutation(connection, user, operation, data, target)
        entity = mutation.replay_id
        if not entity:
            result = states[operation](connection, user, target, data) if operation in states else None
            if operation == "chore.step.toggle":
                entity, _, version, _ = result
            elif operation == "chore.routines.order":
                entity, version = result
            elif result:
                entity, version = result
            else:
                entity, version = save_template(connection, user, operation, target, data)
            if operation in {"chore.create", "chore.update", "chore.archive", "chore.complete"}:
                sync_due_reminder(connection, user, target if operation != "chore.create" else entity)
            if operation in {"chore.complete", "chore.review"}:
                sync_approval_reminder(connection, user, entity)
            mutation.finish(entity, version)
            connection.commit()
        if operation == "chore.archive":
            return 204, None, None if mutation.replay_id else entity
        if operation == "chore.step.toggle":
            result = {"id": entity, "stepId": data.get("stepId"), "checked": data.get("checked")}
        elif operation == "chore.routines.order":
            order, times, current_version = get_routine_settings(connection, household)
            result = {"routineOrder": order, "routineOrderVersion": current_version, "routineTimes": times}
        elif operation in states:
            result = row(connection, HISTORY + " AND c.id=:id", h=household, id=entity)
        else:
            result = row(connection, "SELECT * FROM chores WHERE household_id=:h AND id=:id", h=household, id=entity)
        return 201 if operation == "chore.create" else 200, dict(result), None if mutation.replay_id else entity
