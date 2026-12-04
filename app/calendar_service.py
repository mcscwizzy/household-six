"""Household-local calendar records, recurrence, and iCalendar exchange."""
from datetime import date, datetime, time, timedelta, timezone
import json
import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dateutil.rrule import rrulestr
from icalendar import Calendar, Event, Timezone

from app import notifications
from app.dates import local_day
from app.mutations import DomainError, Mutation, clean, expected_version, row, statement

ONE_DAY = timedelta(days=1)
MAX_OCCURRENCE_SCAN = 600
MAX_SERIES_SPLIT_SCAN = 10_000
REPEAT = {"daily": "DAILY", "weekly": "WEEKLY", "monthly": "MONTHLY", "yearly": "YEARLY"}
EVENT_CATEGORIES = {"general", "family", "school", "appointment", "birthday", "anniversary", "maintenance", "other"}
CALENDAR_COLORS = {"#233C32", "#78937D", "#C69A5D", "#54768C", "#9B6B72", "#7B6C9B"}
RULE_FIELDS = {"FREQ", "INTERVAL", "UNTIL", "COUNT", "BYDAY", "BYMONTHDAY", "BYMONTH", "BYSETPOS", "WKST"}
EVENTS_SQL = """SELECT i.id,i.title,i.details,i.version,i.assigned_to,i.due_at,i.created_by,u.display_name,u.color,
    c.starts_at,c.ends_at,c.all_day,c.recurrence_rule,c.exceptions,c.ics_uid,c.event_timezone,c.category,
    c.calendar_id,k.name AS calendar_name,k.color AS calendar_color,o.series_item_id,o.occurrence_date,
    se.subscription_id AS source_subscription_id,se.origin AS source_origin,s.sync_mode AS source_sync_mode
    FROM items i LEFT JOIN calendar_events c ON c.item_id=i.id AND c.household_id=i.household_id
    LEFT JOIN calendars k ON k.id=c.calendar_id AND k.household_id=c.household_id
    LEFT JOIN calendar_occurrence_overrides o ON o.override_item_id=i.id AND o.household_id=i.household_id
    LEFT JOIN calendar_subscription_events se ON se.event_id=i.id AND se.household_id=i.household_id
    LEFT JOIN calendar_subscriptions s ON s.id=se.subscription_id AND s.household_id=se.household_id
    LEFT JOIN users u ON u.id=i.assigned_to AND u.household_id=i.household_id AND u.disabled_at IS NULL
    WHERE i.household_id=:h AND i.kind='event' AND i.deleted_at IS NULL"""
CALENDAR_LIST_SQL = EVENTS_SQL + """
    AND (:filter_member=0 OR i.assigned_to=:member)
    AND (:filter_calendar=0 OR c.calendar_id=:calendar_id)"""


def parse_date(value):
    try:
        result = date.fromisoformat(value)
        if result.isoformat() == value and 1900 <= result.year <= 2101:
            return result
    except (ValueError, TypeError):
        pass
    raise DomainError(422, "Choose valid calendar dates.")


def local_datetime(value, zone):
    try:
        local = datetime.fromisoformat(value)
        if local.tzinfo is None and "T" in value and 1900 <= local.year <= 2100:
            return attach_zone(local, zone)
    except (ValueError, TypeError, OverflowError):
        pass
    raise DomainError(422, "Choose a valid time in the household timezone.")


def attach_zone(local, zone):
    aware = local.replace(tzinfo=zone, fold=0)
    if aware.astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None) != local:
        raise DomainError(422, "This local time falls in a daylight saving gap.")
    return aware


def validated_rule(rule, start):
    if not rule:
        return None
    try:
        if not isinstance(rule, str) or len(rule) > 250:
            raise ValueError
        parts = [part.split("=", 1) for part in rule.upper().split(";")]
        fields = dict(parts)
        if len(fields) != len(parts) or not fields.keys() <= RULE_FIELDS or fields.get("FREQ") not in REPEAT.values():
            raise ValueError
        if not 1 <= int(fields.get("INTERVAL", "1")) <= 366:
            raise ValueError
        if not 1 <= int(fields.get("COUNT", "1")) <= 5000 or {"COUNT", "UNTIL"} <= fields.keys():
            raise ValueError
        if "UNTIL" in fields and not 1900 <= int(fields["UNTIL"][:4]) <= 2100:
            raise ValueError
        if not isinstance(start, datetime) and "UNTIL" in fields:
            if len(fields["UNTIL"]) != 8:
                raise ValueError
        begin = start if isinstance(start, datetime) else datetime.combine(start, time.min)
        rrulestr(rule.upper(), dtstart=begin)
        return rule.upper()
    except (ValueError, TypeError, IndexError, OverflowError):
        raise DomainError(422, "This calendar recurrence rule is unsupported.") from None


def validate(connection, household, data, zone, *, existing_category=None, existing_calendar_id=None):
    event_timezone = data.get("timezone") or zone.key
    try:
        event_zone = ZoneInfo(event_timezone)
    except (TypeError, ValueError, ZoneInfoNotFoundError):
        raise DomainError(422, "Choose a supported event timezone.") from None
    title = clean(data.get("title"), 120, required=True)
    details = clean(data.get("details", ""), 1000)
    category = data.get("category", existing_category or "general")
    if not isinstance(category, str) or category not in EVENT_CATEGORIES:
        raise DomainError(422, "Choose an available calendar category.")
    calendar_id = data.get("calendarId", existing_calendar_id)
    if calendar_id is not None:
        if not isinstance(calendar_id, str) or not row(connection, "SELECT 1 FROM calendars WHERE household_id=:h AND id=:id", h=household, id=calendar_id):
            raise DomainError(422, "Choose a calendar in this household.")
    else:
        calendar_name = clean(data.get("calendarName", "Family"), 80, required=True)
        calendar = row(connection, "SELECT id FROM calendars WHERE household_id=:h AND name=:name COLLATE NOCASE", h=household, name=calendar_name)
        calendar = calendar or row(connection, "SELECT id FROM calendars WHERE household_id=:h AND is_default=1", h=household)
        calendar_id = calendar["id"] if calendar else None
    all_day = data.get("allDay", False)
    if type(all_day) is not bool:
        raise DomainError(422, "Choose whether the event lasts all day.")
    if all_day:
        start, end = parse_date(data.get("start")), parse_date(data.get("end"))
    else:
        start, end = (local_datetime(data.get(field), event_zone) for field in ("start", "end"))
    duration = end - start
    if not timedelta(0) < duration <= timedelta(days=366):
        raise DomainError(422, "The event must end after it starts and span at most one year.")
    assigned_to = clean(data.get("assignedTo", ""), 64) or None
    if assigned_to and not row(connection, """SELECT 1 FROM users WHERE household_id=:h
                    AND id=:id AND disabled_at IS NULL AND role<>'display'""", h=household, id=assigned_to):
        raise DomainError(422, "Choose a member in this household.")
    repeat = data.get("repeat", "")
    if not isinstance(repeat, str) or repeat and repeat not in REPEAT:
        raise DomainError(422, "Choose an available repeat interval.")
    rule = validated_rule(data.get("rule") or (f"FREQ={REPEAT[repeat]}" if repeat else None), start)
    exclusions = data.get("exceptions", [])
    if not isinstance(exclusions, list) or len(exclusions) > 200 or exclusions and not rule:
        raise DomainError(422, "Choose up to 200 skipped dates for a recurring event.")
    exceptions = sorted({parse_date(value).isoformat() for value in exclusions})
    if not all_day:
        start, end = (point.replace(tzinfo=None) for point in (start, end))
    return {"title": title, "details": details, "assigned": assigned_to, "starts": start.isoformat(),
            "ends": end.isoformat(), "all_day": int(all_day), "rule": rule, "exceptions": json.dumps(exceptions),
            "event_timezone": event_zone.key, "category": category, "calendar_id": calendar_id}


