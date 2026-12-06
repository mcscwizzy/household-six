# Offline Mutation Synchronization Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the minimal offline completion queue household-bound, resumable after reauthentication, conflict-aware and visibly synchronized.

**Architecture:** Extend the existing IndexedDB intent store and browser replay state machine. The authenticated `/api/me` response remains the only identity authority; server-side expected-version and mutation receipts remain authoritative.

**Tech Stack:** Modular JavaScript, IndexedDB, FastAPI HTTP API, Playwright Chromium/WebKit.

**Spec:** `docs/superpowers/specs/2026-12-02-offline-mutation-sync-design.md`

## Global Constraints

- Persist only household/member IDs, item ID, stable mutation UUID, expected version, bounded retry metadata and fixed status codes.
- Never persist credentials, CSRF tokens, task titles, notes or arbitrary form fields.
- A queue replay requires the authenticated `/api/me` household and member to match the queued scope exactly.
- Keep the offline snapshot opt-in, encrypted and read-only; never select an arbitrary cached identity.
- Keep one Uvicorn process and the existing server receipt/version checks.

## Review Focus

- A 401 while queued must preserve the intent for matching reauthentication without replaying for another account.
- A 409/403/404/422 must remain visible and must not be retried as a transient server failure.
- A crash after the server accepts but before the client removes the row must replay the same UUID and apply only once.
- An IndexedDB upgrade may bind a legacy row only to the exact member returned by authenticated `/api/me`; no other cached member can adopt it.
- A reload during `syncing` must recover the row to a replayable state without changing its operation UUID.

---

### Task 1: Household-bound IndexedDB operations

**Files:**
- Modify: `app/static/offline.js`
- Test: `tests/e2e/core.mjs`

**Interfaces:**
- Consumes: authenticated `me.householdId` and `me.id`.
- Produces: `queuedFor(householdId, memberId)`, scoped `clearQueued(householdId, memberId)`, and `storeQueued(operation)` with a compound household/member index.

- [x] Add browser assertions that a queued row contains both scope IDs and no sensitive record text.
- [x] Add an upgrade assertion that only an unscoped row with the current authenticated member ID is bound to its household; foreign household/member rows stay outside the active scope.
- [x] Upgrade the queue database to a compound identity index, safely migrate matching legacy rows, and scope all list/remove/clear operations.
- [x] Run the focused Chromium/WebKit queue flow.

### Task 2: Replay state, reauthentication and conflicts

**Files:**
- Modify: `app/static/app.js`
- Test: `tests/e2e/core.mjs`

**Interfaces:**
- Consumes: scoped IndexedDB queue from Task 1 and `/api/me` identity.
- Produces: durable `pending`, `syncing`, `retrying`, `reauth`, `conflict`, and `failed` statuses with bounded retry and stable operation IDs.

- [x] Test 401 preservation followed by same-member/household sign-in and successful replay.
- [x] Test that foreign household/member queue rows stay invisible in the active scope.
- [x] Test stale conflict retention, retry exhaustion, and recovery after reload with the same mutation UUID.
- [x] Reconcile the replay loop so only network/5xx failures retry, while terminal authorization/version/input failures remain visible until cancelled.
- [x] Run the focused Chromium/WebKit queue flow and existing Python service tests.

### Task 3: Queue review UI and release evidence

**Files:**
- Modify: `app/static/app.js`
- Modify: `app/static/style.css`
- Modify: `docs/FEATURE_PARITY.md`
- Modify: `docs/KNOWN_LIMITATIONS.md`
- Modify: `docs/TESTING.md`
- Modify: `AGENTS.md`
- Test: `tests/e2e/core.mjs`

- [x] Show durable status and safe next steps for each queued operation.
- [x] Verify cancellation and successful replay still work in populated Chromium and WebKit flows.
- [x] Run the complete Python and browser suites, compileall, JS syntax checks, and `git diff --check`.
- [x] Update documentation with only the observed queue behavior and test results; commit this slice locally.
