"""Household-scoped home maintenance and vehicle service records."""
from calendar import monthrange
from datetime import date, datetime, timedelta, timezone
import re
import uuid

from app import notifications
from app.calendar_service import parse_date
from app.ledger import ADULT_ROLES
from app.mutations import DomainError, Mutation, clean, expected_version, row, statement

FREQUENCIES = {"once", "daily", "weekly", "monthly", "quarterly", "yearly"}
SEASONS = {"", "spring", "summer", "fall", "winter"}
FUELS = {"gasoline", "diesel", "hybrid", "electric"}
VIN = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$", re.I)
TEMPLATES = (
    {"title": "HVAC filter", "category": "hvac", "frequency": "quarterly", "season": ""},
    {"title": "Smoke detector", "category": "safety", "frequency": "monthly", "season": ""},
    {"title": "Lawn maintenance", "category": "lawn", "frequency": "weekly", "season": "summer"},
    {"title": "Gutters", "category": "gutters", "frequency": "yearly", "season": "fall"},
    {"title": "Water filter", "category": "water", "frequency": "quarterly", "season": ""},
    {"title": "Generator", "category": "generator", "frequency": "yearly", "season": "fall"},
    {"title": "Septic system", "category": "septic", "frequency": "yearly", "season": "summer"},
)


def maintenance_templates():
    """Return suggestions only; templates never create active database records."""
    return [dict(template) for template in TEMPLATES]


def _money(value):
    if type(value) is not int or value < 0 or value > 1_000_000_000:
        raise DomainError(422, "Enter a nonnegative cost in cents.")
    return value


def _integer(value, name, low=0, high=2_000_000, *, allow_none=False):
    if allow_none and value is None:
        return None
    if type(value) is not int or not low <= value <= high:
        raise DomainError(422, f"Check the {name} value and try again.")
    return value


def _date(value, label):
    if not isinstance(value, str):
        raise DomainError(422, f"Enter a valid {label} date.")
    try:
        return parse_date(value).isoformat()
    except (ValueError, TypeError):
        raise DomainError(422, f"Enter a valid {label} date.") from None


def _next_date(value, frequency, count):
    current = date.fromisoformat(value)
    if frequency == "once":
        return None
    if frequency == "daily":
        next_day = current + timedelta(days=count)
    elif frequency == "weekly":
        next_day = current + timedelta(days=7 * count)
    else:
        months = count * {"monthly": 1, "quarterly": 3, "yearly": 12}[frequency]
        month_index = current.year * 12 + current.month - 1 + months
        year, month = divmod(month_index, 12)
        month += 1
        next_day = current.replace(year=year, month=month, day=min(current.day, monthrange(year, month)[1]))
    return next_day.isoformat()


def _validate_member(connection, household, member_id):
    if member_id in (None, ""):
        return None
    if not isinstance(member_id, str) or not row(connection,
            "SELECT id FROM users WHERE id=:id AND household_id=:h AND disabled_at IS NULL", id=member_id, h=household):
        raise DomainError(422, "Choose an active household member.")
    return member_id


def _maintenance_rows(connection, household):
    return statement(connection, """SELECT s.id,s.asset_id,s.title,s.frequency,s.interval_count,s.due_on,
        s.season,s.assigned_to,u.display_name assigned_name,s.estimated_cost_cents,s.version,
        a.title asset_title,a.category,a.location,a.instructions,a.notes,
        (SELECT COUNT(*) FROM maintenance_history mh WHERE mh.schedule_id=s.id AND mh.household_id=s.household_id) history_count,
        (SELECT COALESCE(SUM(cost_cents),0) FROM maintenance_history mh WHERE mh.schedule_id=s.id AND mh.household_id=s.household_id) total_cost_cents
        FROM maintenance_schedules s JOIN maintenance_assets a ON a.id=s.asset_id AND a.household_id=s.household_id
        LEFT JOIN users u ON u.id=s.assigned_to AND u.household_id=s.household_id
        WHERE s.household_id=:h AND s.active=1 AND a.archived_at IS NULL
        ORDER BY s.due_on,s.title,s.id""", h=household).mappings()