def event_data(record, zone):
    start, end = record["starts_at"], record["ends_at"]
    all_day = bool(record["all_day"])
    if not start and record["due_at"]:
        # Alpha records can hold dates, local datetimes, or explicit offsets.
        try:
            legacy = record["due_at"]
            if "T" not in legacy and " " not in legacy:
                first = local_day(legacy, zone)
                if first is None:
                    raise ValueError
                last, all_day = first + ONE_DAY, True
            else:
                first = datetime.fromisoformat(legacy)
                if first.tzinfo:
                    first = first.astimezone(zone).replace(tzinfo=None)
                last = first + timedelta(hours=1)
            start, end = first.isoformat(), last.isoformat()
        except (ValueError, OverflowError):
            pass
    return {
        "id": record["id"], "version": record["version"], "title": record["title"], "details": record["details"],
        "assignedTo": record["assigned_to"], "memberName": record["display_name"], "memberColor": record["color"],
        "category": record["category"] or "general",
        "calendarId": record["calendar_id"], "calendarName": record["calendar_name"] or "Family",
        "calendarColor": record["calendar_color"] or "#78937D",
        "start": start, "end": end, "allDay": all_day, "rule": record["recurrence_rule"],
        "exceptions": json.loads(record["exceptions"] or "[]"),
        "timezone": record["event_timezone"] or zone.key,
        "readOnly": bool(record["source_subscription_id"] and record["source_sync_mode"] != "bidirectional"),
        "sourceSeriesId": record["series_item_id"], "sourceOccurrenceDate": record["occurrence_date"],
    }


def occurrence_points(event, zone, start_window, end_window):
    all_day = event["allDay"]
    if all_day:
        starts = datetime.combine(date.fromisoformat(event["start"]), time.min)
        ends = datetime.combine(date.fromisoformat(event["end"]), time.min)
        low, high = (datetime.combine(d, time.min) for d in (start_window, end_window))
    else:
        event_zone = ZoneInfo(event["timezone"])
        starts = attach_zone(datetime.fromisoformat(event["start"]), event_zone)
        ends = attach_zone(datetime.fromisoformat(event["end"]), event_zone)
        low, high = (datetime.combine(d, time.min, zone).astimezone(event_zone) for d in (start_window, end_window))
    duration = ends - starts
    if event["rule"]:
        # A 366-day event plus 200 allowed exception dates needs at most 567
        # daily candidates before the next non-excluded occurrence.
        occurrences = rrulestr(event["rule"], dtstart=starts).xafter(
            low - duration, count=MAX_OCCURRENCE_SCAN, inc=True,
        )
    else:
        occurrences = (starts,)
    excluded = set(event["exceptions"])
    for start in occurrences:
        if start >= high:
            break
        end = start + duration
        if end <= low or start.date().isoformat() in excluded:
            continue
        if all_day:
            yield (start.date().isoformat(), end.date().isoformat(), None, start.date().isoformat(),
                   start.date().isoformat(), end.date().isoformat())
        else:
            local_start, local_end = (point.replace(tzinfo=None) for point in (start, end))
            try:
                attach_zone(local_start, event_zone)
                attach_zone(local_end, event_zone)
            except DomainError:
                continue
            actual_start, actual_end = start.astimezone(zone), end.astimezone(zone)
            yield (actual_start.replace(tzinfo=None).isoformat(), actual_end.replace(tzinfo=None).isoformat(),
                   actual_start.isoformat()[-6:], start.date().isoformat(),
                   local_start.isoformat(), local_end.isoformat())


def sync_event_reminder(connection, actor, event_id, *, now=None, after_start=None):
    """Keep one durable reminder for an event's next valid occurrence."""
    household = actor["household_id"]
    household_zone = ZoneInfo(actor["timezone"])
    key = f"calendar.event:{event_id}"
    record = row(connection, EVENTS_SQL + " AND i.id=:id", h=household, id=event_id)
    event = event_data(record, household_zone) if record else None
    now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    threshold = max(now_utc, after_start.astimezone(timezone.utc)) if after_start else now_utc
    selected = None
    if event and event["start"]:
        start_window = now_utc.astimezone(household_zone).date() - timedelta(days=2)
        for starts, ends, offset, _, _, _ in occurrence_points(
                event, household_zone, start_window, date(2101, 1, 1)):
            if event["allDay"]:
                occurrence_start = date.fromisoformat(starts)
                if occurrence_start < now_utc.astimezone(household_zone).date():
                    continue
                day_start = datetime.combine(occurrence_start, time.min, household_zone)
                day_end = datetime.combine(date.fromisoformat(ends), time.min, household_zone)
                if day_end.astimezone(timezone.utc) <= now_utc:
                    continue
                if after_start and day_start.astimezone(timezone.utc) <= after_start.astimezone(timezone.utc):
                    continue
                due = datetime.combine(occurrence_start, time(9), household_zone)
                signature = f"all-day:{occurrence_start.isoformat()}"
                if due.astimezone(timezone.utc) < now_utc:
                    due = now_utc
            else:
                local_start = datetime.fromisoformat(f"{starts}{offset}")
                if local_start.astimezone(timezone.utc) <= threshold:
                    continue
                due = local_start - timedelta(minutes=15)
                signature = local_start.isoformat()
            if due.astimezone(timezone.utc) < now_utc:
                due = now_utc
            selected = (signature, due)
            break
    if selected:
        signature, due = selected
        all_day = bool(event["allDay"])
        title = f"Today's event: {event['title']}" if all_day else f"Upcoming event: {event['title']}"
        body = "All-day calendar reminder." if all_day else "Household calendar reminder."
        notifications.sync_source_reminder(
            connection, actor, key=key, category="calendar", signature=signature,
            title=title, body=body, due_at=notifications._iso(due),
            recipient_ids=[event["assignedTo"]] if event["assignedTo"] else None,
            created_by=record["created_by"],
        )
        return
    notifications.sync_source_reminder(
        connection, actor, key=key, category="calendar", signature=None,
        title="", body="", due_at=None,
    )


