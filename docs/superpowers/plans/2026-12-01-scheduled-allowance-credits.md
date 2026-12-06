# Scheduled allowance credits implementation plan

## Interfaces

- `app/allowance.py` remains the owner of allowance reads, writes and credit posting.
- `allowance.process_due(database, *, today=None, limit=100)` processes a bounded set of due schedules and returns counts for processed, credited and skipped occurrences.
- `allowance.start_worker(database, poll_seconds=None, on_credit=None)` returns a stop `threading.Event`, matching the existing worker lifecycle pattern; the callback receives household IDs with credited entries.
- Schedule API operations are `allowance.schedule.create` and `allowance.schedule.cancel`; both remain gated by `allowance.manage`.
- The database migration follows schema 030 and preserves existing `allowance_entries` unchanged.

## Task 1: Prove schedule rules fail first

- In `tests/test_allowance_schedules.py`, add service tests for rejecting child creation, foreign-household members, invalid dates, invalid cadence and malformed/zero-cent amounts.
- Assert `DomainError.status == 403`, `404` or `422` for each invalid request.
- Add tests asserting weekly advances 7 days, monthly retains the original day across February, and a date on the 29th, 30th or 31st clamps in February then returns to the original day.
- Run the schedule tests and record the expected failure because the schedule API and tables are absent.
- Expected: the tests fail because schedule operations/helpers do not exist.

## Task 2: Add additive schema 031

- Create `app/db_migrations/versions/031_allowance_schedules.py` after `030_custom_habit_intervals`.
- Add schedule fields from the spec, constrained cadence and state, a due index, an occurrence table with unique `(schedule_id, scheduled_for)`, and a foreign key to the generated allowance entry.
- Update the alpha migration regression in `tests/test_service.py` to expect schema 31 and verify the schedule table exists while the seeded legacy allowance entry is byte-for-byte unchanged.
- Expected: `python3 -m unittest tests.test_service` passes.

## Task 3: Implement schedule service and exact-once worker

- In `app/allowance.py`, add household-local date calculation and next-date helpers; create and cancel operations use `Mutation` and expected versions.
- Add `process_due(database, *, today=None, limit=100)`; clamp invalid limits to 100, process due schedules in a transaction, insert an integer-cent positive allowance entry and unique run row, then advance next due atomically.
- For disabled beneficiaries, advance past all dates `<= today` without adding ledger entries.
- Add `start_worker(database, poll_seconds=None, on_credit=None)` with a 30-second default and a returned stop `threading.Event`; each poll runs one bounded `process_due` batch and passes credited household IDs to the optional callback.
- Add tests asserting a $3.25 schedule creates exactly one `325` cent entry after repeated processing and after reopening the database, and that limit `1` processes at most one schedule.
- Expected: `python3 -m unittest tests.test_allowance_schedules -v` passes.

## Task 4: Expose scoped reads and routes

- Extend `allowance.load` to return active schedules for adults in the household and only the child’s own schedules for child users.
- Add `POST /api/allowance/schedules` named `allowance.schedule.create` and `DELETE /api/allowance/schedules/{target}` named `allowance.schedule.cancel` in `app/server.py`.
- Add HTTP tests for adult success, child denial, display denial, foreign schedule IDs and stale cancellation versions.
- Expected: targeted runtime schedule tests pass.

## Task 5: Add allowance schedule controls

- Extend `allowanceView` in `app/static/members-life.js` to render next date, member, cadence and amount; only adults receive cancel controls and the create form.
- Extend form handling in `app/static/app.js` to submit create and cancel requests with a unique mutation ID and expected schedule version.
- Add the schedule create/cancel flow to `tests/e2e/core.mjs` for Chromium and WebKit.
- Expected: `npm run test:e2e` passes in both browsers.

## Task 6: Reconcile documentation and verify

- Update `CHANGELOG.md`, `IMPLEMENTATION_STATUS.md`, `README.md`, `docs/FEATURE_PARITY.md`, `docs/KNOWN_LIMITATIONS.md`, `docs/DATABASE.md`, `docs/UPGRADES.md`, `docs/USER_GUIDE.md` and `docs/TESTING.md` for schema 31 and actual behavior.
- Run `python3 -m unittest discover -s tests -v`, `python3 -m compileall -q app tests scripts`, `npm run test:e2e`, JS syntax checks, and a disposable Compose restart check for schema 31 and an exact-once generated credit.
- Run `git diff --check`; commit only after review and successful applicable checks.
- Expected: Python and browser suites pass; schema 31 restart smoke confirms one ledger credit remains after restart.

## Review focus

- Monthly cadence must use the original day as its anchor, not drift after February.
- Schedule creation and occurrence posting must not reveal or credit a member from another household.
- A disabled beneficiary must not receive accrued credits after reactivation.
- API replay, worker retries and process restart must never create a duplicate allowance ledger entry.
- Exact cents must be preserved in both request validation and ledger writes.

## Execution evidence

- Task 1: Service tests failed before the schedule implementation for the expected missing API and date helper.
- Task 2: Migration 031 passed the alpha upgrade and legacy ledger preservation checks.
- Task 3: Bounded exact-once worker, monthly anchor, disable-skip, idempotent replay and restart tests passed.
- Task 4: Live HTTP tests passed for adult create/cancel, child and display denial, and foreign-household scope.
- Task 5: Chromium and WebKit allowance schedule create/cancel journeys passed.
- Task 6: Full Python suite passed 152 tests (149 passed, 3 expected skips); browser suite passed 42 screenshots; disposable Compose schema-31 restart posted exactly one synthetic 325-cent credit; docs and `git diff --check` reconciled.
