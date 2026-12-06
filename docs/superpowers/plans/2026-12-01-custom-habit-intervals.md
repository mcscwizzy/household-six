# Custom habit intervals Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add anchored every-N-day habit schedules without changing daily or weekday schedules.

**Architecture:** Add nullable start dates and an interval column through migration 030. Extend the existing habit service and SQLite reminder interval support; add a small selector and date/interval form to the current JavaScript UI.

**Tech Stack:** Python, FastAPI domain services, SQLite/Alembic, modular JavaScript, unittest, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-01-custom-habit-intervals.md`

## Global Constraints

- Preserve existing daily and weekday behavior and records.
- Accept custom intervals from 2 through 52 days, anchored to a household-local date.
- Keep every read/write household-scoped and preserve version/idempotency behavior.
- Reuse the durable reminder table and scheduler; add no external service.

## Review Focus

- Missed due days must not shift the anchor: test several interval boundaries.
- Streaks must count schedule occurrences and break on a missed occurrence: test consecutive and skipped cycles.
- Edits must update the same source job and archive must cancel it: test job source keys and state.
- Invalid date and interval inputs must leave no mutation: test bounds and malformed date.
- Existing daily/weekday records and alpha data must remain valid: retain their current tests and migration regression.

### Task 1: Interval habit schedule

**Files:** create `app/db_migrations/versions/030_custom_habit_intervals.py`; modify `app/habits.py`, `app/static/members-life.js`, `app/static/app.js`, `tests/test_habits.py`, `tests/test_service.py`, `tests/e2e/core.mjs`, `README.md`, `docs/USER_GUIDE.md`, `docs/DATABASE.md`, `docs/UPGRADES.md`, `docs/SYNOLOGY_DEPLOYMENT.md`, `docs/FEATURE_PARITY.md`, `docs/KNOWN_LIMITATIONS.md`, `docs/TESTING.md`, `IMPLEMENTATION_STATUS.md`, `AGENTS.md` and `CHANGELOG.md`.

- [x] Add failing service tests for interval dates, check-ins, streaks, reminders, invalid input, and schema 30 migration.
- [x] Run focused tests and verify they fail because interval schedules are unsupported.
- [x] Add migration 030 and service logic using the existing recurring reminder interval.
- [x] Add interval controls, visibility and serialization to the existing habit UI.
- [x] Verify focused tests and Chromium/WebKit flows, then run the full unittest, compile and browser suites.
- [x] Reconcile docs, review the diff and commit the feature.

## Execution evidence

- RED: interval service test failed with the expected unsupported-frequency assertion; alpha-shaped migration test failed because schema 30 was missing.
- GREEN: all 12 habit tests passed, including four interval tests; alpha migration preservation passed through schema 30.
- Full suite: 140 tests, 137 passed and 3 expected skips; live HTTP cases ran with the existing disposable inline callback shim.
- Browser suite: Chromium and WebKit passed, including interval creation and due-date check-in; 42 screenshots retained under `artifacts/e2e`.
- Compose v1.29.2: schema 30 started and synthetic household data survived restart; the `interval_days` and `start_date` columns were present; disposable volumes were removed.
- Static checks: Python compileall, JavaScript syntax checks and `git diff --check` passed.
- Review: no independent reviewer was dispatched because this execution is constrained against subagent creation; the final source diff and service, migration, browser, full-suite and Compose outputs were inspected locally.
