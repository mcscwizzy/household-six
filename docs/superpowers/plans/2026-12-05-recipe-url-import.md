# Public recipe URL import Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Import a public HTTPS recipe page into the existing editable Six proposal flow without saving it before adult confirmation.

**Architecture:** Add a bounded pinned-page request to the existing SQLite-era app transport helpers, parse JSON-LD with the standard library, and reuse the current deterministic recipe schema and proposal approval flow. No database or inference changes are required.

**Tech Stack:** Python standard library, FastAPI worker path, existing SQLite-backed Six jobs, modular JavaScript views, unittest and Node view tests.

**Spec:** `docs/superpowers/specs/2026-12-05-recipe-url-import-design.md`

## Global Constraints

- Preserve Python + FastAPI/Uvicorn + SQLite/WAL and the current app design.
- Fetch only after an adult explicitly submits a recipe URL; ordinary imports stay offline.
- HTTPS only; validate all DNS answers as public and pin the chosen address; never follow redirects.
- Hard request deadline: 5 seconds. Response limit: 512 KiB. One active public fetch per process.
- No cookies, authorization, referrer, raw page persistence, or raw URL logging.
- Extract only bounded `application/ld+json`; no script execution, visible-text scraping, or model fallback for URL input.
- Six proposals stay editable and require explicit adult confirmation before mutation.
- Add no dependencies or schema migrations.

## Review Focus

- Private or mixed public/private DNS answers must fail before a connection is made — transport test.
- Redirects must not be followed — transport test.
- A slow or oversized response must stop at the deadline or size cap — transport tests.
- Malformed or absent Recipe JSON-LD must clarify without invoking Ollama — assistant job test.
- URL text, page HTML, and unrelated scripts must not leak into proposal results — parser/job test.

## Files

- Modify `app/calendar_subscriptions.py` to expose the shared bounded pinned raw-page request.
- Create `app/recipe_import.py` for bounded JSON-LD script extraction.
- Modify `app/assistant.py` to route exact URL input through deterministic recipe parsing.
- Modify `app/static/six.js` and `app/static/app.js` to explain the explicit import option.
- Test transport in `tests/test_calendar_subscriptions.py`, assistant behavior in `tests/test_assistant_proposals.py`, and guidance in `tests/test_six_view.mjs`.
- Reconcile `CHANGELOG.md`, `docs/FEATURE_PARITY.md`, `docs/KNOWN_LIMITATIONS.md`, and `docs/TESTING.md` after verification.

### Task 1: Bounded pinned public HTML transport

**Interfaces:** `calendar_subscriptions.fetch_public_page(url, *, resolver=_system_resolver, connection_factory=None, timeout=FETCH_TIMEOUT_SECONDS, max_bytes=MAX_FEED_BYTES) -> bytes`; only `text/html` and `application/xhtml+xml` are accepted. The helper shares the existing process-wide fetch slot and pinned HTTPS connection.

- [x] Write tests proving success through a pinned fake connection and rejection of unsafe DNS, redirects, wrong content type/encoding, size overflow, and timeout.
- [x] Run the focused tests and confirm they fail because `fetch_public_page` is absent.
- [x] Implement the smallest helper that meets the interface and constraints.
- [x] Run `.venv/bin/python -m unittest discover -s tests -p test_calendar_subscriptions.py -v` and confirm all tests pass.
- [x] Commit as `feat: add bounded public page fetch`.

### Task 2: JSON-LD recipe proposals

**Consumes:** Task 1 `fetch_public_page`. **Produces:** `recipe_import.fetch_recipe_jsonld(url) -> list[str]` returning only bounded JSON-LD script bodies.

- [x] Add parser tests for valid HTML JSON-LD, non-JSON-LD scripts, malformed JSON, excess scripts, and missing recipe fields.
- [x] Add assistant tests proving an HTTPS URL becomes a deterministic editable proposal, is not saved before confirmation, and fails to a clarification without model inference when unsafe or unreadable.
- [x] Run the focused tests and confirm they fail before production edits.
- [x] Add `app/recipe_import.py` and route URL input in `assistant.deterministic_recipe` through the existing `recipe_from_jsonld` schema.
- [x] Run `.venv/bin/python -m unittest tests.test_assistant_proposals tests.test_calendar_subscriptions -v` and confirm all tests pass.
- [x] Commit as `feat: import recipes from public JSON-LD pages`.

### Task 3: Clear user opt-in and parity evidence

- [x] Add a failing view test for recipe URL import guidance in the Six form.
- [x] Update the Six view and kind-change handler so the URL option appears only when Recipe extraction is selected.
- [x] Run `npm run test:views` and the relevant browser journey; confirm the form remains usable at mobile widths and proposal approval still works.
- [x] Update the feature matrix and limitations to describe safe HTTPS JSON-LD import and retain provider/format limits.
- [x] Run `.venv/bin/python -m unittest discover -s tests -v`, `.venv/bin/python -m compileall -q app tests scripts`, `npm run test:views`, and `git diff --check`.
- [ ] Commit as `docs: record safe recipe URL import`.