def list_calendars(database, user):
    with database.connect() as connection:
        records = statement(connection, """SELECT id,name,color,is_default FROM calendars
            WHERE household_id=:h ORDER BY is_default DESC,name COLLATE NOCASE,id""",
            h=user["household_id"]).mappings().all()
    return [{"id": item["id"], "name": item["name"], "color": item["color"],
             "isDefault": bool(item["is_default"])} for item in records]


def _maintenance_calendar_events(connection, household, zone, start, end, member, calendar_id):
    """Build read-only calendar entries from the current maintenance schedules."""
    default_calendar = row(connection, """SELECT id,name,color FROM calendars
        WHERE household_id=:h AND is_default=1""", h=household)
    if not default_calendar or calendar_id and calendar_id != default_calendar["id"]:
        return []
    records = statement(connection, """SELECT s.id,s.title,s.version,s.due_on,s.assigned_to,
        u.display_name AS member_name,u.color AS member_color
        FROM maintenance_schedules s
        JOIN maintenance_assets a ON a.id=s.asset_id AND a.household_id=s.household_id
        LEFT JOIN users u ON u.id=s.assigned_to AND u.household_id=s.household_id AND u.disabled_at IS NULL
        WHERE s.household_id=:h AND s.active=1 AND a.archived_at IS NULL
          AND s.due_on>=:start AND s.due_on<:end
          AND (:filter_member=0 OR s.assigned_to=:member)
        ORDER BY s.due_on,s.title,s.id LIMIT 5001""",
        h=household, start=start.isoformat(), end=end.isoformat(), filter_member=int(bool(member)), member=member,
    ).mappings().all()
    if len(records) > 5000:
        raise DomainError(422, "Select fewer calendar days to view these events.")
    events = []
    for record in records:
        due = date.fromisoformat(record["due_on"])
        next_day = due + ONE_DAY
        events.append({
            "id": f"maintenance:{record['id']}", "sourceType": "maintenance", "sourceId": record["id"],
            "version": record["version"], "title": record["title"], "details": "",
            "assignedTo": record["assigned_to"], "memberName": record["member_name"],
            "memberColor": record["member_color"], "category": "maintenance",
            "calendarId": default_calendar["id"], "calendarName": default_calendar["name"],
            "calendarColor": default_calendar["color"], "start": due.isoformat(), "end": next_day.isoformat(),
            "allDay": True, "rule": None, "exceptions": [], "timezone": zone.key, "readOnly": True,
            "sourceSeriesId": None, "sourceOccurrenceDate": None,
            "occurrenceStart": due.isoformat(), "occurrenceEnd": next_day.isoformat(), "utcOffset": None,
            "occurrenceDate": due.isoformat(), "occurrenceLocalStart": due.isoformat(),
            "occurrenceLocalEnd": next_day.isoformat(),
        })
    return events


def load(database, user, start_value, end_value, member=None, calendar_id=None, *, include_maintenance=False):
    zone = ZoneInfo(user["timezone"])
    today = datetime.now(zone).date()
    start = parse_date(start_value) if start_value is not None else today
    end = parse_date(end_value) if end_value is not None else start + timedelta(days=31)
    if not 1 <= (end - start).days <= 62:
        raise DomainError(422, "Choose a date range of up to 62 days.")
    if calendar_id:
        with database.connect() as connection:
            selected = row(connection, "SELECT 1 FROM calendars WHERE household_id=:h AND id=:id",
                           h=user["household_id"], id=calendar_id)
        if not selected:
            raise DomainError(404, "That calendar was not found.")
    result, unscheduled = [], []
    with database.connect() as connection:
        records = statement(connection, CALENDAR_LIST_SQL, h=user["household_id"],
                            filter_member=int(bool(member)), member=member,
                            filter_calendar=int(bool(calendar_id)), calendar_id=calendar_id).mappings()
        for record in records:
            event = event_data(record, zone)
            if not event["start"]:
                unscheduled.append(event)
                continue
            try:
                for begins, ends, offset, source_day, local_start, local_end in occurrence_points(event, zone, start, end):
                    result.append({**event, "occurrenceStart": begins, "occurrenceEnd": ends, "utcOffset": offset,
                                   "occurrenceDate": source_day, "occurrenceLocalStart": local_start,
                                   "occurrenceLocalEnd": local_end})
                    if len(result) > 5000:
                        raise DomainError(422, "Select fewer calendar days to view these events.")
            except DomainError:
                if record["starts_at"]:
                    raise
                unscheduled.append(event)
        if include_maintenance:
            result.extend(_maintenance_calendar_events(connection, user["household_id"], zone, start, end,
                                                       member, calendar_id))
            if len(result) > 5000:
                raise DomainError(422, "Select fewer calendar days to view these events.")
    result.sort(key=lambda entry: (entry["occurrenceStart"], entry["id"]))
    return {"events": result, "unscheduled": unscheduled, "today": today.isoformat(), "timezone": zone.key,
            "calendars": list_calendars(database, user)}


def save_event(connection, user, entity, fields, version, uid=None):
    params = {**fields, "h": user["household_id"], "id": entity, "actor": user["id"], "v": version, "uid": uid}
    if version == 1:
        statement(connection, """INSERT INTO items(id,household_id,kind,title,details,due_at,assigned_to,created_by)
            VALUES(:id,:h,'event',:title,:details,:starts,:assigned,:actor)""", **params)
    else:
        statement(connection, """UPDATE items SET title=:title,details=:details,due_at=:starts,assigned_to=:assigned,
            version=:v,updated_at=CURRENT_TIMESTAMP WHERE household_id=:h AND id=:id AND kind='event'""", **params)
    statement(connection, """INSERT INTO calendar_events
        (item_id,household_id,starts_at,ends_at,all_day,recurrence_rule,exceptions,ics_uid,event_timezone,category,calendar_id)
        VALUES(:id,:h,:starts,:ends,:all_day,:rule,:exceptions,:uid,:event_timezone,:category,:calendar_id)
        ON CONFLICT(item_id) DO UPDATE SET starts_at=:starts,ends_at=:ends,all_day=:all_day,
        recurrence_rule=:rule,exceptions=:exceptions,event_timezone=:event_timezone,category=:category,calendar_id=:calendar_id
        WHERE household_id=:h""", **params)
    sync_event_reminder(connection, user, entity)


