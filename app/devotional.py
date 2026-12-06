"""Optional user-authored scripture reading and family prayer records."""
from datetime import date, datetime, timedelta, timezone
import re
import uuid

from app import notifications, permissions
from app.mutations import DomainError, Mutation, clean, expected_version, row, statement

ADULT_ROLES = {"owner", "admin", "adult"}


def _visibility(value):
    if value not in {"family", "private"}:
        raise DomainError(422, "Choose family or private visibility.")
    return value


def _day(value, label="date"):
    if not isinstance(value, str):
        raise DomainError(422, f"Choose a valid {label}.")
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise DomainError(422, f"Choose a valid {label}.") from None
    if parsed.isoformat() != value:
        raise DomainError(422, f"Choose a valid {label}.")
    return parsed.isoformat()


def _reminder_time(value):
    if value in (None, ""):
        return None
    if not isinstance(value, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
        raise DomainError(422, "Choose a valid daily reminder time.")
    return value


def _active_member(connection, user, identifier):
    exists = row(connection, """SELECT 1 FROM users WHERE id=:member AND household_id=:h
        AND disabled_at IS NULL AND role<>'display'""", member=identifier, h=user["household_id"])
    if not exists:
        raise DomainError(404, "This household member was not found.")


def _days(value):
    if not isinstance(value, list) or not 1 <= len(value) <= 365:
        raise DomainError(422, "Add between one and 365 reading days.")
    cleaned = []
    for entry in value:
        if not isinstance(entry, dict) or set(entry) - {"scriptureReference", "content"}:
            raise DomainError(422, "Check each reading day and try again.")
        cleaned.append({
            "scripture": clean(entry.get("scriptureReference"), 160, required=True),
            "content": clean(entry.get("content"), 4000),
        })
    return cleaned


def _visible(user, record):
    return record["visibility"] == "family" or record["created_by"] == user["id"]


def load(database, user):
    if user["role"] == "display":
        return {"devotionals": [], "plans": [], "prayers": [], "notes": []}
    household, actor = user["household_id"], user["id"]
    with database.connect() as connection:
        devotionals = [dict(item) for item in statement(connection, """SELECT id,title,scripture_reference AS scriptureReference,
            content,visibility,created_by AS createdBy,version FROM devotional_entries
            WHERE household_id=:h AND archived_at IS NULL AND (visibility='family' OR created_by=:actor)
            ORDER BY created_at DESC,id""", h=household, actor=actor).mappings()]
        plan_records = list(statement(connection, """SELECT id,title,visibility,start_on AS startOn,
            reminder_time AS reminderTime,created_by AS createdBy,version
            FROM reading_plans WHERE household_id=:h AND archived_at IS NULL
            AND (visibility='family' OR created_by=:actor) ORDER BY start_on,title,id""",
            h=household, actor=actor).mappings())
        plans = []
        for plan in plan_records:
            days = [dict(day) for day in statement(connection, """SELECT id,day_number AS dayNumber,
                scripture_reference AS scriptureReference,content FROM reading_plan_days
                WHERE household_id=:h AND plan_id=:plan ORDER BY day_number""", h=household, plan=plan["id"]).mappings()]
            progress_rows = {record["day_number"]: record for record in statement(connection, """SELECT day_number,
                id,completed_at,version FROM reading_progress WHERE household_id=:h AND plan_id=:plan AND member_id=:actor""",
                h=household, plan=plan["id"], actor=actor).mappings()}
            for day in days:
                progress = progress_rows.get(day["dayNumber"])
                day.update({"completed": bool(progress and progress["completed_at"]),
                            "completedAt": progress["completed_at"] if progress else None,
                            "version": progress["version"] if progress else 0})
            plans.append({**plan, "days": days})
        prayers = [dict(item) for item in statement(connection, """SELECT id,title,details,visibility,created_by AS createdBy,
            created_at AS createdAt,answered_on AS answeredOn,answer_note AS answerNote,version FROM prayer_requests
            WHERE household_id=:h AND archived_at IS NULL AND (visibility='family' OR created_by=:actor)
            ORDER BY answered_on IS NOT NULL,created_at DESC,id""", h=household, actor=actor).mappings()]
        notes = [dict(item) for item in statement(connection, """SELECT id,devotional_id AS devotionalId,
            plan_day_id AS planDayId,note,version,updated_at AS updatedAt FROM devotional_notes
            WHERE household_id=:h AND member_id=:actor ORDER BY updated_at DESC,id""", h=household, actor=actor).mappings()]
        return {"devotionals": devotionals, "plans": plans, "prayers": prayers, "notes": notes}


def _get_devotional(connection, user, identifier):
    record = row(connection, """SELECT * FROM devotional_entries WHERE id=:id AND household_id=:h
        AND archived_at IS NULL""", id=identifier, h=user["household_id"])
    if not record or not _visible(user, record):
        raise DomainError(404, "This devotional entry was not found.")
    return dict(record)


def _get_plan(connection, user, identifier):
    record = row(connection, """SELECT * FROM reading_plans WHERE id=:id AND household_id=:h
        AND archived_at IS NULL""", id=identifier, h=user["household_id"])
    if not record or not _visible(user, record):
        raise DomainError(404, "This reading plan was not found.")
    return dict(record)


def _get_prayer(connection, user, identifier, *, archived=False):
    query = "SELECT * FROM prayer_requests WHERE id=:id AND household_id=:h"
    if not archived:
        query += " AND archived_at IS NULL"
    record = row(connection, query, id=identifier, h=user["household_id"])
    if not record or not _visible(user, record):
        raise DomainError(404, "This prayer request was not found.")
    return dict(record)


def _devotional_json(record):
    return {"id": record["id"], "title": record["title"],
            "scriptureReference": record["scripture_reference"], "content": record["content"],
            "visibility": record["visibility"], "createdBy": record["created_by"], "version": record["version"]}


def _plan_json(connection, user, identifier):
    plans = load(connection.engine, user)["plans"]
    return next(plan for plan in plans if plan["id"] == identifier)


def _sync_plan_reminder(connection, user, plan, *, archived=False):
    household = row(connection, "SELECT timezone FROM households WHERE id=:h", h=user["household_id"])
    if not household:
        raise DomainError(404, "This household profile was not found.")
    actor = {"id": plan["created_by"], "household_id": user["household_id"],
             "timezone": household["timezone"]}
    count = statement(connection, """SELECT count(*) FROM reading_plan_days
        WHERE household_id=:h AND plan_id=:plan""", h=user["household_id"], plan=plan["id"]).scalar_one()
    start_on = plan["start_on"]
    end_on = None
    if count:
        try:
            end_on = (date.fromisoformat(start_on) + timedelta(days=count - 1)).isoformat()
        except OverflowError:
            raise DomainError(422, "Choose a reading-plan date within the supported range.") from None
    private_recipients = [plan["created_by"]] if plan["visibility"] == "private" else None
    title = "Reading time" if plan["visibility"] == "private" else "Family reading time"
    notifications.sync_daily_reminder(
        connection, actor, key=f"devotional.plan:{plan['id']}", category="announcement",
        title=title, body="Your reading plan has today’s reading ready.",
        local_date=None if archived else start_on,
        local_time=None if archived else plan["reminder_time"], local_end_date=end_on,
        recipient_ids=private_recipients,
    )


def reconcile_plan_reminders(database):
    """Repair source jobs for saved plans after process restart or database restore."""
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        plans = statement(connection, """SELECT p.*,h.timezone FROM reading_plans p
            JOIN households h ON h.id=p.household_id WHERE p.archived_at IS NULL
            AND p.reminder_time IS NOT NULL ORDER BY p.household_id,p.id""").mappings().all()
        active = {(plan["household_id"], f"devotional.plan:{plan['id']}") for plan in plans}
        for plan in plans:
            _sync_plan_reminder(connection, {"household_id": plan["household_id"]}, plan)
        existing = statement(connection, """SELECT r.source_key,r.household_id,r.created_by,h.timezone
            FROM scheduled_reminders r JOIN households h ON h.id=r.household_id
            WHERE r.source_key LIKE 'devotional.plan:%'""").mappings().all()
        for reminder in existing:
            if (reminder["household_id"], reminder["source_key"]) in active:
                continue
            actor = {"id": reminder["created_by"], "household_id": reminder["household_id"],
                     "timezone": reminder["timezone"]}
            notifications.sync_source_reminder(
                connection, actor, key=reminder["source_key"], category="announcement",
                signature=None, title="Reading time", body="Your reading plan has today’s reading ready.",
                due_at=None, recurrence="daily", interval=1,
            )
        connection.commit()


def _prayer_json(record):
    return {"id": record["id"], "title": record["title"], "details": record["details"],
            "visibility": record["visibility"], "createdBy": record["created_by"],
            "answeredOn": record["answered_on"], "answerNote": record["answer_note"], "version": record["version"]}


def _adult(user):
    if user["role"] not in ADULT_ROLES or not permissions.allowed(user["role"], "devotional.manage"):
        raise DomainError(403, "Only an adult can manage family reading content.")


def _can_manage_prayer(user, prayer):
    if prayer["created_by"] == user["id"]:
        return permissions.allowed(user["role"], "prayer.manage.self")
    return prayer["visibility"] == "family" and permissions.allowed(user["role"], "devotional.manage")


def write(database, user, operation, target, data):
    if user["role"] == "display":
        raise DomainError(403, "This read-only display cannot change devotional records.")
    household, actor = user["household_id"], user["id"]
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        mutation = Mutation(connection, user, operation, data, target)
        entity = mutation.replay_id or target or str(uuid.uuid4())

        if operation.startswith("devotional.") and operation not in {"devotional.plan.create", "devotional.plan.update",
                                                                        "devotional.plan.archive", "devotional.progress",
                                                                        "devotional.plan.reminder", "devotional.note"}:
            _adult(user)
            if operation == "devotional.create":
                if mutation.replay_id:
                    record = row(connection, "SELECT * FROM devotional_entries WHERE id=:id AND household_id=:h",
                                 id=entity, h=household)
                    return 201, _devotional_json(record), None
                fields = {"title": clean(data.get("title"), 120, required=True),
                          "reference": clean(data.get("scriptureReference"), 160, required=True),
                          "content": clean(data.get("content"), 12000, required=True),
                          "visibility": _visibility(data.get("visibility"))}
                statement(connection, """INSERT INTO devotional_entries(id,household_id,title,scripture_reference,content,
                    visibility,created_by) VALUES(:id,:h,:title,:reference,:content,:visibility,:actor)""",
                    id=entity, h=household, actor=actor, **fields)
                mutation.finish(entity, 1)
                connection.commit()
                return 201, _devotional_json(row(connection, "SELECT * FROM devotional_entries WHERE id=:id AND household_id=:h",
                                                  id=entity, h=household)), entity
            previous = _get_devotional(connection, user, target)
            if mutation.replay_id:
                return 200, _devotional_json(previous), None
            version = expected_version(data)
            if version != previous["version"]:
                raise DomainError(409, "This devotional entry changed. Refresh and try again.")
            version += 1
            if operation == "devotional.update":
                fields = {"title": clean(data.get("title"), 120, required=True),
                          "reference": clean(data.get("scriptureReference"), 160, required=True),
                          "content": clean(data.get("content"), 12000, required=True),
                          "visibility": _visibility(data.get("visibility"))}
                statement(connection, """UPDATE devotional_entries SET title=:title,scripture_reference=:reference,
                    content=:content,visibility=:visibility,version=:version WHERE id=:id AND household_id=:h""",
                    **fields, version=version, id=target, h=household)
            elif operation == "devotional.archive":
                statement(connection, """UPDATE devotional_entries SET archived_at=:at,version=:version
                    WHERE id=:id AND household_id=:h""", at=datetime.now(timezone.utc).isoformat(),
                    version=version, id=target, h=household)
            else:
                raise DomainError(404, "This devotional operation was not found.")
            mutation.finish(target, version)
            connection.commit()
            if operation == "devotional.archive":
                return 204, None, target
            return 200, _devotional_json(row(connection, "SELECT * FROM devotional_entries WHERE id=:id AND household_id=:h",
                                              id=target, h=household)), target

        if operation in {"devotional.plan.create", "devotional.plan.update", "devotional.plan.archive",
                         "devotional.plan.reminder"}:
            _adult(user)
            if operation == "devotional.plan.create":
                if mutation.replay_id:
                    return 201, _plan_json(connection, user, entity), None
                title = clean(data.get("title"), 120, required=True)
                visibility = _visibility(data.get("visibility"))
                start_on = _day(data.get("startOn"), "plan start date")
                reminder_time = _reminder_time(data.get("reminderTime"))
                days = _days(data.get("days"))
                statement(connection, """INSERT INTO reading_plans
                    (id,household_id,title,visibility,start_on,reminder_time,created_by)
                    VALUES(:id,:h,:title,:visibility,:start,:reminder,:actor)""",
                    id=entity, h=household, title=title, visibility=visibility, start=start_on,
                    reminder=reminder_time, actor=actor)
                for day_number, item in enumerate(days, 1):
                    statement(connection, """INSERT INTO reading_plan_days(id,household_id,plan_id,day_number,
                        scripture_reference,content) VALUES(:id,:h,:plan,:number,:reference,:content)""",
                        id=str(uuid.uuid4()), h=household, plan=entity, number=day_number,
                        reference=item["scripture"], content=item["content"])
                plan_record = row(connection, "SELECT * FROM reading_plans WHERE id=:id AND household_id=:h",
                                  id=entity, h=household)
                if reminder_time:
                    _sync_plan_reminder(connection, user, dict(plan_record))
                mutation.finish(entity, 1)
                connection.commit()
                return 201, _plan_json(connection, user, entity), entity
            previous = _get_plan(connection, user, target)
            if mutation.replay_id:
                return 200, _plan_json(connection, user, target), None
            version = expected_version(data)
            if version != previous["version"]:
                raise DomainError(409, "This reading plan changed. Refresh and try again.")
            if operation == "devotional.plan.reminder":
                if set(data) - {"csrf", "mutationId", "expectedVersion", "reminderTime"}:
                    raise DomainError(422, "Check the reminder settings and try again.")
                reminder_time = _reminder_time(data.get("reminderTime"))
                version += 1
                statement(connection, """UPDATE reading_plans SET reminder_time=:time,version=:version
                    WHERE id=:id AND household_id=:h""", time=reminder_time, version=version,
                    id=target, h=household)
                plan = {**previous, "reminder_time": reminder_time, "version": version}
                _sync_plan_reminder(connection, user, plan)
                mutation.finish(target, version)
                connection.commit()
                return 200, _plan_json(connection, user, target), target
            version += 1
            if operation == "devotional.plan.update":
                days = _days(data.get("days"))
                progress_day = row(connection, """SELECT MAX(day_number) highest FROM reading_progress
                    WHERE household_id=:h AND plan_id=:plan""", h=household, plan=target)["highest"] or 0
                noted_day = row(connection, """SELECT MAX(d.day_number) highest FROM reading_plan_days d
                    JOIN devotional_notes n ON n.plan_day_id=d.id AND n.household_id=d.household_id
                    WHERE d.household_id=:h AND d.plan_id=:plan""", h=household, plan=target)["highest"] or 0
                if len(days) < max(progress_day, noted_day):
                    raise DomainError(409, "This plan has private notes or reading progress beyond the proposed last day.")
                title = clean(data.get("title"), 120, required=True)
                visibility = _visibility(data.get("visibility"))
                start_on = _day(data.get("startOn"), "plan start date")
                reminder_time = _reminder_time(data.get("reminderTime", previous["reminder_time"]))
                statement(connection, """UPDATE reading_plans SET title=:title,visibility=:visibility,start_on=:start,
                    reminder_time=:reminder,version=:version WHERE id=:id AND household_id=:h""",
                    title=title, visibility=visibility, start=start_on, reminder=reminder_time,
                    version=version, id=target, h=household)
                existing_days = statement(connection, """SELECT id,day_number FROM reading_plan_days
                    WHERE household_id=:h AND plan_id=:plan ORDER BY day_number""",
                    h=household, plan=target).mappings().all()
                for day_number, item in enumerate(days, 1):
                    if day_number <= len(existing_days):
                        existing = existing_days[day_number - 1]
                        statement(connection, """UPDATE reading_plan_days SET day_number=:number,
                            scripture_reference=:reference,content=:content WHERE id=:id AND household_id=:h
                            AND plan_id=:plan""", number=day_number, reference=item["scripture"],
                            content=item["content"], id=existing["id"], h=household, plan=target)
                    else:
                        statement(connection, """INSERT INTO reading_plan_days(id,household_id,plan_id,day_number,
                            scripture_reference,content) VALUES(:id,:h,:plan,:number,:reference,:content)""",
                            id=str(uuid.uuid4()), h=household, plan=target, number=day_number,
                            reference=item["scripture"], content=item["content"])
                for removed in existing_days[len(days):]:
                    statement(connection, "DELETE FROM reading_plan_days WHERE id=:id AND household_id=:h AND plan_id=:plan",
                              id=removed["id"], h=household, plan=target)
                updated = row(connection, "SELECT * FROM reading_plans WHERE id=:id AND household_id=:h",
                              id=target, h=household)
                _sync_plan_reminder(connection, user, dict(updated))
            elif operation == "devotional.plan.archive":
                statement(connection, """UPDATE reading_plans SET archived_at=:at,version=:version
                    WHERE id=:id AND household_id=:h""", at=datetime.now(timezone.utc).isoformat(),
                    version=version, id=target, h=household)
                _sync_plan_reminder(connection, user, previous, archived=True)
            else:
                raise DomainError(404, "This reading-plan operation was not found.")
            mutation.finish(target, version)
            connection.commit()
            if operation == "devotional.plan.archive":
                return 204, None, target
            return 200, _plan_json(connection, user, target), target

        if operation == "devotional.progress":
            if not permissions.allowed(user["role"], "reading.progress.self"):
                raise DomainError(403, "This account cannot record reading progress.")
            plan_id = data.get("planId")
            if not isinstance(plan_id, str):
                raise DomainError(422, "Choose a reading plan and day.")
            plan = _get_plan(connection, user, plan_id)
            day_number = data.get("dayNumber")
            if type(day_number) is not int or not row(connection, """SELECT 1 FROM reading_plan_days
                WHERE household_id=:h AND plan_id=:plan AND day_number=:day""",
                h=household, plan=plan_id, day=day_number):
                raise DomainError(404, "This reading day was not found.")
            if type(data.get("completed")) is not bool:
                raise DomainError(422, "Choose whether the reading is complete.")
            previous = row(connection, """SELECT * FROM reading_progress WHERE household_id=:h AND plan_id=:plan
                AND member_id=:actor AND day_number=:day""", h=household, plan=plan_id, actor=actor, day=day_number)
            if mutation.replay_id:
                record = row(connection, "SELECT * FROM reading_progress WHERE id=:id AND household_id=:h AND member_id=:actor",
                             id=entity, h=household, actor=actor)
                return 200, {"id": entity, "planId": plan_id, "dayNumber": day_number,
                             "completed": bool(record["completed_at"]), "version": record["version"]}, None
            if previous and expected_version(data) != previous["version"]:
                raise DomainError(409, "This reading progress changed. Refresh and try again.")
            version = previous["version"] + 1 if previous else 1
            progress_id = previous["id"] if previous else entity
            completed_at = datetime.now(timezone.utc).isoformat() if data["completed"] else None
            if previous:
                statement(connection, """UPDATE reading_progress SET completed_at=:completed,version=:version
                    WHERE id=:id AND household_id=:h AND member_id=:actor""", completed=completed_at,
                    version=version, id=progress_id, h=household, actor=actor)
            else:
                statement(connection, """INSERT INTO reading_progress(id,household_id,plan_id,member_id,day_number,completed_at)
                    VALUES(:id,:h,:plan,:actor,:day,:completed)""", id=progress_id, h=household,
                    plan=plan_id, actor=actor, day=day_number, completed=completed_at)
            mutation.finish(progress_id, version)
            connection.commit()
            return 200, {"id": progress_id, "planId": plan_id, "dayNumber": day_number,
                         "completed": data["completed"], "version": version}, progress_id

        if operation == "devotional.note":
            if not permissions.allowed(user["role"], "devotional.note.self"):
                raise DomainError(403, "This account cannot save personal reading notes.")
            devotional_id = data.get("devotionalId")
            plan_day_id = data.get("planDayId")
            if (isinstance(devotional_id, str)) == (isinstance(plan_day_id, str)):
                raise DomainError(422, "Choose one devotional entry or reading day for this note.")
            if devotional_id:
                _get_devotional(connection, user, devotional_id)
            else:
                day = row(connection, """SELECT d.id,p.id plan_id FROM reading_plan_days d JOIN reading_plans p
                    ON p.id=d.plan_id AND p.household_id=d.household_id WHERE d.id=:id AND d.household_id=:h
                    AND p.archived_at IS NULL""", id=plan_day_id, h=household)
                if not day:
                    raise DomainError(404, "This reading day was not found.")
                _get_plan(connection, user, day["plan_id"])
            note = clean(data.get("note"), 4000, required=True)
            existing = row(connection, """SELECT * FROM devotional_notes WHERE household_id=:h AND member_id=:actor
                AND ((:devotional IS NOT NULL AND devotional_id=:devotional) OR (:plan_day IS NOT NULL AND plan_day_id=:plan_day))""",
                h=household, actor=actor, devotional=devotional_id, plan_day=plan_day_id)
            if mutation.replay_id:
                record = row(connection, "SELECT * FROM devotional_notes WHERE id=:id AND household_id=:h AND member_id=:actor",
                             id=entity, h=household, actor=actor)
                return 200, {"id": entity, "devotionalId": record["devotional_id"],
                             "planDayId": record["plan_day_id"], "note": record["note"], "version": record["version"]}, None
            if existing and expected_version(data) != existing["version"]:
                raise DomainError(409, "This private note changed. Refresh and try again.")
            version = existing["version"] + 1 if existing else 1
            note_id = existing["id"] if existing else entity
            if existing:
                statement(connection, """UPDATE devotional_notes SET note=:note,version=:version,updated_at=:at
                    WHERE id=:id AND household_id=:h AND member_id=:actor""", note=note, version=version,
                    at=datetime.now(timezone.utc).isoformat(), id=note_id, h=household, actor=actor)
            else:
                statement(connection, """INSERT INTO devotional_notes(id,household_id,member_id,devotional_id,plan_day_id,note)
                    VALUES(:id,:h,:actor,:devotional,:plan_day,:note)""", id=note_id, h=household,
                    actor=actor, devotional=devotional_id, plan_day=plan_day_id, note=note)
            mutation.finish(note_id, version)
            connection.commit()
            return 200, {"id": note_id, "devotionalId": devotional_id, "planDayId": plan_day_id,
                         "note": note, "version": version}, note_id

        if operation == "prayer.create":
            if not permissions.allowed(user["role"], "prayer.create.self"):
                raise DomainError(403, "This account cannot create a prayer request.")
            if mutation.replay_id:
                return 201, _prayer_json(_get_prayer(connection, user, entity, archived=True)), None
            fields = {"title": clean(data.get("title"), 120, required=True),
                      "details": clean(data.get("details"), 4000), "visibility": _visibility(data.get("visibility"))}
            statement(connection, """INSERT INTO prayer_requests(id,household_id,title,details,visibility,created_by)
                VALUES(:id,:h,:title,:details,:visibility,:actor)""", id=entity, h=household, actor=actor, **fields)
            mutation.finish(entity, 1)
            connection.commit()
            return 201, _prayer_json(_get_prayer(connection, user, entity)), entity

        if operation in {"prayer.update", "prayer.answer", "prayer.archive"}:
            prayer = _get_prayer(connection, user, target, archived=operation == "prayer.archive" or bool(mutation.replay_id))
            if not _can_manage_prayer(user, prayer):
                raise DomainError(403, "You are not allowed to change this prayer request.")
            if mutation.replay_id:
                return 200, _prayer_json(prayer), None
            version = expected_version(data)
            if version != prayer["version"]:
                raise DomainError(409, "This prayer request changed. Refresh and try again.")
            version += 1
            if operation == "prayer.update":
                fields = {"title": clean(data.get("title"), 120, required=True),
                          "details": clean(data.get("details"), 4000),
                          "visibility": _visibility(data.get("visibility"))}
                statement(connection, """UPDATE prayer_requests SET title=:title,details=:details,visibility=:visibility,
                    version=:version WHERE id=:id AND household_id=:h""", **fields, version=version, id=target, h=household)
            elif operation == "prayer.answer":
                answered_on = _day(data.get("answeredOn"), "answered date") if data.get("answeredOn") else None
                answer_note = clean(data.get("answerNote", ""), 2000)
                statement(connection, """UPDATE prayer_requests SET answered_on=:answered,answer_note=:note,version=:version
                    WHERE id=:id AND household_id=:h""", answered=answered_on, note=answer_note,
                    version=version, id=target, h=household)
            else:
                statement(connection, """UPDATE prayer_requests SET archived_at=:at,version=:version
                    WHERE id=:id AND household_id=:h""", at=datetime.now(timezone.utc).isoformat(),
                    version=version, id=target, h=household)
            mutation.finish(target, version)
            connection.commit()
            if operation == "prayer.archive":
                return 204, None, target
            return 200, _prayer_json(row(connection, "SELECT * FROM prayer_requests WHERE id=:id AND household_id=:h",
                                          id=target, h=household)), target

        raise DomainError(404, "This devotional operation was not found.")
