"""Exercise authenticated HTTP persistence against the disposable Compose app."""
from __future__ import annotations

import http.cookiejar
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import urllib.error
import urllib.request
import uuid


BASE = os.environ.get("HOUSEHOLD_SIX_URL", "http://127.0.0.1:18088").rstrip("/")
RUN_ID = os.environ["CI_RUN_ID"]
USERNAME = f"ci-{RUN_ID[:24]}"
PASSWORD = f"CI-{uuid.uuid5(uuid.NAMESPACE_URL, RUN_ID).hex}-Safe-Passphrase"
CHILD_USERNAME = f"child-{RUN_ID[:24]}"
CHILD_PASSWORD = f"Child-{uuid.uuid5(uuid.NAMESPACE_DNS, RUN_ID).hex}-Passphrase"
TITLE = f"compose-persistence-{RUN_ID}"
CHORE_TITLE = f"compose-checklist-{RUN_ID}"
APPROVAL_CHORE_TITLE = f"compose-approval-chore-{RUN_ID}"
MEAL_TITLE = f"compose-meal-reminder-{RUN_ID}"
CALENDAR_TITLE = f"compose-calendar-reminder-{RUN_ID}"
CALENDAR_SERIES_TITLE = f"compose-calendar-series-{RUN_ID}"
CALENDAR_OVERRIDE_TITLE = f"compose-calendar-override-{RUN_ID}"
CALENDAR_FUTURE_TITLE = f"compose-calendar-future-{RUN_ID}"
DOCUMENT_TITLE = f"compose-private-document-{RUN_ID}"
PHOTO_CAPTION = f"compose-photo-{RUN_ID}"
REMINDER_TITLE = f"compose-reminder-{RUN_ID}"
MAINTENANCE_TITLE = f"compose-maintenance-{RUN_ID}"
VEHICLE_NICKNAME = f"compose-vehicle-{RUN_ID}"
HABIT_TITLE = f"compose-weekly-habit-{RUN_ID}"
ALLOWANCE_NOTE = f"compose-allowance-{RUN_ID}"
BUDGET_BILL_TITLE = f"compose-bill-{RUN_ID}"
BUDGET_INCOME_SOURCE = f"compose-income-{RUN_ID}"
BUDGET_EXPENSE_DESCRIPTION = f"compose-expense-{RUN_ID}"
RECIPE_TITLE = f"compose-recipe-{RUN_ID}"
ANNOUNCEMENT_TITLE = f"compose-targeted-announcement-{RUN_ID}"
DEVOTIONAL_TITLE = f"compose-reading-plan-{RUN_ID}"
INVENTORY_TITLE = f"compose-inventory-barcode-{RUN_ID}"
INVENTORY_BARCODE = f"COMPOSE-{RUN_ID[:20]}"
ROUTINE_ORDER = ["bedtime", "morning", "anytime"]
ROUTINE_REMINDER_TIMES = {"morning": "07:15", "anytime": "10:30", "bedtime": "20:45"}
WALL_DISPLAY_SETTINGS = {
    "enabledWidgets": ["appointments", "chores", "photos"], "showClock": False,
    "showCalendar": True, "screensaverEnabled": True,
    "displayStart": "06:00", "displayEnd": "22:00",
    "quietStart": "22:00", "quietEnd": "06:00",
}
DOCUMENT_CONTENT = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c63508eb2f90f00031601b920bbd5620000000049454e44ae426082"
)
PHOTO_THUMBNAIL = bytes.fromhex("ffd8ffc0000b08000100010301110002ffd9")
SESSION_PATH = Path(os.environ.get("CI_SESSION_FILE", Path(tempfile.gettempdir()) /
                         f"household-six-{uuid.uuid5(uuid.NAMESPACE_URL, RUN_ID)}.cookies"))
CHILD_SESSION_PATH = SESSION_PATH.with_name(SESSION_PATH.name + ".child")
JAR = http.cookiejar.LWPCookieJar(SESSION_PATH)
CLIENT = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(JAR))
CHILD_JAR = http.cookiejar.LWPCookieJar(CHILD_SESSION_PATH)
CHILD_CLIENT = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CHILD_JAR))


def request_with(client, path: str, method="GET", body=None):
    data = None if body is None else json.dumps(body).encode()
    headers = {"Content-Type": "application/json"} if body is not None else {}
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    with client.open(req, timeout=8) as response:
        raw = response.read()
        return response.status, json.loads(raw) if raw else None


def request(path: str, method="GET", body=None):
    return request_with(CLIENT, path, method, body)