def _queue_caldav_resource(connection, user, event_id, subscription_id, operation):
    """Store one latest local snapshot for the linked CalDAV resource."""
    from app import calendar_subscriptions

    household = user["household_id"]
    selected = row(connection, EVENTS_SQL + " AND i.id=:id", h=household, id=event_id)
    if not selected:
        return
    master_id = selected["series_item_id"] or selected["id"]
    master = row(connection, EVENTS_SQL + " AND i.id=:id", h=household, id=master_id)
    if not master:
        return
    uid = master["ics_uid"] or f"{master_id}@household-six.local"
    statement(connection, """UPDATE calendar_events SET ics_uid=:uid
        WHERE item_id=:event AND household_id=:household AND (ics_uid IS NULL OR ics_uid='')""",
        uid=uid, event=master_id, household=household)
    subscription = row(connection, """SELECT id,household_id,calendar_id,source_url,source_type,sync_mode
        FROM calendar_subscriptions WHERE id=:id AND household_id=:household AND archived_at IS NULL
          AND source_type='caldav' AND sync_mode='bidirectional'""",
        id=subscription_id, household=household)
    if not subscription:
        return
    mapping = row(connection, """SELECT remote_href,remote_etag FROM calendar_subscription_events
        WHERE household_id=:household AND subscription_id=:subscription AND external_uid=:uid
          AND recurrence_id='' AND event_id=:event""",
        household=household, subscription=subscription_id, uid=uid, event=master_id)
    href = (mapping["remote_href"] if mapping else None) or f"household-six-{master_id}.ics"
    if operation == "put":
        existing_job = row(connection, """SELECT status FROM calendar_outbound_jobs
            WHERE household_id=:household AND subscription_id=:subscription AND external_uid=:uid""",
            household=household, subscription=subscription_id, uid=uid)
        if existing_job and existing_job["status"] == "conflict":
            raise DomainError(409, "Resolve the CalDAV conflict before editing this event again.")
        payload = export_event_ics(connection, user, master_id)
        if not isinstance(payload, bytes) or not 1 <= len(payload) <= calendar_subscriptions.MAX_FEED_BYTES:
            raise DomainError(422, "This calendar event cannot be synchronized safely.")
        statement(connection, """INSERT INTO calendar_subscription_events
            (subscription_id,household_id,external_uid,recurrence_id,event_id,last_seen_at,
             remote_href,remote_etag,origin)
            VALUES(:subscription,:household,:uid,'',:event,:seen,:href,:etag,'local')
            ON CONFLICT(subscription_id,external_uid,recurrence_id) DO UPDATE SET
                event_id=:event,last_seen_at=:seen,remote_href=COALESCE(calendar_subscription_events.remote_href,:href),
                origin='local'
            WHERE calendar_subscription_events.household_id=:household""",
            subscription=subscription_id, household=household, uid=uid, event=master_id,
            seen=datetime.now(timezone.utc).isoformat(timespec="seconds"), href=href,
            etag=mapping["remote_etag"] if mapping else None)
        statement(connection, """UPDATE calendar_subscription_events SET origin='local'
            WHERE household_id=:household AND subscription_id=:subscription AND external_uid=:uid""",
            household=household, subscription=subscription_id, uid=uid)
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        statement(connection, """INSERT INTO calendar_outbound_jobs
            (id,subscription_id,household_id,event_id,external_uid,operation,resource_href,expected_etag,
             payload,status,attempt_count,next_attempt_at,safe_error_code,remote_payload,created_at,updated_at)
            VALUES(:id,:subscription,:household,:event,:uid,'put',:href,:etag,:payload,'pending',0,:next,
                   NULL,NULL,:now,:now)
            ON CONFLICT(subscription_id,external_uid) DO UPDATE SET
                event_id=:event,operation='put',resource_href=:href,expected_etag=:etag,payload=:payload,
                status='pending',attempt_count=0,next_attempt_at=:next,safe_error_code=NULL,
                remote_payload=NULL,updated_at=:now
            WHERE calendar_outbound_jobs.household_id=:household""",
            id=str(uuid.uuid4()), subscription=subscription_id, household=household, event=master_id,
            uid=uid, href=href, etag=mapping["remote_etag"] if mapping else None,
            payload=payload, next=now, now=now)
        return
    if operation != "delete":
        raise ValueError("Unsupported CalDAV operation.")
    existing_job = row(connection, """SELECT operation,status,attempt_count,expected_etag
        FROM calendar_outbound_jobs WHERE household_id=:household AND subscription_id=:subscription
          AND external_uid=:uid""", household=household, subscription=subscription_id, uid=uid)
    etag = mapping["remote_etag"] if mapping else None
    if (existing_job and existing_job["operation"] == "put" and existing_job["status"] == "pending"
            and existing_job["attempt_count"] == 0 and existing_job["expected_etag"] is None):
        statement(connection, """DELETE FROM calendar_outbound_jobs WHERE household_id=:household
            AND subscription_id=:subscription AND external_uid=:uid""",
            household=household, subscription=subscription_id, uid=uid)
        statement(connection, """DELETE FROM calendar_subscription_events WHERE household_id=:household
            AND subscription_id=:subscription AND external_uid=:uid""",
            household=household, subscription=subscription_id, uid=uid)
        return
    if not mapping and not existing_job:
        return
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    status = "pending" if etag else "conflict"
    error = None if etag else "precondition_failed"
    statement(connection, """INSERT INTO calendar_subscription_events
        (subscription_id,household_id,external_uid,recurrence_id,event_id,last_seen_at,remote_href,remote_etag,origin)
        VALUES(:subscription,:household,:uid,'',:event,:seen,:href,:etag,'local')
        ON CONFLICT(subscription_id,external_uid,recurrence_id) DO UPDATE SET origin='local'
        WHERE calendar_subscription_events.household_id=:household""",
        subscription=subscription_id, household=household, uid=uid, event=master_id, seen=now,
        href=href, etag=etag)
    statement(connection, """INSERT INTO calendar_outbound_jobs
        (id,subscription_id,household_id,event_id,external_uid,operation,resource_href,expected_etag,
         payload,status,attempt_count,next_attempt_at,safe_error_code,remote_payload,created_at,updated_at)
        VALUES(:id,:subscription,:household,:event,:uid,'delete',:href,:etag,NULL,:status,0,:next,:error,NULL,:now,:now)
        ON CONFLICT(subscription_id,external_uid) DO UPDATE SET
            event_id=:event,operation='delete',resource_href=:href,expected_etag=:etag,payload=NULL,
            status=:status,attempt_count=0,next_attempt_at=:next,safe_error_code=:error,
            remote_payload=NULL,updated_at=:now
        WHERE calendar_outbound_jobs.household_id=:household""",
        id=str(uuid.uuid4()), subscription=subscription_id, household=household, event=master_id,
        uid=uid, href=href, etag=etag, status=status, next=now, error=error, now=now)


