# Manual Reminder Editing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use `superpowers:executing-plans` to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add versioned editing for user-created reminders with role checks and a small edit flow in the existing notification screen.

**Architecture:** Extend `app.notifications` with an in-place update service for active rows whose `source_key` is null. Route it through the existing authenticated write API, and let the existing notifications module render and submit the edit form. Source-linked jobs remain controlled by their source records.

**Tech Stack:** FastAPI, SQLite/WAL, SQLAlchemy, vanilla JavaScript, unittest, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-02-manual-reminder-editing-design.md`

## Global Constraints

- All reads and writes include authenticated household scoping.
- Role checks, expected versions, and idempotency are enforced server-side.
- Source-linked reminders remain synchronized by their existing domain services.
- Use integer-bounded recurrence values and the existing public validation messages.
- Keep external delivery disabled and the single-Uvicorn-process model.

## Review Focus

- A child cannot retarget a personal reminder or edit another member's reminder; test self-only recipients and cross-member denial.
- An adult cannot use the endpoint to modify source-linked reminders; test a generated source row.
- A stale edit cannot overwrite another edit; test the expected-version conflict and unchanged database row.
- Replayed mutation IDs cannot apply different edit data; test receipt replay and conflicting reuse.
- Disabled, display, or foreign-household recipients cannot be added; test selection validation.

---

### Task 1: Reminder update service

**Files:**
- Modify: `app/notifications.py`
- Test: `tests/test_notifications.py`

**Interfaces:**
- Consumes: `create_reminder`, `Mutation`, `expected_version`, `_serialize_reminder`.
- Produces: `update_reminder(database, actor, reminder_id, data) -> dict` returning the saved serialized reminder.

- [x] Write service tests for a full schedule edit, replay, stale version, personal-child scope, foreign household, and generated-source rejection.
- [x] Run `python3 -m unittest discover -s tests -p test_notifications.py -v`; confirm failures are due to the missing update behavior.
- [x] Implement input validation, household-scoped selection, manual-source restriction, authorization, versioned mutation receipt, and in-place update; reset bounded retry fields.
- [x] Rerun the focused notification tests and confirm each new behavior passes.

### Task 2: Authenticated API route

**Files:**
- Modify: `app/server.py`
- Test: `tests/test_runtime.py`

**Interfaces:**
- Consumes: `notifications.update_reminder` and the existing `write_api` origin, session, CSRF, and error handling.
- Produces: `PUT /api/reminders/{reminder_id}` with the existing serialized reminder response.

- [x] Add live HTTP assertions for adult edit success, child self-only authorization, source-linked denial, stale versions, and CSRF rejection.
- [x] Run the focused live runtime checks and verify the new test fails because the route is absent.
- [x] Register the PUT route and dispatch to the update service, stripping CSRF from the mutation fingerprint input as the other reminder route does.
- [x] Rerun the focused live runtime checks against a disposable database.

### Task 3: Notification screen edit flow

**Files:**
- Modify: `app/notifications.py`, `app/static/notifications.js`, `app/static/app.js`
- Test: `tests/e2e/core.mjs`

**Interfaces:**
- Consumes: `notificationsView(data, role, members, memberId)`, serialized reminder `editable` metadata, and `PUT /api/reminders/{id}`.
- Produces: An edit action only for active manual reminders the actor may manage, with fields initialized from the current reminder and save/cancel behavior.

- [x] Extend the browser scenario to edit a manual reminder, confirm its saved title/time, and verify a generated reminder has no edit control.
- [x] Implement a versioned form and submit handler; children submit only their own member ID for both create and edit. Keep cancel flows working.
- [x] Run the browser scenario in Chromium and WebKit.

### Task 4: Acceptance and record

**Files:**
- Modify: `docs/FEATURE_PARITY.md`, `docs/KNOWN_LIMITATIONS.md`, `docs/TESTING.md`, `IMPLEMENTATION_STATUS.md`, `CHANGELOG.md`, `AGENTS.md`

- [x] Update reminder-editing status and report only executed checks.
- [x] Run `python3 -m unittest discover -s tests -v`, `python3 -m compileall -q app tests scripts`, `npm run test:e2e`, JavaScript syntax checks, and `git diff --check`.
- [x] Commit the tested reminder-editing work locally; do not push, merge, or deploy.

### Task 5: Formal-review remediation

**Files:**
- Modify: `app/notifications.py`, `app/static/app.js`, `app/static/notifications.js`
- Test: `tests/test_notifications.py`, `tests/test_notifications_view.mjs`, `tests/e2e/core.mjs`
- Update: release status and reminder documentation

- [x] Require explicit recipients on edits, reject audience widening for child-created reminders, and hide child-owned reminder rows if stored recipients violate self-only scope.
- [x] Check mutation receipt replay before active-state rejection so a delivered or cancelled successful update can safely retry.
- [x] Preserve dirty edit forms during SSE refreshes, clear draft state after successful saves, and preserve the exact original instant when a local date-time input is unchanged.
- [x] Add tests for omitted/null recipients, child visibility, delivered/cancelled replay, display/disabled recipients, timestamp precision and SSE draft retention.
- [x] Run the complete Python and Chromium/WebKit suites, compileall, JavaScript checks and diff validation; commit locally without push, merge or deploy.