def _maintenance_payload(record):
    value = dict(record)
    for key in ("estimated_cost_cents", "total_cost_cents"):
        value["estimatedCostCents" if key == "estimated_cost_cents" else "totalCostCents"] = value.pop(key)
    for key, target in (("due_on", "dueOn"), ("asset_id", "assetId"), ("asset_title", "assetTitle"),
                        ("interval_count", "intervalCount"), ("assigned_to", "assignedTo"),
                        ("assigned_name", "assignedName"), ("history_count", "historyCount")):
        value[target] = value.pop(key)
    return value


def _vehicle_payload(record):
    value = dict(record)
    for key, target in (("registration_due", "registrationDue"), ("odometer", "odometer")):
        value[target] = value.pop(key)
    return value


def _history_page_inputs(user, date_from, date_to, limit, cursor):
    if user["role"] not in ADULT_ROLES:
        raise DomainError(403, "Only household adults can search maintenance history.")
    lower = _date(date_from, "history start") if date_from else None
    upper = _date(date_to, "history end") if date_to else None
    if lower and upper and lower > upper:
        raise DomainError(422, "Choose a valid history date range.")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise DomainError(422, "Choose a history page size from 1 to 100.")
    before_date = before_id = None
    if cursor is not None:
        if not isinstance(cursor, str) or ":" not in cursor:
            raise DomainError(422, "Choose a valid history page cursor.")
        before_date, before_id = cursor.split(":", 1)
        before_date = _date(before_date, "history cursor")
        try:
            parsed_id = uuid.UUID(before_id)
        except (ValueError, AttributeError, TypeError):
            raise DomainError(422, "Choose a valid history page cursor.") from None
        if str(parsed_id) != before_id.lower():
            raise DomainError(422, "Choose a valid history page cursor.")
        before_id = str(parsed_id)
    return {"h": user["household_id"], "date_from": lower, "date_to": upper,
            "before_date": before_date, "before_id": before_id, "limit": limit + 1}, limit


def _history_page(connection, query, parameters, limit):
    records = statement(connection, query, **parameters).mappings().all()
    has_more = len(records) > limit
    entries = [dict(record) for record in records[:limit]]
    next_cursor = f"{entries[-1]['performedOn']}:{entries[-1]['id']}" if has_more and entries else None
    return {"entries": entries, "nextCursor": next_cursor}


def search_maintenance_history(database, user, *, date_from=None, date_to=None, category="", asset="",
                               limit=50, cursor=None):
    parameters, page_size = _history_page_inputs(user, date_from, date_to, limit, cursor)
    if category:
        category = clean(category, 40).lower()
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", category):
            raise DomainError(422, "Choose a valid maintenance category.")
    if asset:
        if not isinstance(asset, str):
            raise DomainError(422, "Choose a valid maintenance asset.")
        asset = clean(asset, 120)
        if not asset:
            raise DomainError(422, "Choose a valid maintenance asset.")
    clauses = ["h.household_id=:h"]
    if parameters["date_from"]:
        clauses.append("h.performed_on>=:date_from")
    if parameters["date_to"]:
        clauses.append("h.performed_on<=:date_to")
    if category:
        clauses.append("a.category=:category")
        parameters["category"] = category
    if asset:
        clauses.append("instr(lower(a.title),lower(:asset))>0")
        parameters["asset"] = asset
    if parameters["before_date"]:
        clauses.append("(h.performed_on<:before_date OR (h.performed_on=:before_date AND h.id<:before_id))")
    query = """SELECT h.id,h.schedule_id scheduleId,h.asset_id assetId,a.title assetTitle,a.category,
        h.performed_on performedOn,h.cost_cents costCents,h.notes,h.performed_by performedBy,
        u.display_name performedByName
        FROM maintenance_history h
        JOIN maintenance_assets a ON a.id=h.asset_id AND a.household_id=h.household_id
        JOIN users u ON u.id=h.performed_by AND u.household_id=h.household_id
        WHERE """ + " AND ".join(clauses) + " ORDER BY h.performed_on DESC,h.id DESC LIMIT :limit"
    with database.connect() as connection:
        return _history_page(connection, query, parameters, page_size)


