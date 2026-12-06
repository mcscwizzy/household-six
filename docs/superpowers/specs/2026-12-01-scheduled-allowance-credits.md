# Scheduled allowance credits

## Intent

Let an authorized adult opt a household member into recurring allowance credits while keeping the existing allowance ledger exact, immutable and separate from budget records.

## Goals

- Create weekly or monthly credit schedules with a positive integer-cent amount, description and first credit date.
- Show schedules only within the authenticated household and only to adults or the beneficiary.
- Let adults cancel schedules using expected-version and mutation-id checks.
- Post each due credit exactly once into `allowance_entries`, atomically advancing the schedule.
- Recover overdue work after restart with bounded batches. Monthly dates stay anchored to the original day of month.
- Skip missed credits while a beneficiary is disabled, without a catch-up payment after reactivation.

## Non-goals

- Bank connections, payouts, external delivery or integration with the separate household budget.
- Editing an existing schedule; adults can cancel and create a replacement.
- Notifications for generated credits.

## Constraints

- Keep SQLite/WAL, the current FastAPI service patterns, local worker model and adult permission checks.
- Preserve existing allowance rows and all prior household identifiers. New schema is additive.
- Use integer cents, idempotency receipts for API mutations and a unique schedule/date key for worker posting.
- Require first date to be today or later in the household timezone, preventing accidental historical credits.

## Approaches

- Reuse `scheduled_reminders` as a financial job: rejected because notification delivery has different retry and privacy behavior from money posting.
- Add a dedicated schedule/run ledger and bounded worker: selected because it keeps financial posting atomic with its own idempotency key while reusing the existing local process and SQLite architecture.

## Design

Add household-scoped recurring schedule and occurrence tables. The schedule stores member, creator, cents, note, cadence, original anchor date/day, next due date, active/cancelled state and version. Each occurrence row is uniquely keyed by schedule and scheduled date and references the immutable allowance ledger entry created in the same transaction. The worker processes at most a fixed batch per poll, posts one occurrence per due schedule, and advances one weekly or monthly occurrence atomically. For disabled beneficiaries it advances past all due occurrences without posting, so reactivation never triggers back pay.

The local worker is lifecycle-managed by the FastAPI lifespan and returns a stop `threading.Event`, matching the existing reminder worker.

When a worker poll posts one or more credits, it publishes a household-scoped SSE refresh hint without member or amount details.

Expose adult create/cancel routes under the allowance API. The existing allowance page will show upcoming schedules to adults and the beneficiary, with cancellation controls for adults. Existing balance and ledger visibility rules remain in force.

## Acceptance

- Service tests cover role denial, household isolation, input validation, weekly/monthly dates, end-of-month anchoring, expected-version cancellation, exact-cent posting, duplicate prevention, disabled accounts, bounded execution and database-reopen recovery.
- HTTP tests cover create/cancel authorization and cross-household targeting.
- Chromium and WebKit create and cancel a visible schedule.
- Migration tests upgrade the existing database while preserving existing allowance entries.
- Existing Python, browser, compile and disposable Compose restart checks pass.

## Calls left to the implementer

- Use a 100-job maximum batch and the existing 30-second local worker poll unless the repository’s worker configuration establishes another bound.
- On an overdue enabled schedule, post one occurrence per schedule per poll; later polls continue catch-up. Each occurrence remains uniquely deduplicated.
