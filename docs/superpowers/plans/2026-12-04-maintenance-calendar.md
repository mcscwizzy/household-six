# Property Maintenance Calendar Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add read-only maintenance due-date entries to the household Family calendar without mirroring or changing stored schedules.

**Architecture:** Derive one synthetic all-day entry for each active schedule's current due date in the existing calendar service. The `/api/calendar` route opts in; dashboard, assistant and MCP service calls retain their default calendar-only behavior. Calendar entries remain read-only and source-owned by property care.

**Tech Stack:** Python, FastAPI, SQLAlchemy/SQLite, modular JavaScript, unittest, Node view tests.

**Spec:** [2026-12-04-maintenance-calendar-design.md](../specs/2026-12-04-maintenance-calendar-design.md)

## Global Constraints

- Keep household records local and use existing Python/FastAPI/SQLite services.
- Every maintenance query must bind the authenticated `household_id`.
- Do not duplicate schedules into `items` or `calendar_events`; do not add a migration.
- Do not expose costs, notes, location or instructions in calendar responses.
- Keep calendar-internal dashboard, Six and MCP reads unchanged unless explicitly opted in.
- Preserve the current adult-only maintenance mutation permissions and existing source-linked reminders.

## Review Focus

- A foreign household's schedule must never appear in calendar results; live HTTP test in Task 1.
- A custom calendar filter must not show the Family maintenance overlay; service test in Task 1.
- A member filter must include only schedules assigned to that member; service test in Task 1.
- Maintenance must not become editable/exported calendar data or reveal private metadata; service and HTTP tests in Task 1.
- Dashboard and other internal calendar consumers must not receive the overlay by default; regression test in Task 1.

---

### Task 1: Specify the overlay behavior with failing tests

**Files:**
- Modify: `tests/test_calendar_reminders.py`
- Modify: `tests/test_runtime.py`
- Modify: `tests/test_calendar_view.mjs`

- [x] Add a service regression that creates a recurring maintenance schedule and confirms `/api`-opted calendar loading returns exactly its current due date as an all-day read-only `maintenance` event in Family; default service loading remains unchanged.
- [x] Extend the test to cover outside-range, wrong-calendar, wrong-assignee and foreign-household cases, plus prove no persisted calendar item or exported ICS event is created.
- [x] Add a live HTTP regression for same-household visibility, child/calendar read role, cross-household isolation and omission of cost, notes and instructions.
- [x] Add a JavaScript view assertion that the maintenance category is visible and `readOnly` entries have no calendar edit control.
- [x] Run the focused tests. The live HTTP and calendar view assertions first failed before application changes; service/HTTP/view tests now pass.

### Task 2: Implement the derived service result and endpoint opt-in

**Files:**
- Modify: `app/calendar_service.py`
- Modify: `app/server.py`
- Test: `tests/test_calendar_reminders.py`, `tests/test_runtime.py`

- [x] Add `include_maintenance: bool = False` to `calendar_service.load`; when enabled and the requested calendar is absent or the household's default Family calendar, query active/unarchived schedules using the user's household and optional assigned-member filter.
- [x] Convert due dates inside the requested half-open date range into bounded all-day read-only event payloads; include only title, assigned member display name/color, maintenance category, default calendar id/name/color and source metadata needed for display.
- [x] Pass `include_maintenance=True` from authenticated `/api/calendar`; keep internal callers at the default.
- [x] Add `maintenance` to server category validation and the JavaScript calendar category label.
- [x] Run the focused service, HTTP and view tests and confirm they pass.

### Task 3: Verify application integration

**Files:**
- Test: `tests/test_runtime.py`, `tests/test_calendar_reminders.py`, `tests/test_calendar_view.mjs`

- [x] Confirm authenticated calendar results include the overlay while dashboard, Six, MCP and ICS export remain free of synthetic entries.
- [x] Confirm household boundary, custom calendar and assigned-member filtering and response minimization.
- [x] Run the live-enabled full unittest suite and `npm run test:views`; all tests passed.

### Task 4: Reconcile requirement evidence

**Files:**
- Modify: `docs/REQUIREMENTS.md`
- Modify: `docs/FEATURE_PARITY.md`
- Modify: `docs/KNOWN_LIMITATIONS.md`
- Modify: `CHANGELOG.md`

- [x] Update calendar requirements to describe current opt-in bidirectional CalDAV, iCloud via CalDAV app-specific password (without iCloud OAuth), and the maintenance due-date overlay.
- [x] Record that maintenance entries are derived/read-only, source reminders remain separate, and vehicles are not included by this feature.
- [x] Run the live-enabled unittest suite, `compileall`, `npm run test:views`, `git diff --check` and `docker-compose config -q`; Chromium/WebKit E2E also passed.
- [x] Commit implementation and documentation, push the authorized continuation branch, and verify successful push/PR CI (#430/#431; 475 tests each, 64 browser screenshots each). The follow-up WebKit retry-queue wait fix is committed as `dfbe265` and passes locally and in both CI browser jobs.