def upload_document(csrf: str):
    metadata = json.dumps({
        "title": DOCUMENT_TITLE, "description": "Disposable Compose persistence check",
        "category": "other", "accessScope": "adults", "originalName": "compose-check.png",
        "contentType": "image/png",
    }).encode("utf-8")
    req = urllib.request.Request(BASE + "/api/documents", data=metadata + b"\n" + DOCUMENT_CONTENT,
        headers={"Content-Type": "application/octet-stream", "X-CSRF-Token": csrf,
                 "X-Mutation-Id": str(uuid.uuid4())}, method="POST")
    with CLIENT.open(req, timeout=8) as response:
        result = json.loads(response.read())
        if response.status != 201:
            raise AssertionError("document upload failed in Compose persistence check")
        return result


def upload_photo(csrf: str):
    metadata = json.dumps({"album": "Compose family", "caption": PHOTO_CAPTION,
        "accessScope": "household", "displayAllowed": True, "originalName": "compose-family.png",
        "contentType": "image/png", "fileSize": len(DOCUMENT_CONTENT),
        "thumbnailSize": len(PHOTO_THUMBNAIL)}).encode("utf-8")
    body = metadata + b"\n" + DOCUMENT_CONTENT + PHOTO_THUMBNAIL
    req = urllib.request.Request(BASE + "/api/photos", data=body,
        headers={"Content-Type": "application/octet-stream", "X-CSRF-Token": csrf,
                 "X-Mutation-Id": str(uuid.uuid4())}, method="POST")
    with CLIENT.open(req, timeout=8) as response:
        result = json.loads(response.read())
        if response.status != 201:
            raise AssertionError("photo upload failed in Compose persistence check")
        return result


def sign_in():
    _, result = request("/api/login", "POST", {"username": USERNAME, "password": PASSWORD})
    return result["csrf"]