def _queue_caldav_event_change(connection, user, event_id, *, operation="put"):
    household = user["household_id"]
    selected = row(connection, EVENTS_SQL + " AND i.id=:id", h=household, id=event_id)
    if not selected:
        return
    master_id = selected["series_item_id"] or selected["id"]
    mapped = statement(connection, """SELECT DISTINCT s.id FROM calendar_subscription_events m
        JOIN calendar_subscriptions s ON s.id=m.subscription_id AND s.household_id=m.household_id
        WHERE m.household_id=:household AND m.event_id IN (:event,:master)
          AND s.source_type='caldav' AND s.sync_mode='bidirectional' AND s.archived_at IS NULL""",
        household=household, event=event_id, master=master_id).scalars().all()
    desired = row(connection, """SELECT id FROM calendar_subscriptions WHERE household_id=:household
        AND calendar_id=:calendar AND source_type='caldav' AND sync_mode='bidirectional'
        AND archived_at IS NULL LIMIT 1""", household=household, calendar=selected["calendar_id"])
    if operation == "delete":
        for subscription_id in mapped:
            _queue_caldav_resource(connection, user, master_id, subscription_id, "delete")
        return
    if operation != "put":
        raise ValueError("Unsupported calendar change.")
    for subscription_id in mapped:
        if not desired or subscription_id != desired["id"]:
            _queue_caldav_resource(connection, user, master_id, subscription_id, "delete")
    if desired:
        _queue_caldav_resource(connection, user, master_id, desired["id"], "put")


def recurrence_position(event, occurrence):
    if not event["rule"]:
        raise DomainError(422, "Choose an occurrence from a repeating event.")
    if occurrence.isoformat() in event["exceptions"]:
        raise DomainError(409, "This calendar occurrence changed. Refresh and try again.")
    if event["allDay"]:
        start = datetime.combine(date.fromisoformat(event["start"]), time.min)
    else:
        event_zone = ZoneInfo(event["timezone"])
        local_start = datetime.fromisoformat(event["start"])
        local_end = datetime.fromisoformat(event["end"])
        duration = local_end - local_start
        start = attach_zone(local_start, event_zone)
    recurrence = rrulestr(event["rule"], dtstart=start)
    candidates = recurrence.xafter(start - timedelta(microseconds=1), count=MAX_SERIES_SPLIT_SCAN + 1, inc=True)
    for index, candidate in enumerate(candidates):
        if index >= MAX_SERIES_SPLIT_SCAN and candidate.date() <= occurrence:
            raise DomainError(422, "This repeating series is too long to split safely.")
        if candidate.date() == occurrence:
            if not event["allDay"]:
                try:
                    candidate_local = candidate.replace(tzinfo=None)
                    attach_zone(candidate_local, event_zone)
                    attach_zone(candidate_local + duration, event_zone)
                except DomainError:
                    raise DomainError(409, "This calendar occurrence changed. Refresh and try again.") from None
            return index, candidate
        if candidate.date() > occurrence:
            break
    raise DomainError(409, "This calendar occurrence changed. Refresh and try again.")


def replace_rule_count(rule, count):
    if count < 1:
        return None
    parts = [part for part in rule.split(";") if not part.startswith(("COUNT=", "UNTIL="))]
    parts.append(f"COUNT={count}")
    return ";".join(parts)


def edit_occurrence(connection, user, target, current, data, mutation, zone):
    household = user["household_id"]
    if mutation.replay_id:
        record = row(connection, EVENTS_SQL + " AND i.id=:id", h=household, id=mutation.replay_id)
        if not record or record["series_item_id"] != target:
            raise DomainError(404, "That calendar event was not found.")
        return 200, event_data(record, zone), None
    if not current:
        raise DomainError(404, "That calendar event was not found.")
    if expected_version(data) != current["version"]:
        raise DomainError(409, "This event changed on another device. Refresh and try again.")
    series = event_data(current, zone)
    if not series["rule"]:
        raise DomainError(422, "Choose an occurrence from a repeating event.")
    occurrence = parse_date(data.get("occurrenceDate"))
    recurrence_position(series, occurrence)

    one_off = {**data, "repeat": "", "rule": None, "exceptions": []}
    fields = validate(connection, household, one_off, zone, existing_category=current["category"],
                      existing_calendar_id=current["calendar_id"])
    exceptions = sorted(set(series["exceptions"] + [occurrence.isoformat()]))
    version = current["version"] + 1
    statement(connection, """UPDATE calendar_events SET exceptions=:exceptions
        WHERE household_id=:h AND item_id=:id""", exceptions=json.dumps(exceptions), h=household, id=target)
    statement(connection, """UPDATE items SET version=:version,updated_at=CURRENT_TIMESTAMP
        WHERE household_id=:h AND id=:id AND kind='event'""", version=version, h=household, id=target)

    override_id = str(uuid.uuid4())
    save_event(connection, user, override_id, fields, 1)
    statement(connection, """INSERT INTO calendar_occurrence_overrides
        (override_item_id,household_id,series_item_id,occurrence_date)
        VALUES(:override,:h,:series,:occurrence)""", override=override_id, h=household,
              series=target, occurrence=occurrence.isoformat())
    sync_event_reminder(connection, user, target)
    _queue_caldav_event_change(connection, user, target)
    mutation.finish(override_id, version)
    connection.commit()
    record = row(connection, EVENTS_SQL + " AND i.id=:id", h=household, id=override_id)
    return 200, event_data(record, zone), override_id


