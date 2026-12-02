# Read-only HTTPS iCalendar Subscriptions Plan

> **For agentic workers:** Use `superpowers:executing-plans` for native inline implementation. Follow test-driven development for every behavior change.

**Goal:** Add an opt-in, read-only HTTPS iCalendar subscription that safely refreshes a household calendar from a public feed and exposes sync status without changing ordinary local calendar use.

**Architecture:** Add additive SQLite source and external-event mapping tables. A focused service validates and pins public HTTPS destinations, fetches bounded iCalendar bodies without redirects, reconciles events by feed UID and recurrence ID, and records durable retry state. An adult-only API and calendar settings panel manage feeds; a single optional bounded worker starts only when explicitly enabled.

**Tech Stack:** Python 3.12, FastAPI/Uvicorn, SQLite/WAL, Alembic, `http.client`/`ssl`/`ipaddress`, existing `icalendar` parser, modular JavaScript, unittest and Playwright.

**Spec:** `docs/REQUIREMENTS.md` (Calendar) and `docs/CALENDAR_INTEGRATIONS.md`.

## Global Constraints

- Keep ordinary local calendars fully usable without provider credentials or internet access.
- Keep subscription fetching disabled unless `CALENDAR_ICS_SUBSCRIPTIONS_ENABLED=true` is set.
- Accept only HTTPS on port 443, reject userinfo and local/non-global destinations, pin the validated DNS address for the TLS connection, and reject redirects.
- Bound each fetch to 5 seconds and 512 KiB; allow only one worker and at most two feeds per poll.
- Never return or log subscription URLs, query credentials, feed bodies, private event details or transport exceptions.
- Require an owner, administrator or adult permission for feed management and manual synchronization.
- Keep subscription events read-only, household-scoped and distinct from manually managed calendar events.
- Use additive migration 043. Do not rewrite existing calendar IDs, events, reminders or mutation receipts.
- Keep CalDAV and Google, Outlook and iCloud OAuth/CalDAV adapters out of this generic public ICS feed; document those provider-specific and credential-dependent gaps.

## Review Focus

- DNS rebinding or a private address hidden among public DNS answers: reject the feed before connecting and pin the selected vetted address for TLS.
- Redirects to loopback, link-local or private hosts: fail the sync without following `Location`.
- Large, malformed or hostile iCalendar responses: cap bytes, use the existing bounded parser, and store only a generic error code.
- Changed/removed UIDs and detached recurrence instances: update by `(source, UID, recurrence ID)`, archive only stale source-owned rows, and preserve local events.
- Worker restart, repeated 304 and transient failures: persist next due time/ETag/status, deduplicate updates and retry with bounded backoff.

---

### Task 1: Subscription storage and bounded safe HTTPS fetch

**Files:**
- Create: `app/db_migrations/versions/043_calendar_subscriptions.py`
- Create: `app/calendar_subscriptions.py`
- Test: `tests/test_calendar_subscriptions.py`
- Modify: schema-head assertions in `tests/test_migrations.py` and Compose schema references as required.

**Interfaces:**
- Produce `validate_feed_url(url, resolver=...) -> (host, address, request_target)` and `fetch_feed(url, etag=None, last_modified=None, *, resolver=..., connection_factory=...) -> FeedResponse`.
- `FeedResponse` has only `status`, `body`, `etag` and `last_modified`; transport failures expose fixed internal codes, never raw URLs or response text.
- Migration 043 adds household-scoped `calendar_subscriptions` and unique `(subscription_id, external_uid, recurrence_id)` mappings with foreign keys, indexes, persistent status and retry timestamps.

- [x] **Step 1: Write failing tests** for allowed public HTTPS validation, rejected HTTP/userinfo/non-443/private/mixed DNS answers, redirect rejection, conditional headers and the 512 KiB response cap.
- [x] **Step 2: Run the focused tests** and confirm they fail because validation/fetch types are not implemented.
- [x] **Step 3: Implement** URL validation, DNS pinning, certificate-checked HTTPS, no redirects, bounded reads and migration 043.
- [x] **Step 4: Run focused fetch and migration tests**; verify the existing schema migration test still preserves the current 042 data and new revision 043.
- [x] **Step 5: Commit** the schema and safe transport boundary.

### Task 2: Durable feed reconciliation and read-only event ownership

**Files:**
- Modify: `app/calendar_subscriptions.py`
- Modify: `app/calendar_service.py`
- Test: `tests/test_calendar_subscriptions.py`, `tests/test_calendar_reminders.py`