def create_and_complete():
    _, setup = request("/api/setup", "POST", {
        "household": f"CI {RUN_ID}", "displayName": "CI Owner",
        "username": USERNAME, "password": PASSWORD,
    })
    csrf = setup["csrf"]
    _, routine_defaults = request("/api/chores")
    if routine_defaults["routineTimes"] != {"morning": "08:00", "anytime": "09:00", "bedtime": "19:00"}:
        raise AssertionError("household routine reminder defaults were not available")
    _, wall_defaults = request("/api/dashboard/display-preferences")
    if wall_defaults["version"] != 0:
        raise AssertionError("wall display did not start with the compatible default settings")
    _, wall_settings = request("/api/dashboard/display-preferences", "PUT", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "expectedVersion": 0,
        **WALL_DISPLAY_SETTINGS,
    })
    if wall_settings["version"] != 1 or wall_settings["enabledWidgets"] != WALL_DISPLAY_SETTINGS["enabledWidgets"]:
        raise AssertionError("household wall display settings were not saved")
    _, child = request("/api/members", "POST", {
        "csrf": csrf, "displayName": "CI Child", "username": CHILD_USERNAME,
        "role": "child", "password": CHILD_PASSWORD,
    })
    _, announcement = request("/api/announcements", "POST", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "title": ANNOUNCEMENT_TITLE,
        "details": "Targeted announcement persistence check.", "pinned": True, "expiresOn": "",
        "memberIds": [child["id"]],
    })
    approval_date = datetime.now(ZoneInfo(os.environ.get("HOUSEHOLD_TIMEZONE", "America/Chicago"))).date().isoformat()
    reading_start = (datetime.now(ZoneInfo(os.environ.get("HOUSEHOLD_TIMEZONE", "America/Chicago"))).date()
                     + timedelta(days=4)).isoformat()
    _, devotional_plan = request("/api/devotional/plans", "POST", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "title": DEVOTIONAL_TITLE,
        "startOn": reading_start, "visibility": "family", "reminderTime": "08:15",
        "days": [{"scriptureReference": "Psalm 1", "content": "Disposable reminder check."}],
    })
    _, approval_chore = request("/api/chores", "POST", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "title": APPROVAL_CHORE_TITLE,
        "start": approval_date, "repeat": "once", "routine": "anytime", "points": 0,
        "approvalRequired": True, "assignees": [child["id"]], "checklist": [],
    })
    child_auth = request_with(CHILD_CLIENT, "/api/login", "POST", {
        "username": CHILD_USERNAME, "password": CHILD_PASSWORD,
    })[1]
    _, approval_occurrence = request_with(CHILD_CLIENT,
        f"/api/chores/{approval_chore['id']}/complete", "POST", {
            "csrf": child_auth["csrf"], "mutationId": str(uuid.uuid4()), "date": approval_date,
            "assignedTo": child["id"], "expectedVersion": approval_chore["version"],
            "expectedScheduleVersion": approval_chore["version"],
        })
    if approval_occurrence["status"] != "pending":
        raise AssertionError("child approval chore was not queued for adult review")
    _, item = request("/api/items", "POST", {"kind": "task", "title": TITLE, "csrf": csrf})
    _, completed = request(f"/api/items/{item['id']}/complete", "POST", {
        "csrf": csrf, "expectedVersion": item["version"], "mutationId": str(uuid.uuid4()),
    })
    today = datetime.now(ZoneInfo(os.environ.get("HOUSEHOLD_TIMEZONE", "America/Chicago"))).date().isoformat()
    _, allowance_schedule = request("/api/allowance/schedules", "POST", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "memberId": child["id"],
        "amount": "3.25", "note": ALLOWANCE_NOTE, "recurrence": "weekly", "startDate": today,
    })
    bill_due = (datetime.now(ZoneInfo(os.environ.get("HOUSEHOLD_TIMEZONE", "America/Chicago"))).date()
                + timedelta(days=10)).isoformat()
    _, budget_bill = request("/api/budget/bills", "POST", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "title": BUDGET_BILL_TITLE,
        "category": "Utilities", "amount": "42.50", "dueOn": bill_due, "frequency": "monthly",
    })
    budget_month = today[:7]
    _, budget_income = request("/api/budget/income", "POST", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "month": budget_month,
        "source": BUDGET_INCOME_SOURCE, "amount": "40.00",
    })
    _, edited_budget_income = request(f"/api/budget/income/{budget_income['id']}", "PUT", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "expectedVersion": budget_income["version"],
        "month": budget_month, "source": BUDGET_INCOME_SOURCE, "amount": "45.67",
    })
    _, budget_expense = request("/api/budget/expenses", "POST", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "date": today,
        "category": "Food", "description": BUDGET_EXPENSE_DESCRIPTION, "amount": "12.34",
    })
    _, edited_budget_expense = request(f"/api/budget/expenses/{budget_expense['id']}", "PUT", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "expectedVersion": budget_expense["version"],
        "date": today, "category": "Food", "description": BUDGET_EXPENSE_DESCRIPTION,
        "amount": "13.57",
    })
    _, archived_budget_expense = request(f"/api/budget/expenses/{budget_expense['id']}", "DELETE", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "expectedVersion": edited_budget_expense["version"],
    })
    _, habit = request("/api/habits", "POST", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "title": HABIT_TITLE,
        "frequency": "weekly", "weekdays": [datetime.fromisoformat(today).date().weekday()],
    })
    _, habit_checkin = request(f"/api/habits/{habit['id']}/check", "POST", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "expectedVersion": habit["version"], "date": today,
    })
    meal_day = (datetime.now(ZoneInfo(os.environ.get("HOUSEHOLD_TIMEZONE", "America/Chicago"))).date()
                + timedelta(days=1)).isoformat()
    _, planned_meal = request("/api/meals", "POST", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "title": MEAL_TITLE,
        "details": "Restart check", "date": meal_day, "slot": "dinner", "servings": 4, "leftover": True,
    })
    calendar_day = (datetime.now(ZoneInfo(os.environ.get("HOUSEHOLD_TIMEZONE", "America/Chicago"))).date()
                    + timedelta(days=2)).isoformat()
    _, calendar_event = request("/api/calendar", "POST", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "title": CALENDAR_TITLE,
        "start": f"{calendar_day}T11:00", "end": f"{calendar_day}T12:00",
        "assignedTo": setup["user"]["id"],
    })
    series_day = (datetime.now(ZoneInfo(os.environ.get("HOUSEHOLD_TIMEZONE", "America/Chicago"))).date()
                  + timedelta(days=4)).isoformat()
    override_day = (datetime.fromisoformat(series_day).date() + timedelta(days=7)).isoformat()
    future_day = (datetime.fromisoformat(series_day).date() + timedelta(days=14)).isoformat()
    _, calendar_series = request("/api/calendar", "POST", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "title": CALENDAR_SERIES_TITLE,
        "start": f"{series_day}T13:00", "end": f"{series_day}T14:00",
        "assignedTo": setup["user"]["id"], "timezone": os.environ.get("HOUSEHOLD_TIMEZONE", "America/Chicago"),
        "rule": "FREQ=WEEKLY;COUNT=4", "exceptions": [],
    })
    calendar_series_path = f"/api/calendar/{calendar_series['id']}"
    _, calendar_override = request(calendar_series_path, "PUT", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "expectedVersion": calendar_series["version"],
        "scope": "occurrence", "occurrenceDate": override_day, "title": CALENDAR_OVERRIDE_TITLE,
        "start": f"{override_day}T14:00", "end": f"{override_day}T15:00",
        "assignedTo": setup["user"]["id"], "timezone": os.environ.get("HOUSEHOLD_TIMEZONE", "America/Chicago"),
        "allDay": False, "repeat": "", "exceptions": [],
    })
    _, calendar_future = request(calendar_series_path, "PUT", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "expectedVersion": calendar_series["version"] + 1,
        "scope": "future", "occurrenceDate": future_day, "title": CALENDAR_FUTURE_TITLE,
        "start": f"{future_day}T16:00", "end": f"{future_day}T17:00",
        "assignedTo": setup["user"]["id"], "timezone": os.environ.get("HOUSEHOLD_TIMEZONE", "America/Chicago"),
        "allDay": False, "repeat": "", "rule": "FREQ=WEEKLY;COUNT=4", "exceptions": [override_day],
    })
    _, routine_order = request("/api/chores/routines/order", "PUT", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "expectedVersion": 1, "order": ROUTINE_ORDER,
        "reminderTimes": ROUTINE_REMINDER_TIMES,
    })
    _, recipe = request("/api/recipes", "POST", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "title": RECIPE_TITLE, "details": "Restart check",
        "servings": 2, "instructions": "Serve warm.", "tags": ["compose", "favorite"],
        "ingredients": [{"name": "Oats", "quantity": "1", "unit": "cup", "category": "Pantry"}],
    })
    _, favorite = request(f"/api/recipes/{recipe['id']}/favorite", "POST", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "expectedVersion": 1, "favorite": True,
    })
    expiry_date = (datetime.now(ZoneInfo(os.environ.get("HOUSEHOLD_TIMEZONE", "America/Chicago"))).date()
                   + timedelta(days=7)).isoformat()
    _, inventory = request("/api/inventory", "POST", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "title": INVENTORY_TITLE,
        "location": "pantry", "quantity": "1", "unit": "cans", "threshold": "1",
        "expiresOn": expiry_date, "barcode": INVENTORY_BARCODE,
    })
    _, maintenance = request("/api/maintenance", "POST", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "title": MAINTENANCE_TITLE,
        "assetTitle": "Disposable smoke test equipment", "category": "hvac",
        "dueOn": expiry_date, "frequency": "once", "intervalCount": 1,
        "assignedTo": setup["user"]["id"], "estimatedCostCents": 0,
    })
    _, vehicle = request("/api/vehicles", "POST", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "make": "Test Motors",
        "model": "Household Six", "year": 2022, "fuel": "hybrid",
        "nickname": VEHICLE_NICKNAME, "odometer": 10000, "registrationDue": expiry_date,
    })
    _, service = request("/api/vehicles/services", "POST", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "vehicleId": vehicle["id"],
        "serviceType": "Oil change", "performedOn": today, "odometer": 10000,
        "dueOn": expiry_date, "dueOdometer": 15000, "costCents": 0,
    })
    _, chore = request("/api/chores", "POST", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "title": CHORE_TITLE,
        "start": today, "repeat": "once", "routine": "anytime", "points": 0,
        "approvalRequired": False, "checklist": ["Check restart coverage", "Keep the checklist"],
    })
    _, board = request(f"/api/chores?date={today}")
    occurrence = next((entry for entry in board["scheduled"] if entry["title"] == CHORE_TITLE), None)
    if not occurrence or len(occurrence["checklist"]) != 2:
        raise AssertionError("chore checklist was not saved before restart")
    for step in occurrence["checklist"]:
        _, checked = request(f"/api/chores/{chore['id']}/steps/toggle", "POST", {
            "csrf": csrf, "mutationId": str(uuid.uuid4()), "date": today, "assignedTo": None,
            "stepId": step["id"], "checked": True, "expectedVersion": step["version"],
            "expectedScheduleVersion": chore["version"],
        })
        if not checked["checked"]:
            raise AssertionError("chore checklist step was not checked")
    _, chore_completed = request(f"/api/chores/{chore['id']}/complete", "POST", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "date": today,
        "assignedTo": None, "expectedVersion": chore["version"],
        "expectedScheduleVersion": chore["version"],
    })
    _, reminder = request("/api/reminders", "POST", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "title": REMINDER_TITLE,
        "category": "announcement", "dueAt": (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),
        "memberIds": [setup["user"]["id"]], "recurrence": "once", "interval": 1,
    })
    document = upload_document(csrf)
    photo = upload_photo(csrf)
    photo_preferences = request("/api/photos/preferences", "PUT", {
        "csrf": csrf, "mutationId": str(uuid.uuid4()), "expectedVersion": 0,
        "intervalSeconds": 20, "playbackOrder": "random",
    })[1]
    os.umask(0o077)
    JAR.save(ignore_discard=True)
    if completed["completed"] != 1:
        raise AssertionError("task completion was not persisted")
    if document["title"] != DOCUMENT_TITLE:
        raise AssertionError("document metadata was not saved")
    if photo["caption"] != PHOTO_CAPTION or photo_preferences["playbackOrder"] != "random":
        raise AssertionError("family photo or slideshow settings were not saved")
    if reminder["title"] != REMINDER_TITLE:
        raise AssertionError("reminder was not saved")
    if chore_completed["status"] != "approved":
        raise AssertionError("checklist chore did not complete")
    if not habit_checkin["checked"] or habit_checkin["frequency"] != "weekly":
        raise AssertionError("weekly habit check-in was not saved")
    if planned_meal["title"] != MEAL_TITLE or not planned_meal["leftover"]:
        raise AssertionError("planned meal was not saved")
    if calendar_event["title"] != CALENDAR_TITLE:
        raise AssertionError("calendar event was not saved")
    if (calendar_override["sourceSeriesId"] != calendar_series["id"]
            or calendar_override["sourceOccurrenceDate"] != override_day
            or calendar_future["id"] == calendar_series["id"]
            or calendar_future["rule"] != "FREQ=WEEKLY;COUNT=2"):
        raise AssertionError("calendar occurrence override or future series split was not saved")
    if (routine_order["routineOrder"] != ROUTINE_ORDER or routine_order["routineOrderVersion"] != 2
            or routine_order["routineTimes"] != ROUTINE_REMINDER_TIMES):
        raise AssertionError("chore routine settings were not saved")
    if not favorite["favorite"] or favorite["tags"] != ["compose", "favorite"]:
        raise AssertionError("recipe tags or favorite state was not saved")
    if announcement["targetedMemberIds"] != [child["id"]]:
        raise AssertionError("targeted announcement audience was not saved")
    if devotional_plan["title"] != DEVOTIONAL_TITLE or devotional_plan["reminderTime"] != "08:15":
        raise AssertionError("family reading plan or its reminder was not saved")
    if approval_chore["title"] != APPROVAL_CHORE_TITLE:
        raise AssertionError("approval chore schedule was not saved")
    if inventory["barcode"] != INVENTORY_BARCODE:
        raise AssertionError("inventory barcode was not saved")
    if not inventory["low"]:
        raise AssertionError("inventory low-stock state was not saved")
    if maintenance["title"] != MAINTENANCE_TITLE or vehicle["nickname"] != VEHICLE_NICKNAME:
        raise AssertionError("maintenance or vehicle profile was not saved")
    if service["serviceType"] != "Oil change":
        raise AssertionError("vehicle service schedule was not saved")
    if allowance_schedule["amountCents"] != 325 or allowance_schedule["nextDue"] != today:
        raise AssertionError("scheduled allowance credit was not saved")
    if (budget_bill["title"] != BUDGET_BILL_TITLE
            or edited_budget_income["version"] != 2 or edited_budget_income["amountCents"] != 4567
            or archived_budget_expense["active"] or archived_budget_expense["version"] != 3):
        raise AssertionError("budget bill or versioned income/expense operations were not saved")
    print(f"Created disposable planner records, scheduled allowance, budget obligation, low-stock inventory item, maintenance and vehicle schedules, document and reminder: {TITLE}")


