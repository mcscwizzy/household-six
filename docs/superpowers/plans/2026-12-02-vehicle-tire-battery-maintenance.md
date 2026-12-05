# Vehicle Tire and Battery Maintenance Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans or superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add dedicated adult tire and battery maintenance actions that reuse household-scoped vehicle service records and reminders.

**Architecture:** Keep the current SQLite `vehicle_services` model and API. Add UI actions that open its existing editable form with a service label, and rely on user-entered due dates or odometer intervals.

**Tech Stack:** FastAPI, SQLAlchemy, SQLite/WAL, modular JavaScript, Node assertions and Playwright.

**Spec:** `docs/superpowers/specs/2026-12-02-vehicle-tire-battery-maintenance.md`

## Global Constraints

- Keep the approved Python + FastAPI/Uvicorn + SQLite/WAL architecture.
- All service writes remain adult-only, household-scoped, versioned and idempotent through the existing domain service.
- Do not guess service intervals, add external vehicle APIs or add a database migration.
- Opening a quick action must not persist a service until the form is explicitly saved.

## Review Focus

- Child/display users must not see or invoke the adult maintenance controls; cover role visibility in the view test and existing server denial tests.
- Opening each quick action must not create a record or reminder; assert the form is editable and persistence occurs only on submit.
- Date and mileage reminders must remain distinct per service type; verify a battery date reminder and a tire odometer reminder in service tests.
- User-entered costs must continue to use exact cents; exercise cost in the battery record test.
- Tire and battery forms must fit the existing responsive vehicle view; run the Chromium/WebKit journey at the seven existing widths.

## Task 1: Add red view and service regressions

**Files:** `tests/test_property_care_view.mjs`, `tests/test_property_care.py`, `package.json`

- [x] Add assertions for adult tire and battery quick actions, hidden controls for non-adults, and prefilled editable service labels with no default due interval.
- [x] Add a battery service test that checks the saved date interval, exact-cent cost and adult-only reminder; add a tire mileage reminder assertion to the existing service test.
- [x] Add the view check to `npm run test:e2e` and run the focused Node test.
- [x] Confirm it fails because the tire and battery quick actions are not present.

## Task 2: Implement and verify the focused workflows

**Files:** `app/static/property-care.js`, `app/static/app.js`, `tests/e2e/core.mjs`, `docs/FEATURE_PARITY.md`, `docs/KNOWN_LIMITATIONS.md`, `CHANGELOG.md`

- [x] Render adult-only tire and battery actions on vehicle cards and pass their kind into the existing service form without changing the API contract.
- [x] Extend the Chromium/WebKit household flow to record a tire rotation and battery inspection, save reminders, and verify service history and responsive widths.
- [x] Run focused view and service tests, then `python3 -m unittest discover -s tests -v`, `python3 -m compileall -q app tests scripts`, `npm run test:e2e`, JavaScript syntax checks and `git diff --check`.
- [x] Update the parity/limitations text to describe the actual workflows, then commit the implementation after review.

---

This plan is being executed inline because the Homefront request explicitly calls for one continuous implementation effort.

## Execution evidence

- The initial Node view regression failed because no dedicated tire action existed.
- The focused property-care service suite passed 9/9, including exact 2,495-cent battery cost, a user-selected 12-month due date, adult-only date reminder, and a tire mileage reminder.
- The full Chromium/WebKit suite passed and saved 64 screenshots under `artifacts/e2e/homefront-vehicle-workflows-fixed-20261202`; both engines saved tire rotation and battery inspection records at seven tested widths.
- The full Python suite ran 294 tests (259 passed, 35 skipped). `compileall`, JavaScript syntax checks and `git diff --check` passed. No migration was added.