def edit_future(connection, user, target, current, data, mutation, zone):
    household = user["household_id"]
    if mutation.replay_id:
        record = row(connection, EVENTS_SQL + " AND i.id=:id", h=household, id=mutation.replay_id)
        if not record:
            raise DomainError(404, "That calendar event was not found.")
        return 200, event_data(record, zone), None
    if not current:
        raise DomainError(404, "That calendar event was not found.")
    if expected_version(data) != current["version"]:
        raise DomainError(409, "This event changed on another device. Refresh and try again.")
    series = event_data(current, zone)
    occurrence = parse_date(data.get("occurrenceDate"))
    prior_count, _ = recurrence_position(series, occurrence)
    fields = validate(connection, household, data, zone, existing_category=current["category"],
                      existing_calendar_id=current["calendar_id"])
    if not fields["rule"]:
        raise DomainError(422, "Choose a repeat schedule for this and future occurrences.")

    source_parts = dict(part.split("=", 1) for part in series["rule"].split(";"))
    source_count = int(source_parts["COUNT"]) if "COUNT" in source_parts else None
    if fields["rule"] == series["rule"] and source_count is not None:
        remaining = source_count - prior_count
        if remaining < 1:
            raise DomainError(409, "This calendar occurrence changed. Refresh and try again.")
        new_start = date.fromisoformat(fields["starts"]) if fields["all_day"] else datetime.fromisoformat(fields["starts"])
        fields["rule"] = validated_rule(replace_rule_count(fields["rule"], remaining), new_start)

    prior_exceptions = [day for day in series["exceptions"] if day < occurrence.isoformat()]
    future_exceptions = [day for day in json.loads(fields["exceptions"]) if day >= occurrence.isoformat()]
    fields["exceptions"] = json.dumps(future_exceptions)
    source_start = date.fromisoformat(series["start"]) if series["allDay"] else datetime.fromisoformat(series["start"])
    prefix_rule = validated_rule(replace_rule_count(series["rule"], prior_count), source_start) if prior_count else None
    version = current["version"] + 1
    statement(connection, """UPDATE calendar_events SET recurrence_rule=:rule,exceptions=:exceptions
        WHERE household_id=:h AND item_id=:id""", rule=prefix_rule, exceptions=json.dumps(prior_exceptions),
              h=household, id=target)
    if prior_count:
        statement(connection, """UPDATE items SET version=:version,updated_at=CURRENT_TIMESTAMP
            WHERE household_id=:h AND id=:id AND kind='event'""", version=version, h=household, id=target)
    else:
        statement(connection, """UPDATE items SET deleted_at=CURRENT_TIMESTAMP,version=:version,
            updated_at=CURRENT_TIMESTAMP WHERE household_id=:h AND id=:id AND kind='event'""",
                  version=version, h=household, id=target)
    sync_event_reminder(connection, user, target)

    future_id = str(uuid.uuid4())
    save_event(connection, user, future_id, fields, 1)
    statement(connection, """UPDATE calendar_occurrence_overrides SET series_item_id=:future
        WHERE household_id=:h AND series_item_id=:source AND occurrence_date>=:occurrence""",
              future=future_id, h=household, source=target, occurrence=occurrence.isoformat())
    _queue_caldav_event_change(connection, user, target)
    _queue_caldav_event_change(connection, user, future_id)
    mutation.finish(future_id, version)
    connection.commit()
    record = row(connection, EVENTS_SQL + " AND i.id=:id", h=household, id=future_id)
    return 200, event_data(record, zone), future_id


