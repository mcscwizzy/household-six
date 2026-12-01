# Persistent authentication rate limits Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make login and invitation throttles durable across restarts without changing their limits or adding a service.

**Architecture:** Add a small SQLite-backed helper and an additive migration. `server.py` delegates its existing auth gates and failure recording to that helper; bucket identifiers are hashed before persistence.

**Tech Stack:** Python, SQLite/WAL, SQLAlchemy-managed migrations, unittest.

**Spec:** `docs/superpowers/specs/2026-12-01-persistent-auth-rate-limits.md`

## Global Constraints

- Preserve current windows and thresholds exactly.
- Store no raw username, client address or invitation code in the rate-limit table.
- Keep updates atomic and bound active bucket storage to 10,000 entries.
- Preserve existing household data and identifiers through additive migration 029.

## Review Focus

- Restart between failed attempts must not reset a block: test reopening the SQLite engine.
- A successful login clears only its username bucket: test it independently from the address bucket.
- Expired buckets must allow a fresh attempt: test the exact 600-second boundary.
- Capacity pressure must reject new keys without discarding known counters: test a reduced capacity.
- Alpha migration must retain legacy user/task/reward rows: extend the existing migration regression.

### Task 1: Durable auth limiter

**Files:** create `app/auth_limits.py`, create `app/db_migrations/versions/029_persistent_auth_rate_limits.py`, create `tests/test_auth_rate_limits.py`; modify `app/server.py`, `tests/test_service.py`, `docs/SECURITY.md`, `docs/KNOWN_LIMITATIONS.md`, `docs/FEATURE_PARITY.md` and current schema verification references.

- [x] Write failing tests for durable thresholds, clearing, expiry, capacity and hashed storage.
- [x] Extend the alpha migration test to require schema 29 and the new table while retaining legacy rows.
- [x] Verify the focused tests fail because migration/helper behavior is missing.
- [x] Implement the migration and SQLite helper, then wire login and invitation routes to it.
- [x] Run focused tests, the complete requested unittest and compile checks; update truthful schema/test counts.
- [x] Review the diff, record the no-independent-review constraint, and commit.

## Execution evidence

- Focused limiter tests: 5 passed; alpha-shaped migration preservation test passed.
- Full suite: 136 tests, 133 passed and 3 expected skips; live runner used the existing disposable inline callback shim.
- Browser suite: Chromium and WebKit passed; 42 screenshots written under `artifacts/e2e`.
- Compose v1.29.2: schema 29 app started, synthetic household state survived restart, and `auth_rate_limits` existed after restart; disposable project and volumes were removed.
- Static checks: `python3 -m compileall -q app tests scripts`, `node --check app/static/app.js`, and `git diff --check` passed.
- Review: no independent reviewer was dispatched because this execution is constrained against subagent creation; the full diff and focused persistence, migration, capacity, full-suite, browser and Compose evidence were reviewed locally.