def search_vehicle_history(database, user, *, date_from=None, date_to=None, vehicle="", service_type="",
                           limit=50, cursor=None):
    parameters, page_size = _history_page_inputs(user, date_from, date_to, limit, cursor)
    if vehicle:
        if not isinstance(vehicle, str):
            raise DomainError(422, "Choose a household vehicle.")
        parameters["vehicle"] = vehicle
    if service_type:
        service_type = clean(service_type, 120)
        if not service_type:
            raise DomainError(422, "Enter a valid service name.")
        parameters["service_type"] = service_type
    clauses = ["s.household_id=:h"]
    if parameters["date_from"]:
        clauses.append("s.performed_on>=:date_from")
    if parameters["date_to"]:
        clauses.append("s.performed_on<=:date_to")
    if vehicle:
        clauses.append("s.vehicle_id=:vehicle")
    if service_type:
        clauses.append("instr(lower(s.service_type),lower(:service_type))>0")
    if parameters["before_date"]:
        clauses.append("(s.performed_on<:before_date OR (s.performed_on=:before_date AND s.id<:before_id))")
    query = """SELECT s.id,s.vehicle_id vehicleId,s.service_type serviceType,s.performed_on performedOn,
        s.odometer,s.due_on dueOn,s.due_odometer dueOdometer,s.interval_months intervalMonths,
        s.interval_miles intervalMiles,s.cost_cents costCents,s.notes,
        COALESCE(NULLIF(v.nickname,''),v.make || ' ' || v.model) vehicleName
        FROM vehicle_services s JOIN vehicles v ON v.id=s.vehicle_id AND v.household_id=s.household_id
        WHERE """ + " AND ".join(clauses) + " ORDER BY s.performed_on DESC,s.id DESC LIMIT :limit"
    with database.connect() as connection:
        if vehicle and not row(connection, "SELECT id FROM vehicles WHERE id=:id AND household_id=:h",
                               id=vehicle, h=user["household_id"]):
            raise DomainError(422, "Choose a household vehicle.")
        return _history_page(connection, query, parameters, page_size)


def load(database, user):
    household = user["household_id"]
    with database.connect() as connection:
        schedules = [_maintenance_payload(r) for r in _maintenance_rows(connection, household)]
        history = statement(connection, """SELECT h.id,h.schedule_id scheduleId,h.asset_id assetId,a.title assetTitle,
            h.performed_on performedOn,h.cost_cents costCents,h.notes,h.performed_by performedBy,u.display_name performedByName
            FROM maintenance_history h JOIN maintenance_assets a ON a.id=h.asset_id AND a.household_id=h.household_id
            JOIN users u ON u.id=h.performed_by AND u.household_id=h.household_id
            WHERE h.household_id=:h ORDER BY h.performed_on DESC,h.created_at DESC LIMIT 100""", h=household).mappings()
        vehicles = statement(connection, """SELECT id,make,model,year,vin,fuel,nickname,odometer,registration_due,notes,version
            FROM vehicles WHERE household_id=:h AND archived_at IS NULL ORDER BY make,model,year DESC,id""", h=household).mappings()
        service_rows = statement(connection, """SELECT id,vehicle_id vehicleId,service_type serviceType,performed_on performedOn,
            odometer,due_on dueOn,due_odometer dueOdometer,interval_months intervalMonths,interval_miles intervalMiles,
            cost_cents costCents,notes FROM vehicle_services WHERE household_id=:h
            ORDER BY performed_on DESC,created_at DESC LIMIT 250""", h=household).mappings()
        return {"schedules": schedules, "history": [dict(r) for r in history],
                "vehicles": [_vehicle_payload(r) for r in vehicles], "services": [dict(r) for r in service_rows],
                "templates": maintenance_templates()}


def _asset(connection, household, asset_id):
    asset = row(connection, "SELECT * FROM maintenance_assets WHERE id=:id AND household_id=:h AND archived_at IS NULL",
                 id=asset_id, h=household)
    if not asset:
        raise DomainError(404, "This maintenance record was not found.")
    return asset


def _schedule(connection, household, schedule_id):
    record = row(connection, "SELECT * FROM maintenance_schedules WHERE id=:id AND household_id=:h AND active=1",
                  id=schedule_id, h=household)
    if not record:
        raise DomainError(404, "This maintenance record was not found.")
    return record


def _vehicle(connection, household, vehicle_id):
    record = row(connection, "SELECT * FROM vehicles WHERE id=:id AND household_id=:h AND archived_at IS NULL",
                 id=vehicle_id, h=household)
    if not record:
        raise DomainError(404, "This vehicle was not found.")
    return record