def write(database, user, operation, target, data):
    if user["role"] not in {"owner", "admin", "adult"}:
        raise DomainError(403, "Only an adult can change household events.")
    household = user["household_id"]
    zone = ZoneInfo(user["timezone"])
    imported = read_ics(data.get("ics"), zone) if operation == "calendar.import" else []
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        mutation = Mutation(connection, user, operation, data, target)
        replay = mutation.replay_id
        if target and row(connection, """SELECT 1 FROM calendar_subscription_events m
                LEFT JOIN calendar_subscriptions s ON s.id=m.subscription_id AND s.household_id=m.household_id
                WHERE m.household_id=:h AND m.event_id=:id
                  AND COALESCE(s.sync_mode,'read_only')<>'bidirectional'""", h=household, id=target):
            raise DomainError(403, "This subscribed calendar event is read-only.")
        if operation == "calendar.collection.create":
            if set(data) - {"name", "color", "mutationId", "csrf"}:
                raise DomainError(422, "Check the calendar fields and try again.")
            if replay:
                saved = row(connection, "SELECT id,name,color,is_default FROM calendars WHERE household_id=:h AND id=:id",
                            h=household, id=replay)
                if not saved:
                    raise DomainError(404, "That calendar was not found.")
            else:
                name = clean(data.get("name"), 80, required=True)
                color = data.get("color", "#78937D")
                if not isinstance(color, str) or color not in CALENDAR_COLORS:
                    raise DomainError(422, "Choose an available calendar color.")
                if row(connection, "SELECT 1 FROM calendars WHERE household_id=:h AND name=:name COLLATE NOCASE",
                       h=household, name=name):
                    raise DomainError(409, "A calendar with that name already exists.")
                calendar_id = str(uuid.uuid4())
                statement(connection, "INSERT INTO calendars(id,household_id,name,color) VALUES(:id,:h,:name,:color)",
                          id=calendar_id, h=household, name=name, color=color)
                mutation.finish(calendar_id, 1)
                connection.commit()
                saved = row(connection, "SELECT id,name,color,is_default FROM calendars WHERE household_id=:h AND id=:id",
                            h=household, id=calendar_id)
            return 201, {"id": saved["id"], "name": saved["name"], "color": saved["color"],
                         "isDefault": bool(saved["is_default"])}, saved["id"] if not replay else None
        if operation == "calendar.update" and data.get("scope") not in (None, "", "series", "occurrence", "future"):
            raise DomainError(422, "Choose how the repeating event should change.")
        if operation == "calendar.update" and data.get("scope") in {"occurrence", "future"} and not target:
            raise DomainError(422, "Choose an existing repeating event.")
        if operation == "calendar.import":
            if replay:
                return 201, {"created": int(replay)}, None
            created = 0
            for uid, fields, overrides in imported:
                if row(connection, EVENTS_SQL + " AND COALESCE(c.ics_uid,i.id || '@household-six.local')=:uid",
                       h=household, uid=uid):
                    continue
                override_dates = {item["occurrenceDate"] for item in overrides}
                master_exceptions = list(fields["exceptions"])
                master = {**fields, "exceptions": [day for day in master_exceptions if day not in override_dates]}
                series_id = str(uuid.uuid4())
                save_event(connection, user, series_id, validate(connection, household, master, zone), 1, uid)
                created += 1
                if not overrides:
                    continue
                series_row = row(connection, EVENTS_SQL + " AND i.id=:id", h=household, id=series_id)
                series = event_data(series_row, zone)
                for override in overrides:
                    occurrence = parse_date(override["occurrenceDate"])
                    _, scheduled = recurrence_position(series, occurrence)
                    recurrence_id = override["recurrenceId"]
                    if series["allDay"]:
                        if recurrence_id != occurrence.isoformat():
                            raise DomainError(422, "This iCalendar file has an unsupported modified occurrence.")
                    else:
                        scheduled_local = scheduled.replace(tzinfo=None).isoformat()
                        if recurrence_id != scheduled_local:
                            raise DomainError(422, "This iCalendar file has an unsupported modified occurrence.")
                    fields = {**override["fields"], "assignedTo": "", "repeat": "", "rule": None,
                              "exceptions": []}
                    override_id = str(uuid.uuid4())
                    save_event(connection, user, override_id, validate(connection, household, fields, zone), 1)
                    statement(connection, """INSERT INTO calendar_occurrence_overrides
                        (override_item_id,household_id,series_item_id,occurrence_date)
                        VALUES(:override,:h,:series,:occurrence)""", override=override_id, h=household,
                              series=series_id, occurrence=occurrence.isoformat())
                    created += 1
                statement(connection, """UPDATE calendar_events SET exceptions=:exceptions
                    WHERE household_id=:h AND item_id=:id""", exceptions=json.dumps(sorted(set(master_exceptions) | override_dates)),
                          h=household, id=series_id)
                sync_event_reminder(connection, user, series_id)
                _queue_caldav_event_change(connection, user, series_id)
            mutation.finish(str(created), 1)
            connection.commit()
            return 201, {"created": created}, "import" if created else None
        if operation == "calendar.update" and data.get("scope") == "occurrence" and target:
            current = row(connection, EVENTS_SQL + " AND i.id=:id", id=target, h=household)
            return edit_occurrence(connection, user, target, current, data, mutation, zone)
        if operation == "calendar.update" and data.get("scope") == "future" and target:
            current = row(connection, EVENTS_SQL + " AND i.id=:id", id=target, h=household)
            return edit_future(connection, user, target, current, data, mutation, zone)
        if operation == "calendar.delete" and replay:
            return 204, None, None
        entity = replay or target or str(uuid.uuid4())
        version = 1
        current = None
        if target:
            current = row(connection, EVENTS_SQL + " AND i.id=:id", id=entity, h=household)
            if not current:
                raise DomainError(404, "That calendar event was not found.")
            if not replay and expected_version(data) != current["version"]:
                raise DomainError(409, "This event changed on another device. Refresh and try again.")
            version = current["version"] + 1
        if not replay:
            if operation == "calendar.delete":
                _queue_caldav_event_change(connection, user, entity, operation="delete")
                overrides = statement(connection, """SELECT override_item_id FROM calendar_occurrence_overrides
                    WHERE household_id=:h AND series_item_id=:id""", h=household, id=entity).scalars().all()
                for override_id in overrides:
                    statement(connection, """UPDATE items SET deleted_at=CURRENT_TIMESTAMP,version=version+1,
                        updated_at=CURRENT_TIMESTAMP WHERE household_id=:h AND id=:id AND deleted_at IS NULL""",
                              h=household, id=override_id)
                    sync_event_reminder(connection, user, override_id)
                statement(connection, """UPDATE items SET deleted_at=CURRENT_TIMESTAMP,version=:v,
                    updated_at=CURRENT_TIMESTAMP WHERE household_id=:h AND id=:id AND kind='event'""",
                          id=entity, h=household, v=version)
                sync_event_reminder(connection, user, entity)
            else:
                fields = validate(connection, household, data, zone,
                                   existing_category=current["category"] if current else None,
                                   existing_calendar_id=current["calendar_id"] if current else None)
                save_event(connection, user, entity, fields, version)
                _queue_caldav_event_change(connection, user, entity)
            mutation.finish(entity, version)
            connection.commit()
        if operation == "calendar.delete":
            return 204, None, entity
        record = row(connection, EVENTS_SQL + " AND i.id=:id", id=entity, h=household)
        if not record:
            raise DomainError(404, "That calendar event was not found.")
        return 201 if operation == "calendar.create" else 200, event_data(record, zone), entity if not replay else None


