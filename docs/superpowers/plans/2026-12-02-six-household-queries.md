# Six Household Queries and Proposals Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add adult Six queries for household inventory, maintenance, vehicle service history, and schedules, plus editable pending proposals for inventory additions and home-maintenance schedules.

**Architecture:** Extend the existing assistant interpreter, query-answer, job, and confirmation code. Reuse household-scoped domain services and validate proposals before persistence/application; make no schema or runtime changes.

**Tech Stack:** FastAPI, SQLAlchemy/SQLite, Pydantic, vanilla JavaScript, unittest, Playwright, local Ollama.

**Spec:** `docs/superpowers/specs/2026-12-02-six-household-queries-design.md`

## Global Constraints

- Every query remains scoped to the authenticated household and Six remains adult-only.
- The local model may select a strict query topic or extract proposal fields; application code performs database reads, calculations, validation, and authorization.
- Inventory and maintenance changes remain pending, editable, versioned, and subject to explicit confirmation.
- No cloud inference, external lookup, provider integration, or database migration is introduced.

## Review Focus

- A similar record in another household never appears in a targeted query result; exercise with two seeded households and filtering by item, vehicle, and service type before result limits.
- Missing inventory location/quantity or maintenance due date never becomes a saved proposal; exercise clarification and unchanged household tables.
- An invalid or stale maintenance proposal cannot be applied; exercise validation and expected-version behavior.
- A question routed to the model only returns application-built data; exercise the deterministic query boundary and live response.
- A tomorrow schedule answer includes that day's calendar events, scheduled chores, and meals using the household timezone; exercise each date-window form.
- Unedited and edited proposal confirmation each apply exactly once; exercise receipt replay and persisted domain records.

---

### Task 1: Household query routing and answers

**Files:**
- Modify: `app/assistant.py`
- Test: `tests/test_assistant_routing.py`
- Test: `tests/test_assistant_questions.py`

**Interfaces:**
- Consumes: `inventory.load`, `property_care.load`, `dashboard.load`, existing assistant question schema.
- Produces: `deterministic_question(text, user) -> dict | None` and extended `question_answer(database, user, topic, text="") -> dict`.

- [x] Add real database tests for deterministic routing, household-isolated targeted inventory/property/vehicle answers, today/tomorrow/week schedule boundaries, and empty results.
- [x] Run the focused tests and verify they fail for missing routing/topic answers.
- [x] Extend the strict question topic schema and route clear inventory, maintenance, vehicle, and schedule questions without model inference.
- [x] Build bounded answer lines from existing household-scoped services; keep model fallback limited to topic selection.
- [x] Run the focused assistant tests and verify all expected household records and no foreign records appear.

### Task 2: Inventory addition proposals

**Files:**
- Modify: `app/assistant.py`
- Modify: `app/static/six.js`
- Test: `tests/test_assistant_routing.py`
- Test: `tests/test_assistant_proposals.py`
- Test: `tests/test_six_view.mjs`

**Interfaces:**
- Consumes: `inventory.save`, `inventory.apply_proposal`, existing job edit/decision operations.
- Produces: strict `InventoryOutput`, `prepare("inventory", ...)`, and an inventory request option in the existing Six form.

- [x] Test exact-quantity, explicit-location deterministic proposals; ambiguous location and malformed quantity clarification; editable fields; and confirm/replay persistence.
- [x] Verify the tests fail before implementation.
- [x] Add strict inventory extraction and clarification rules; keep every proposed change pending.
- [x] Add the existing-style edit form and server validation for location, stock, expiry, barcode, and notes.
- [x] Run the focused service and view tests.

### Task 3: Maintenance schedule proposals

**Files:**
- Modify: `app/property_care.py`
- Modify: `app/assistant.py`
- Modify: `app/static/six.js`
- Modify: `app/static/app.js`
- Test: `tests/test_property_care.py`
- Test: `tests/test_assistant_routing.py`
- Test: `tests/test_assistant_proposals.py`
- Test: `tests/test_six_view.mjs`

**Interfaces:**
- Consumes: property-care maintenance validation and reminder synchronization.
- Produces: `validate_maintenance_proposal(connection, user, data) -> dict` and `apply_maintenance_proposal(connection, user, data) -> tuple[str, int]`.

- [ ] Test proposal normalization, active-member assignment validation, schedule creation, reminder synchronization, and rejection of invalid dates/frequencies.
- [ ] Verify the new tests fail against the existing interfaces.
- [ ] Extract reusable create validation from the maintenance write path; apply a proposal through the same domain rules and reminder reconciliation.
- [ ] Add strict extraction, missing-date clarification, editable maintenance fields, and explicit-confirmation application.
- [ ] Run property-care and assistant proposal tests.

### Task 4: Evaluation, browser coverage, and release status

**Files:**
- Modify: `tests/fixtures/six/evaluation.json`
- Modify: `docs/AI_EVALUATION.md`
- Modify: `docs/FEATURE_PARITY.md`
- Modify: `docs/KNOWN_LIMITATIONS.md`
- Modify: `IMPLEMENTATION_STATUS.md`
- Modify: `CHANGELOG.md`
- Modify: `scripts/evaluate_six.py`
- Test: `tests/e2e/core.mjs`
- Test: `tests/test_ai_evaluation.py`

- [ ] Add representative fixtures for all four query areas, inventory additions, and maintenance proposals, including ambiguous inputs.
- [ ] Add a populated Chromium/WebKit flow that edits and confirms an inventory or maintenance proposal.
- [ ] Run the focused real-Uvicorn workflow and full Chromium/WebKit suites.
- [ ] Run the complete Python regression suite, compileall, JavaScript checks, and `git diff --check`.
- [ ] Run the expanded 100+ fixture evaluation against the actual local default model, record model requests, accuracy and latency, and confirm no fixture mutation.
- [ ] Update status documents with only observed results; commit the finished slice locally.