def _sync_maintenance_reminder(connection, user, schedule_id):
    record = row(connection, """SELECT s.id,s.title,s.due_on,s.active,a.archived_at
        FROM maintenance_schedules s JOIN maintenance_assets a
          ON a.id=s.asset_id AND a.household_id=s.household_id
        WHERE s.id=:id AND s.household_id=:household""",
        id=schedule_id, household=user["household_id"])
    active = bool(record and record["active"] and record["archived_at"] is None)
    due_on = record["due_on"] if active else None
    title = record["title"] if record else "Home maintenance"
    notifications.sync_date_reminder(
        connection, user, key=f"maintenance:{schedule_id}", category="maintenance",
        title=f"Home maintenance due: {title}", local_date=due_on,
        body=f"Due {due_on}." if due_on else "", recipient_roles=ADULT_ROLES,
    )


def _sync_vehicle_reminders(connection, user, vehicle_id):
    household = user["household_id"]
    vehicle = row(connection, """SELECT id,make,model,nickname,odometer,registration_due,archived_at
        FROM vehicles WHERE id=:id AND household_id=:household""", id=vehicle_id, household=household)
    active = bool(vehicle and vehicle["archived_at"] is None)
    display_name = (vehicle["nickname"] or f"{vehicle['make']} {vehicle['model']}") if vehicle else "Vehicle"
    registration_due = vehicle["registration_due"] if active else None
    notifications.sync_date_reminder(
        connection, user, key=f"vehicle.registration:{vehicle_id}", category="vehicle",
        title=f"Registration renewal: {display_name}", local_date=registration_due,
        body=f"Due {registration_due}." if registration_due else "", recipient_roles=ADULT_ROLES,
    )
    services = statement(connection, """SELECT id,service_type,performed_on,due_on,due_odometer
        FROM vehicle_services WHERE household_id=:household AND vehicle_id=:vehicle
        ORDER BY performed_on DESC,created_at DESC,rowid DESC""",
        household=household, vehicle=vehicle_id).mappings().all()
    latest_by_type = {}
    for service in services:
        normalized_type = service["service_type"].strip().casefold()
        latest_by_type.setdefault(normalized_type, service["id"])
    for service in services:
        service_id = service["id"]
        is_current = active and latest_by_type.get(service["service_type"].strip().casefold()) == service_id
        service_title = f"{display_name}: {service['service_type']}"
        date_key = f"vehicle.service.date:{service_id}"
        date_signature = f"date:{service['due_on']}" if service["due_on"] else None
        date_record = row(connection, """SELECT state,source_signature FROM scheduled_reminders
            WHERE household_id=:household AND source_key=:key""", household=household, key=date_key)
        date_already_delivered = bool(date_signature and date_record and date_record["state"] == "complete"
                                      and date_record["source_signature"] == date_signature)
        due_odometer = service["due_odometer"]
        mileage_reached = bool(is_current and due_odometer is not None
                               and vehicle["odometer"] >= due_odometer)
        date_due = service["due_on"] if is_current and not mileage_reached else None
        notifications.sync_date_reminder(
            connection, user, key=date_key, category="vehicle", title=f"Service due: {service_title}",
            local_date=date_due, body=f"Due {date_due}." if date_due else "", recipient_roles=ADULT_ROLES,
        )
        mileage_signature = (f"mileage:{due_odometer}"
                             if mileage_reached and not date_already_delivered else None)
        mileage_due = (datetime.now(timezone.utc).isoformat(timespec="microseconds")
                       if mileage_signature else None)
        notifications.sync_source_reminder(
            connection, user, key=f"vehicle.service.mileage:{service_id}", category="vehicle",
            signature=mileage_signature, title=f"Mileage service due: {service_title}",
            body=(f"The recorded odometer has reached {due_odometer}." if mileage_signature else ""),
            due_at=mileage_due, recipient_roles=ADULT_ROLES, preserve_due_when_same=True,
        )