def read_ics(raw, zone, *, allow_empty=False, max_bytes=128_000, max_events=100):
    if not isinstance(raw, str) or not raw or len(raw.encode("utf-8")) > max_bytes:
        limit_kb = max(1, max_bytes // 1000)
        raise DomainError(422, f"Choose an iCalendar file up to {limit_kb} KB.")
    if type(max_events) is not int or not 1 <= max_events <= 5000:
        raise ValueError("max_events must be between 1 and 5000")
    try:
        calendar = Calendar.from_ical(raw)
        parts = calendar.walk("VEVENT")
        if (not parts and not allow_empty) or len(parts) > max_events:
            message = ("Import between 1 and 100 events at a time." if max_events == 100
                       else "This subscribed calendar contains too many events.")
            raise DomainError(422, message)
        if not parts:
            return []
        records = {}
        for part in parts:
            recurrence_id = part.get("RECURRENCE-ID")
            if recurrence_id and recurrence_id.params.get("RANGE"):
                raise DomainError(422, "This iCalendar file uses a recurrence range that is unsupported.")
            if any(field in part for field in ("RDATE", "EXRULE")) or recurrence_id and "RRULE" in part:
                raise DomainError(422, "This iCalendar file uses recurrence features beyond skipped dates.")
            start = part.decoded("DTSTART")
            all_day = not isinstance(start, datetime)
            end = part.decoded("DTEND", None)
            if end is None:
                end = start + part.decoded("DURATION", ONE_DAY if all_day else timedelta(hours=1))
            if (not isinstance(end, datetime)) != all_day:
                raise ValueError

            rule = part.get("RRULE")
            source_zone = zone
            if not all_day and start.tzinfo:
                source = getattr(start.tzinfo, "key", None) or (str(start.tzinfo) if start.tzinfo == timezone.utc else None)
                if source:
                    try:
                        source_zone = ZoneInfo(source)
                    except ZoneInfoNotFoundError:
                        if rule:
                            raise DomainError(422, "Recurring imports must use a supported timezone.") from None
                elif rule:
                    raise DomainError(422, "Recurring imports must use a supported timezone.")

            def local(point):
                if isinstance(point, datetime) and point.tzinfo:
                    return point.astimezone(source_zone).replace(tzinfo=None)
                return point

            exceptions = part.get("EXDATE", [])
            if not isinstance(exceptions, list):
                exceptions = [exceptions]
            excluded = []
            for entry in exceptions:
                for item in entry.dts:
                    point = local(item.dt)
                    excluded.append((point.date() if isinstance(point, datetime) else point).isoformat())
            uid = clean(str(part.get("UID", "")), 255, required=True)
            category_property = part.get("CATEGORIES")
            category_values = getattr(category_property, "cats", [category_property]) if category_property else []
            normalized_categories = [str(value).strip().casefold() for value in category_values]
            category = next((value for value in normalized_categories if value in EVENT_CATEGORIES),
                            "other" if normalized_categories else "general")
            fields = {
                "title": clean(str(part.get("SUMMARY", "Untitled event")), 120, required=True),
                "details": clean(str(part.get("DESCRIPTION", "")), 1000),
                "category": category,
                "calendarName": clean(str(part.get("X-HOUSEHOLD-SIX-CALENDAR", "Family")), 80, required=True),
                "allDay": all_day, "start": local(start).isoformat(), "end": local(end).isoformat(),
                "timezone": source_zone.key,
                "rule": rule.to_ical().decode("ascii") if rule else None,
                "exceptions": excluded,
            }
            record = records.setdefault(uid, {"master": None, "overrides": []})
            if recurrence_id:
                if "EXDATE" in part:
                    raise DomainError(422, "This iCalendar file uses recurrence features beyond skipped dates.")
                point = recurrence_id.dt
                if not isinstance(point, (date, datetime)):
                    raise ValueError
                record["overrides"].append({"recurrencePoint": point, "fields": fields})
            else:
                if record["master"] is not None:
                    raise DomainError(422, "This iCalendar file contains duplicate event masters.")
                record["master"] = fields
        result = []
        for uid, record in records.items():
            if record["master"] is None:
                raise DomainError(422, "Import each modified occurrence with its recurring event.")
            if record["overrides"] and not record["master"]["rule"]:
                raise DomainError(422, "Modified iCalendar occurrences need a recurring event.")
            if record["overrides"] and any(item["fields"]["allDay"] != record["master"]["allDay"]
                                           for item in record["overrides"]):
                raise DomainError(422, "Modified occurrences must keep the event date type.")
            master_zone = ZoneInfo(record["master"]["timezone"])
            seen_dates = set()
            for item in record["overrides"]:
                point = item.pop("recurrencePoint")
                if record["master"]["allDay"]:
                    if isinstance(point, datetime):
                        raise DomainError(422, "Modified occurrences must keep the event date type.")
                    normalized = point
                else:
                    if not isinstance(point, datetime):
                        raise DomainError(422, "Modified occurrences must keep the event date type.")
                    normalized = point.astimezone(master_zone).replace(tzinfo=None) if point.tzinfo else point
                occurrence = normalized.date().isoformat() if isinstance(normalized, datetime) else normalized.isoformat()
                if occurrence in seen_dates:
                    raise DomainError(422, "This iCalendar file contains duplicate modified occurrences.")
                seen_dates.add(occurrence)
                item["occurrenceDate"] = occurrence
                item["recurrenceId"] = normalized.isoformat()
            result.append((uid, record["master"], record["overrides"]))
        return result
    except DomainError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError):
        raise DomainError(422, "That iCalendar file could not be read.") from None


def _serialize_ics_records(records, zone):
    calendar = Calendar()
    calendar.add("prodid", "-//Household Six//Calendar//EN")
    calendar.add("version", "2.0")
    added_zones = {"UTC"}
    components = []
    by_id = {record["id"]: record for record in records}
    override_dates = {}
    for record in records:
        if record["series_item_id"]:
            override_dates.setdefault(record["series_item_id"], set()).add(record["occurrence_date"])

    def add_zone(event):
        if event["allDay"]:
            return
        source = ZoneInfo(event["timezone"])
        if source.key not in added_zones:
            calendar.add_component(Timezone.from_tzinfo(
                source, first_date=date(1900, 1, 1), last_date=date(2101, 1, 1),
            ))
            added_zones.add(source.key)

    def add_stamp(component):
        component.add("dtstamp", datetime.now(timezone.utc))

    def time_fields(event):
        add_zone(event)
        if event["allDay"]:
            return tuple(date.fromisoformat(event[field]) for field in ("start", "end"))
        source = ZoneInfo(event["timezone"])
        return tuple(datetime.fromisoformat(event[field]).replace(tzinfo=source) for field in ("start", "end"))

    for record in records:
        event = event_data(record, zone)
        if not event["start"]:
            continue
        component = Event()
        component.add("summary", event["title"])
        component.add("description", event["details"])
        component.add("categories", event["category"].upper())
        component.add("X-HOUSEHOLD-SIX-CALENDAR", event["calendarName"])
        add_stamp(component)
        start, end = time_fields(event)
        if record["series_item_id"]:
            master_record = by_id.get(record["series_item_id"])
            if not master_record:
                continue
            master = event_data(master_record, zone)
            occurrence = parse_date(record["occurrence_date"])
            candidate_series = {**master, "exceptions": [day for day in master["exceptions"]
                                                              if day != occurrence.isoformat()]}
            _, recurrence_point = recurrence_position(candidate_series, occurrence)
            component.add("uid", master_record["ics_uid"] or f"{master_record['id']}@household-six.local")
            component.add("recurrence-id", occurrence if master["allDay"] else recurrence_point)
        else:
            component.add("uid", record["ics_uid"] or f"{event['id']}@household-six.local")
            if event["rule"]:
                component.add("rrule", event["rule"])
                excluded = set(event["exceptions"]) - override_dates.get(event["id"], set())
                for value in sorted(excluded):
                    day = date.fromisoformat(value)
                    exception = datetime.combine(day, start.timetz()) if isinstance(start, datetime) else day
                    component.add("exdate", exception)
        component.add("dtstart", start)
        component.add("dtend", end)
        components.append(component)
    for component in components:
        calendar.add_component(component)
    return calendar.to_ical()


def export_ics(database, user):
    zone = ZoneInfo(user["timezone"])
    with database.connect() as connection:
        records = statement(connection, EVENTS_SQL, h=user["household_id"]).mappings().all()
    return _serialize_ics_records(records, zone)


def export_event_ics(connection, user, event_id):
    """Serialize one event resource, including recurrence exceptions for its master."""
    household = user["household_id"]
    selected = row(connection, EVENTS_SQL + " AND i.id=:id", h=household, id=event_id)
    if not selected:
        raise DomainError(404, "That calendar event was not found.")
    master_id = selected["series_item_id"] or selected["id"]
    records = statement(connection, EVENTS_SQL + " AND (i.id=:master OR o.series_item_id=:master)",
                        h=household, master=master_id).mappings().all()
    return _serialize_ics_records(records, ZoneInfo(user["timezone"]))