**Interfaces:**
- Produce `create_subscription(database, user, data)`, `load_subscriptions(database, user)`, `sync_subscription(database, subscription_id, *, fetcher=fetch_feed, now=None)`, `sync_due(database, *, now=None, max_jobs=2, fetcher=fetch_feed)` and `start_worker(database, *, enabled, poll_seconds=None)`.
- Use `calendar_service.read_ics`, `validate`, `save_event` and reminder synchronization; reconcile stable source IDs in short SQLite transactions after network parsing.
- Mark source-owned event data read-only and reject update/delete/occurrence/future edits server-side with a generic 403.
- On removed feed entries, soft-delete only rows owned by that subscription and cancel their source-linked reminders; leave user-created events untouched.
- Persist `pending`, `synced` or generic `error` status, last/next sync, bounded failure count and validated ETag/Last-Modified. A 304 changes status/time only.

- [x] **Step 1: Write failing service tests** for initial sync, stable deduplication, changed UID content, detached instances, deleted source entries, 304, foreign-household isolation, read-only writes and bounded retry recovery.
- [x] **Step 2: Run the focused tests** and confirm the expected missing API/schema behavior.
- [x] **Step 3: Implement** the SQLite reconciliation and source-owned event guard.
- [x] **Step 4: Run calendar subscription and reminder service tests**; verify each refresh is idempotent and manual events are unchanged.
- [x] **Step 5: Commit** the durable sync service.

### Task 3: Adult API, default-off worker and runtime authorization

**Files:**
- Modify: `app/server.py`, `tests/test_server_authorization.py`, `tests/test_runtime.py`, `.env.example`
- Test: `tests/test_calendar_subscriptions.py`

**Interfaces:**
- Add `GET/POST /api/calendar/subscriptions`, `POST /api/calendar/subscriptions/{id}/sync`, and `DELETE /api/calendar/subscriptions/{id}`; use `calendar.read` for status and `calendar.write` for management.
- Return no URL or secret query data from read APIs. On cross-household IDs return the generic 404 used by existing domain modules.
- Start and stop the persistent worker in FastAPI lifespan only when `CALENDAR_ICS_SUBSCRIPTIONS_ENABLED` is explicitly true. Default false; worker sequentially claims at most two due feeds per poll.

- [x] **Step 1: Write failing HTTP tests** for default-off behavior, adult allow/child/display denial, CSRF, foreign-household IDs, URL secrecy, manual sync and worker disabled/restart recovery.
- [x] **Step 2: Run the focused tests** and verify they fail on missing routes/worker behavior.
- [x] **Step 3: Implement** the routes, explicit permission mapping, environment gate and graceful worker shutdown.
- [x] **Step 4: Run focused live-Uvicorn tests** with a private-address fetch rejection and the service restart recovery tests.
- [x] **Step 5: Commit** the authenticated API and worker lifecycle.

### Task 4: Calendar UI, documentation and release evidence

**Files:**
- Modify: `app/static/calendar.js`, `app/static/app.js`, `docs/CALENDAR_INTEGRATIONS.md`, `docs/FEATURE_PARITY.md`, `docs/KNOWN_LIMITATIONS.md`, `docs/SECURITY.md`, `docs/TESTING.md`, `README.md`, `CHANGELOG.md`, `IMPLEMENTATION_STATUS.md`, `AGENTS.md`
- Test: `tests/test_calendar_view.mjs`, `tests/e2e/core.mjs`

**Interfaces:**
- Show subscription controls only to adults when the feature is enabled. Show feed calendar name, private `Sync now`, last/next sync time and fixed safe status/error labels; never display the feed URL after saving.
- Render subscription events with a read-only indicator and no edit/delete action.
- Document the public HTTPS-only host policy, limits, backoff, default-off setting, URL confidentiality, read-only semantics, and that CalDAV/Google/Outlook/iCloud remain provider-specific work requiring credentials.

- [x] **Step 1: Write failing UI/browser assertions** for adult visibility, child/display hiding, URL secrecy, sync status, read-only events and all required responsive widths.
- [x] **Step 2: Run view/browser tests** and confirm the UI elements are missing.
- [x] **Step 3: Implement** the calendar subscription panel and read-only event controls.
- [x] **Step 4: Run** focused view tests, full Chromium/WebKit E2E, `python3 -m unittest discover -s tests -v`, compileall and `git diff --check`.
- [ ] **Step 5: Update docs with measured results, commit, push and verify the PR workflow.** Keep PR #1 unmerged, PR #2 draft, and do not deploy.