def validate_maintenance_proposal(connection, user, data):
    """Validate a proposed maintenance schedule without inserting any records."""
    allowed = {"title", "category", "assetTitle", "location", "instructions", "assetNotes", "notes", "frequency",
               "intervalCount", "dueOn", "season", "assignedTo", "estimatedCostCents", "mutationId", "expectedVersion", "csrf"}
    if not isinstance(data, dict) or set(data) - allowed:
        raise DomainError(422, "Check the maintenance schedule and try again.")
    title = clean(data.get("title"), 120, required=True)
    category = clean(data.get("category"), 40, required=True).lower()
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", category):
        raise DomainError(422, "Choose a valid maintenance category.")
    asset_title = clean(data.get("assetTitle", title), 120, required=True)
    frequency = data.get("frequency", "once")
    if frequency not in FREQUENCIES:
        raise DomainError(422, "Choose a supported maintenance frequency.")
    interval = _integer(data.get("intervalCount", 1), "interval", 1, 120)
    due_on = _date(data.get("dueOn"), "maintenance")
    season = data.get("season", "")
    if season not in SEASONS:
        raise DomainError(422, "Choose a supported season.")
    assigned_to = _validate_member(connection, user["household_id"], data.get("assignedTo"))
    estimated = _money(data.get("estimatedCostCents", 0))
    return {
        "title": title, "category": category, "assetTitle": asset_title,
        "location": clean(data.get("location", ""), 120),
        "instructions": clean(data.get("instructions", ""), 3000),
        # The existing maintenance API calls this field `notes`; Six uses the
        # more explicit `assetNotes` label in its proposal editor.
        "assetNotes": clean(data.get("assetNotes", data.get("notes", "")), 2000),
        "frequency": frequency, "intervalCount": interval, "dueOn": due_on, "season": season,
        "assignedTo": assigned_to, "estimatedCostCents": estimated,
    }


def _maintenance_save(connection, user, operation, target, data):
    household, actor = user["household_id"], user["id"]
    if operation == "maintenance.complete":
        current = _schedule(connection, household, target)
        if current["version"] != expected_version(data):
            raise DomainError(409, "This maintenance schedule changed. Refresh and try again.")
        performed = _date(data.get("performedOn"), "completion")
        cost = _money(data.get("costCents", 0))
        notes = clean(data.get("notes", ""), 2000)
        next_due = _next_date(performed, current["frequency"], current["interval_count"])
        statement(connection, """INSERT INTO maintenance_history(id,mutation_id,household_id,schedule_id,asset_id,performed_by,
            performed_on,cost_cents,notes) VALUES(:id,:mutation,:h,:schedule,:asset,:actor,:day,:cost,:notes)""",
            id=str(uuid.uuid4()), mutation=data["mutationId"], h=household, schedule=target, asset=current["asset_id"], actor=actor,
            day=performed, cost=cost, notes=notes)
        if next_due:
            statement(connection, """UPDATE maintenance_schedules SET due_on=:due,version=version+1
                WHERE id=:id AND household_id=:h AND version=:version""", due=next_due, id=target, h=household,
                version=current["version"])
        else:
            statement(connection, """UPDATE maintenance_schedules SET active=0,version=version+1
                WHERE id=:id AND household_id=:h AND version=:version""", id=target, h=household, version=current["version"])
        return target, current["version"] + 1

    current = _schedule(connection, household, target) if target else None
    if current and current["version"] != expected_version(data):
        raise DomainError(409, "This maintenance schedule changed. Refresh and try again.")
    fields = validate_maintenance_proposal(connection, user, data)
    if current:
        asset_id = current["asset_id"]
        statement(connection, """UPDATE maintenance_assets SET title=:title,category=:category,location=:location,
            instructions=:instructions,notes=:notes WHERE id=:id AND household_id=:h""", title=fields["assetTitle"],
            category=fields["category"], location=fields["location"], instructions=fields["instructions"],
            notes=fields["assetNotes"], id=asset_id, h=household)
        statement(connection, """UPDATE maintenance_schedules SET title=:title,frequency=:frequency,interval_count=:interval,
            due_on=:due,season=:season,assigned_to=:assigned,estimated_cost_cents=:cost,version=version+1
            WHERE id=:id AND household_id=:h AND version=:version""", title=fields["title"], frequency=fields["frequency"],
            interval=fields["intervalCount"], due=fields["dueOn"], season=fields["season"],
            assigned=fields["assignedTo"], cost=fields["estimatedCostCents"], id=target, h=household,
            version=current["version"])
        return target, current["version"] + 1
    asset_id, schedule_id = str(uuid.uuid4()), str(uuid.uuid4())
    statement(connection, """INSERT INTO maintenance_assets(id,household_id,title,category,location,instructions,notes,created_by)
        VALUES(:id,:h,:title,:category,:location,:instructions,:notes,:actor)""", id=asset_id, h=household,
        title=fields["assetTitle"], category=fields["category"], location=fields["location"],
        instructions=fields["instructions"], notes=fields["assetNotes"], actor=actor)
    statement(connection, """INSERT INTO maintenance_schedules(id,household_id,asset_id,title,frequency,interval_count,due_on,
        season,assigned_to,estimated_cost_cents) VALUES(:id,:h,:asset,:title,:frequency,:interval,:due,:season,:assigned,:cost)""",
        id=schedule_id, h=household, asset=asset_id, title=fields["title"], frequency=fields["frequency"],
        interval=fields["intervalCount"], due=fields["dueOn"], season=fields["season"],
        assigned=fields["assignedTo"], cost=fields["estimatedCostCents"])
    return schedule_id, 1