def verify_persisted():
    JAR.load(ignore_discard=True)
    _, me = request("/api/me")
    if not me["user"] or me["user"]["username"] != USERNAME or not me["csrf"]:
        raise AssertionError("authenticated session did not survive restart")
    stream_request = urllib.request.Request(BASE + "/api/events", headers={"Last-Event-ID": "0"})
    with CLIENT.open(stream_request, timeout=8) as stream:
        if stream.readline() != b"retry: 3000\n" or stream.readline() != b"\n":
            raise AssertionError("SSE did not start after restart")
        revision_line = stream.readline()
        if not revision_line.startswith(b"id: ") or stream.readline() != b"event: household-change\n":
            raise AssertionError("stale SSE client did not receive a revision replay")
        replay = json.loads(stream.readline()[6:])
        if replay.get("kind") != "sync" or int(revision_line[4:]) != replay.get("revision"):
            raise AssertionError("persisted household revision did not survive restart")
        if stream.readline() != b"\n":
            raise AssertionError("SSE revision replay was incomplete")
    _, wall_settings = request("/api/dashboard/display-preferences")
    if wall_settings != {**WALL_DISPLAY_SETTINGS, "version": 1}:
        raise AssertionError("household wall display settings did not survive restart")
    _, photo_display = request("/api/photos/display")
    stored_photo = next((entry for entry in photo_display["photos"] if entry["caption"] == PHOTO_CAPTION), None)
    if not stored_photo or photo_display["preferences"] != {"intervalSeconds": 20, "playbackOrder": "random", "version": 1}:
        raise AssertionError("display-approved photo or slideshow settings did not survive restart")
    with CLIENT.open(BASE + stored_photo["imageUrl"], timeout=8) as response:
        if response.read() != DOCUMENT_CONTENT:
            raise AssertionError("photo file did not survive container restart")
    with CLIENT.open(BASE + stored_photo["thumbnailUrl"], timeout=8) as response:
        if response.read() != PHOTO_THUMBNAIL:
            raise AssertionError("photo thumbnail did not survive container restart")
    deadline = time.monotonic() + 12
    allowance_state = None
    credits = []
    while time.monotonic() < deadline:
        _, allowance_state = request("/api/allowance")
        credits = [entry for entry in allowance_state["entries"] if entry["note"] == ALLOWANCE_NOTE]
        if credits:
            break
        time.sleep(.25)
    if len(credits) != 1 or credits[0]["amount_cents"] != 325:
        raise AssertionError("scheduled allowance did not post exactly one credit after restart")
    expected_next_date = (datetime.now(ZoneInfo(os.environ.get("HOUSEHOLD_TIMEZONE", "America/Chicago"))).date()
                          + timedelta(days=7)).isoformat()
    schedule = next((item for item in allowance_state["schedules"] if item["note"] == ALLOWANCE_NOTE), None)
    if not schedule or schedule["nextDue"] != expected_next_date:
        raise AssertionError("scheduled allowance did not advance its date after restart")
    budget_month = datetime.now(ZoneInfo(os.environ.get("HOUSEHOLD_TIMEZONE", "America/Chicago"))).date().strftime("%Y-%m")
    _, budget_state = request(f"/api/budget?month={budget_month}")
    if not any(item["title"] == BUDGET_BILL_TITLE and item["amountCents"] == 4250
               for item in budget_state["bills"]):
        raise AssertionError("budget obligation did not survive the container restart")
    persisted_income = next((item for item in budget_state["income"] if item["source"] == BUDGET_INCOME_SOURCE), None)
    if (not persisted_income or persisted_income["version"] != 2 or persisted_income["amountCents"] != 4567
            or budget_state["summary"]["incomeCents"] != 4567):
        raise AssertionError("corrected income did not survive the container restart")
    if (any(item["description"] == BUDGET_EXPENSE_DESCRIPTION for item in budget_state["expenses"])
            or budget_state["summary"]["expenseCents"] != 0):
        raise AssertionError("soft-archived expense returned to the active list after restart")
    _, devotional_state = request("/api/devotional")
    devotional_plan = next((item for item in devotional_state["plans"] if item["title"] == DEVOTIONAL_TITLE), None)
    if not devotional_plan or devotional_plan["reminderTime"] != "08:15":
        raise AssertionError("family reading plan reminder did not survive the container restart")
    calendar_today = datetime.now(ZoneInfo(os.environ.get("HOUSEHOLD_TIMEZONE", "America/Chicago"))).date()
    series_start = (calendar_today + timedelta(days=4)).isoformat()
    series_end = (calendar_today + timedelta(days=40)).isoformat()
    override_day = (calendar_today + timedelta(days=11)).isoformat()
    future_day = (calendar_today + timedelta(days=18)).isoformat()
    _, calendar_state = request(f"/api/calendar?from={series_start}&to={series_end}")
    calendar_override = next((entry for entry in calendar_state["events"]
                              if entry["title"] == CALENDAR_OVERRIDE_TITLE), None)
    calendar_future = [entry for entry in calendar_state["events"] if entry["title"] == CALENDAR_FUTURE_TITLE]
    if (not calendar_override or calendar_override["sourceOccurrenceDate"] != override_day
            or len(calendar_future) != 2
            or any(entry["occurrenceStart"][:10] < future_day for entry in calendar_future)):
        raise AssertionError("calendar occurrence override or split series did not survive restart")
    _, response = request("/api/items?kind=task")
    found = next((item for item in response["items"] if item["title"] == TITLE), None)
    if not found or found["completed"] != 1:
        raise AssertionError("task was not preserved after container restart")
    chore_day = datetime.now(ZoneInfo(os.environ.get("HOUSEHOLD_TIMEZONE", "America/Chicago"))).date().isoformat()
    _, board = request(f"/api/chores?date={chore_day}")
    if (board["routineOrder"] != ROUTINE_ORDER or board["routineOrderVersion"] != 2
            or board["routineTimes"] != ROUTINE_REMINDER_TIMES):
        raise AssertionError("chore routine settings were not preserved after restart")
    chore = next((entry for entry in board["scheduled"] if entry["title"] == CHORE_TITLE), None)
    if (not chore or chore["status"] != "approved"
            or [step["title"] for step in chore["checklist"]] != ["Check restart coverage", "Keep the checklist"]
            or not all(step["checked"] for step in chore["checklist"])):
        raise AssertionError("completed checklist chore was not preserved after restart")
    _, documents = request("/api/documents")
    stored = next((document for document in documents["documents"] if document["title"] == DOCUMENT_TITLE), None)
    if not stored:
        raise AssertionError("document metadata was not preserved after container restart")
    with CLIENT.open(BASE + stored["downloadUrl"], timeout=8) as response:
        if response.read() != DOCUMENT_CONTENT:
            raise AssertionError("document file did not survive container restart")
    deadline = time.monotonic() + 12
    delivered = None
    while time.monotonic() < deadline:
        _, inbox = request("/api/notifications")
        delivered = next((item for item in inbox["notifications"] if item["title"] == REMINDER_TITLE), None)
        if delivered:
            break
        time.sleep(.25)
    if not delivered:
        raise AssertionError("due reminder was not delivered after the container restart")
    _, habits = request("/api/habits")
    habit = next((entry for entry in habits["habits"] if entry["title"] == HABIT_TITLE), None)
    if not habit or habit["frequency"] != "weekly" or not habit["checked"] or habit["streak"] != 1:
        raise AssertionError("weekly habit schedule/check-in did not survive container restart")
    _, recipes = request("/api/recipes?q=OATS&tag=compose")
    recipe = next((entry for entry in recipes["recipes"] if entry["title"] == RECIPE_TITLE), None)
    if not recipe or recipe["tags"] != ["compose", "favorite"] or not recipe["favorite"]:
        raise AssertionError("tagged recipe favorite/search did not survive container restart")
    _, members = request("/api/members")
    child = next((member for member in members["members"] if member["display_name"] == "CI Child"), None)
    _, announcements = request("/api/announcements")
    targeted = next((item for item in announcements["items"] if item["title"] == ANNOUNCEMENT_TITLE), None)
    if not child or not targeted or targeted["targetedMemberIds"] != [child["id"]]:
        raise AssertionError("targeted announcement audience did not survive container restart")
    _, stock = request("/api/inventory")
    inventory = next((item for item in stock["items"] if item["title"] == INVENTORY_TITLE), None)
    if not inventory or inventory["barcode"] != INVENTORY_BARCODE:
        raise AssertionError("inventory barcode did not survive container restart")
    if not inventory["low"]:
        raise AssertionError("inventory stock level did not survive container restart")
    _, maintenance_state = request("/api/maintenance")
    if not any(schedule["title"] == MAINTENANCE_TITLE for schedule in maintenance_state["schedules"]):
        raise AssertionError("maintenance schedule did not survive container restart")
    _, vehicle_state = request("/api/vehicles")
    vehicle = next((item for item in vehicle_state["vehicles"] if item["nickname"] == VEHICLE_NICKNAME), None)
    if not vehicle or not any(service["vehicleId"] == vehicle["id"] and service["serviceType"] == "Oil change"
                              for service in vehicle_state["services"]):
        raise AssertionError("vehicle profile or service history did not survive container restart")
    _, reminder_state = request("/api/notifications")
    calendar_reminder = next((reminder for reminder in reminder_state["reminders"]
                              if reminder["category"] == "calendar"
                              and reminder["title"] == f"Upcoming event: {CALENDAR_TITLE}"), None)
    if not calendar_reminder or calendar_reminder["memberIds"] != [me["user"]["id"]]:
        raise AssertionError("household-local calendar reminder did not survive restart with adult-only scope")
    bill_reminder = next((reminder for reminder in reminder_state["reminders"]
                          if reminder["category"] == "budget.obligation"
                          and reminder["title"] == f"Bill due: {BUDGET_BILL_TITLE}"), None)
    if not bill_reminder or bill_reminder["memberIds"] != [me["user"]["id"]]:
        raise AssertionError("budget obligation reminder did not survive restart with adult-only scope")
    devotional_reminder = next((reminder for reminder in reminder_state["reminders"]
                                if reminder["category"] == "devotional"
                                and reminder["title"] == "Family reading time"), None)
    if not devotional_reminder or set(devotional_reminder["memberIds"]) != {me["user"]["id"], child["id"]}:
        raise AssertionError("family reading reminder did not persist with its member scope")
    expiry_reminder = next((reminder for reminder in reminder_state["reminders"]
                            if reminder["category"] == "inventory.expiration"
                            and reminder["title"] == f"Inventory expires today: {INVENTORY_TITLE}"), None)
    if not expiry_reminder:
        raise AssertionError("inventory expiration job did not survive container restart")
    property_reminders = [
        ("maintenance", f"Home maintenance due: {MAINTENANCE_TITLE}"),
        ("vehicle", f"Registration renewal: {VEHICLE_NICKNAME}"),
        ("vehicle", f"Service due: {VEHICLE_NICKNAME}: Oil change"),
    ]
    for category, title in property_reminders:
        reminder = next((item for item in reminder_state["reminders"]
                         if item["category"] == category and item["title"] == title), None)
        if not reminder or reminder["memberIds"] != [me["user"]["id"]]:
            raise AssertionError("adult maintenance/vehicle reminder did not survive restart with adult-only scope")
    deadline = time.monotonic() + 12
    low_stock_notice = None
    while time.monotonic() < deadline:
        _, inbox = request("/api/notifications")
        low_stock_notice = next((item for item in inbox["notifications"]
                                 if item["category"] == "inventory.low_stock"
                                 and item["title"] == f"Low stock: {INVENTORY_TITLE}"), None)
        if low_stock_notice:
            break
        time.sleep(.25)
    if not low_stock_notice:
        raise AssertionError("inventory low-stock job was not delivered after restart")
    request_with(CHILD_CLIENT, "/api/login", "POST", {
        "username": CHILD_USERNAME, "password": CHILD_PASSWORD,
    })
    _, child_reminder_state = request_with(CHILD_CLIENT, "/api/notifications")
    if any(item["category"] == "budget.obligation" for item in child_reminder_state["reminders"]):
        raise AssertionError("budget obligation reminder leaked into the child reminder list")
    _, child_devotional_state = request_with(CHILD_CLIENT, "/api/devotional")
    child_plan = next((item for item in child_devotional_state["plans"] if item["title"] == DEVOTIONAL_TITLE), None)
    if not child_plan or child_plan["reminderTime"] != "08:15":
        raise AssertionError("child could not read the shared devotional reminder setting")
    deadline = time.monotonic() + 12
    announcement_notice = None
    while time.monotonic() < deadline:
        _, child_inbox = request_with(CHILD_CLIENT, "/api/notifications")
        announcement_notice = next((item for item in child_inbox["notifications"]
                                    if item["category"] == "announcement"
                                    and item["title"] == "New family announcement"), None)
        if announcement_notice:
            break
        time.sleep(.25)
    if (not announcement_notice
            or "Targeted announcement persistence check." in announcement_notice["body"]):
        raise AssertionError("targeted announcement did not deliver a generic in-app notification to its member")
    deadline = time.monotonic() + 12
    approval_notice = None
    while time.monotonic() < deadline:
        _, adult_inbox = request("/api/notifications")
        approval_notice = next((item for item in adult_inbox["notifications"]
                                if item["category"] == "reward.approval"
                                and item["title"] == f"Chore approval needed: {APPROVAL_CHORE_TITLE}"), None)
        if approval_notice:
            break
        time.sleep(.25)
    if not approval_notice:
        raise AssertionError("pending chore approval did not notify an adult after restart")
    if not any(item["title"] == f"Meal planned: {MEAL_TITLE}" for item in adult_inbox["reminders"]):
        raise AssertionError("planned meal reminder did not persist across restart")
    meal_day = (datetime.now(ZoneInfo(os.environ.get("HOUSEHOLD_TIMEZONE", "America/Chicago"))).date()
                + timedelta(days=1)).isoformat()
    _, meal_plan = request(f"/api/meals?date={meal_day}")
    persisted_meal = next((item for item in meal_plan["meals"] if item["title"] == MEAL_TITLE), None)
    if not persisted_meal or not persisted_meal["leftover"]:
        raise AssertionError("leftover meal state did not survive restart")
    if not sign_in():
        raise AssertionError("the stored password did not authenticate after restart")
    SESSION_PATH.unlink(missing_ok=True)
    CHILD_SESSION_PATH.unlink(missing_ok=True)
    print(f"Verified authenticated task, exact-once allowance credit, budget bill, edited income, archived expense and adult-only bill reminder, family devotional reminder, shared wall display and photo settings, private photo and thumbnail, checklist and approval chores, weekly habit, meal and calendar reminders, tagged favorite recipe, targeted announcement and adult notifications, inventory barcode, reminders and document after restart: {TITLE}")


if __name__ == "__main__":
    if sys.argv[1:] == ["create"]:
        create_and_complete()
    elif sys.argv[1:] == ["verify"]:
        verify_persisted()
    else:
        raise SystemExit("usage: compose_smoke.py create|verify")
