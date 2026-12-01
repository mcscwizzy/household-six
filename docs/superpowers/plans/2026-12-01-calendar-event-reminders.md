# Calendar Event Reminders Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Schedule persistent in-app reminders for the next valid calendar event occurrence and advance recurring event reminders safely.

**Architecture:** Reconcile one source-linked SQLite reminder per calendar event whenever an event is created, edited, imported, or deleted. Timed events notify 15 minutes before their start; all-day events notify at 9 a.m. in the household timezone. After delivery, find the next occurrence through the existing recurrence and exception logic, preserving the event's timezone and household scope.

**Tech Stack:** FastAPI service modules, SQLite/WAL, SQLAlchemy, `zoneinfo`, existing `dateutil` recurrence logic, `unittest`.

**Spec:** `docs/FEATURE_PARITY.md`, persistent reminders and complete calendar functionality.

## Global Constraints

- Keep calendar event reads and writes household scoped.
- Preserve the current Python + FastAPI/Uvicorn + SQLite/WAL architecture.
- Keep scheduled jobs durable, bounded, deduplicated, and private to active non-display members.
- Use existing recurrence exceptions and timezone rules.
- External notification delivery remains disabled.

## Review Focus

- An assigned event must notify only that active household member; an unassigned event must omit display and disabled profiles.
- Editing, importing, or deleting an event must reconcile or cancel its source job.
- A recurring occurrence excluded by an exception must not notify, and a later occurrence must retain its local wall time across DST.
- Late scheduler execution must skip expired timed occurrences and advance beyond the occurrence already handled without duplicating it.
- Identical event IDs in another household must never affect the source job.

### Task 1: Event Reminder Reconciliation

**Files:**
- Modify: `app/calendar_service.py`
- Modify: `app/notifications.py`
- Create: `tests/test_calendar_reminders.py`
- Test: `tests/test_runtime.py` calendar regression suite

**Interfaces:**
- `calendar_service.sync_event_reminder(connection, actor, event_id, *, now=None, after_start=None)` loads only a live event in the actor's household and reconciles its next occurrence.
- Calendar source keys use `calendar.event:<event_id>`; source signatures identify the exact occurrence start.
- `notifications.process_due` advances event source jobs through `sync_event_reminder` after delivery.

- [x] **Step 1: Write failing tests** for recipient scoping, create/update/delete/import reconciliation, recurring exception skips, DST wall-time preservation, and late occurrence advancement.
- [x] **Step 2: Run the new tests** and confirm failures are caused by missing calendar source reminders.
- [x] **Step 3: Implement event source reconciliation** in the existing calendar transaction paths and add a scheduler branch that advances strictly after the delivered event start.
- [x] **Step 4: Run focused and full Python suites** with `PYTHONPATH=/tmp/household-six-test-site HOUSEHOLD_SIX_LIVE=1 .venv/bin/python -m unittest discover -s tests -v`; also run `python3 -m compileall -q app tests scripts`.
- [x] **Step 5: Commit** the verified event reminder change.