def apply_maintenance_proposal(connection, user, data):
    """Apply a validated Six proposal within its existing mutation transaction."""
    validated = validate_maintenance_proposal(connection, user, data)
    schedule_id, version = _maintenance_save(connection, user, "maintenance.create", None, validated)
    _sync_maintenance_reminder(connection, user, schedule_id)
    return schedule_id, version


def _vehicle_save(connection, user, operation, target, data):
    household = user["household_id"]
    if operation == "vehicle.service.create":
        vehicle_id = data.get("vehicleId")
        current = _vehicle(connection, household, vehicle_id)
        service_type = clean(data.get("serviceType"), 120, required=True)
        performed = _date(data.get("performedOn"), "service")
        odometer = _integer(data.get("odometer"), "odometer")
        if odometer < current["odometer"]:
            raise DomainError(422, "The service odometer cannot be lower than the vehicle history.")
        due_on = _date(data["dueOn"], "next service") if data.get("dueOn") else None
        due_odometer = _integer(data.get("dueOdometer"), "next odometer", allow_none=True)
        interval_months = _integer(data.get("intervalMonths"), "month interval", 1, 120, allow_none=True)
        interval_miles = _integer(data.get("intervalMiles"), "mileage interval", 1, 500000, allow_none=True)
        if due_on is None and due_odometer is None and (interval_months or interval_miles):
            if interval_months:
                due_on = _next_date(performed, "monthly", interval_months)
            if interval_miles:
                due_odometer = odometer + interval_miles
        cost = _money(data.get("costCents", 0))
        notes = clean(data.get("notes", ""), 2000)
        service_id = str(uuid.uuid4())
        statement(connection, """INSERT INTO vehicle_services(id,household_id,vehicle_id,service_type,performed_on,
            odometer,due_on,due_odometer,interval_months,interval_miles,cost_cents,notes)
            VALUES(:id,:h,:vehicle,:type,:performed,:odometer,:due,:due_odometer,:months,:miles,:cost,:notes)""",
            id=service_id, h=household, vehicle=vehicle_id, type=service_type, performed=performed, odometer=odometer,
            due=due_on, due_odometer=due_odometer, months=interval_months, miles=interval_miles, cost=cost, notes=notes)
        statement(connection, """UPDATE vehicles SET odometer=:odometer,version=version+1
            WHERE id=:id AND household_id=:h AND odometer<=:odometer""", odometer=odometer, id=vehicle_id, h=household)
        return service_id, 1
    current = _vehicle(connection, household, target) if target else None
    if current and current["version"] != expected_version(data):
        raise DomainError(409, "This vehicle profile changed. Refresh and try again.")
    make, model = clean(data.get("make"), 80, required=True), clean(data.get("model"), 100, required=True)
    year = _integer(data.get("year"), "model year", 1886, date.today().year + 2)
    fuel = data.get("fuel")
    if fuel not in FUELS:
        raise DomainError(422, "Choose gasoline, diesel, hybrid, or electric.")
    vin = clean(data.get("vin", ""), 17).upper()
    if vin and not VIN.fullmatch(vin):
        raise DomainError(422, "Enter a valid 17-character VIN or leave it blank.")
    nickname = clean(data.get("nickname", ""), 80)
    odometer = _integer(data.get("odometer", current["odometer"] if current else 0), "odometer")
    if current and odometer < current["odometer"]:
        raise DomainError(422, "The odometer cannot go backward.")
    registration = _date(data["registrationDue"], "registration") if data.get("registrationDue") else None
    notes = clean(data.get("notes", ""), 2000)
    if current:
        statement(connection, """UPDATE vehicles SET make=:make,model=:model,year=:year,vin=:vin,fuel=:fuel,nickname=:nickname,
            odometer=:odometer,registration_due=:registration,notes=:notes,version=version+1
            WHERE id=:id AND household_id=:h AND version=:version""", make=make, model=model, year=year, vin=vin,
            fuel=fuel, nickname=nickname, odometer=odometer, registration=registration, notes=notes,
            id=target, h=household, version=current["version"])
        return target, current["version"] + 1
    entity = str(uuid.uuid4())
    statement(connection, """INSERT INTO vehicles(id,household_id,make,model,year,vin,fuel,nickname,odometer,registration_due,notes)
        VALUES(:id,:h,:make,:model,:year,:vin,:fuel,:nickname,:odometer,:registration,:notes)""", id=entity, h=household,
        make=make, model=model, year=year, vin=vin, fuel=fuel, nickname=nickname, odometer=odometer,
        registration=registration, notes=notes)
    return entity, 1


def write(database, user, operation, target, data):
    if user["role"] not in ADULT_ROLES:
        raise DomainError(403, "Only a household adult can change maintenance or vehicle records.")
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        mutation = Mutation(connection, user, operation, data, target)
        entity = mutation.replay_id
        if not entity:
            if operation.startswith("maintenance."):
                if operation == "maintenance.archive":
                    current = _schedule(connection, user["household_id"], target)
                    if current["version"] != expected_version(data):
                        raise DomainError(409, "This maintenance schedule changed. Refresh and try again.")
                    statement(connection, "UPDATE maintenance_schedules SET active=0,version=version+1 WHERE id=:id AND household_id=:h",
                              id=target, h=user["household_id"])
                    entity, version = target, current["version"] + 1
                else:
                    entity, version = _maintenance_save(connection, user, operation, target, data)
                _sync_maintenance_reminder(connection, user, entity)
            else:
                if operation == "vehicle.archive":
                    current = _vehicle(connection, user["household_id"], target)
                    if current["version"] != expected_version(data):
                        raise DomainError(409, "This vehicle profile changed. Refresh and try again.")
                    statement(connection, "UPDATE vehicles SET archived_at=CURRENT_TIMESTAMP,version=version+1 WHERE id=:id AND household_id=:h",
                              id=target, h=user["household_id"])
                    entity, version = target, current["version"] + 1
                else:
                    entity, version = _vehicle_save(connection, user, operation, target, data)
                vehicle_id = data.get("vehicleId") if operation == "vehicle.service.create" else entity
                _sync_vehicle_reminders(connection, user, vehicle_id)
            mutation.finish(entity, version)
            connection.commit()
        if operation == "maintenance.archive" or operation == "vehicle.archive":
            return 204, None, None if mutation.replay_id else entity
        loaded = load(database, user)
        result = next((record for record in loaded["schedules"] if record["id"] == entity), None)
        if operation == "maintenance.complete" and result is None:
            # A one-time schedule is archived at completion; return the persisted completion on retries.
            with database.connect() as connection:
                result = row(connection, """SELECT h.schedule_id id,s.title,h.performed_on performedOn,
                    h.cost_cents costCents,h.notes,h.performed_by performedBy
                    FROM maintenance_history h JOIN maintenance_schedules s ON s.id=h.schedule_id AND s.household_id=h.household_id
                    WHERE h.household_id=:h AND h.mutation_id=:mutation""", h=user["household_id"], mutation=data["mutationId"])
                receipt = row(connection, """SELECT result_version FROM mutation_receipts
                    WHERE household_id=:h AND mutation_id=:mutation""", h=user["household_id"], mutation=data["mutationId"])
            if result:
                result = {**dict(result), "version": receipt["result_version"], "dueOn": None, "active": False}
        if operation.startswith("vehicle.") and operation != "vehicle.service.create":
            result = next((record for record in loaded["vehicles"] if record["id"] == entity), None)
        elif operation == "vehicle.service.create":
            result = next((record for record in loaded["services"] if record["id"] == entity), None)
        if not result:
            raise DomainError(404, "This household record was not found.")
        return (201 if operation.endswith(".create") else 200), result, None if mutation.replay_id else entity
