# Household Six

**Your household. Your hardware. Your data.**

This branch is proposed as **Household Six v1.0-rc.3** for household acceptance testing. The draft candidate is not a final production release: physical Synology/NAS backup recovery, iPhone/iPad and household acceptance checks remain outstanding. A schema-47 archive restored into a separate disposable Compose volume and passed database, file and authenticated-session checks; this does not stand in for a NAS recovery test. Use the unchecked [physical household acceptance checklist](docs/TESTING.md#physical-household-acceptance-checklist) when exercising a real installation. See the [implementation status](IMPLEMENTATION_STATUS.md), [feature matrix](docs/FEATURE_PARITY.md), [known limitations](docs/KNOWN_LIMITATIONS.md) and [draft pull request](https://github.com/mcscwizzy/household-six/pull/2).

Latest verification (December 4, 2026; application/test head `9874781c7c5bddf7d2393f9057a37fb9a9ccf839`, schema 47): the full local Python suite passed 447 tests (396 passed, 51 skipped) in 203.409 seconds. Focused live HTTP checks deny foreign shopping-item edit/delete/completion, inventory-item edit/archive and calendar-event update/delete while confirming owner state is unchanged. JavaScript view tests, compileall and `git diff --check` passed. Push run [#330](https://github.com/mcscwizzy/household-six/actions/runs/47286672844) and PR run [#331](https://github.com/mcscwizzy/household-six/actions/runs/47286679223) passed all five jobs, including Compose restart/persistence, Chromium/WebKit, dependency audits and both CodeQL jobs. Browser artifacts: [push 15817773030](https://github.com/mcscwizzy/household-six/actions/runs/47286672844/artifacts/15817773030) and [PR 15818212958](https://github.com/mcscwizzy/household-six/actions/runs/47286679223/artifacts/15818212958). Dependency audits found no known advisories; this does not prove zero vulnerabilities. The broader query/object-isolation audit, live provider acceptance and physical Synology/iPhone/iPad/household acceptance remain outstanding. PR #1 remains open and unmerged; PR #2 remains an open draft.

See [AI evaluation results and limits](docs/AI_EVALUATION.md) for the latest actual-model fixture and attachment measurements, including the prompt-injection result.

December 4 test-head follow-up (`9df55afd1a06d6f53e2de8d3f2052a9ad2ad3137`): authenticated live Uvicorn tests now send forged `householdId` and `household_id` values through document and photo upload metadata; both are rejected with 400. The full local suite passed 447 tests (396 passed, 51 skipped); the two upload checks, JavaScript view suite, compileall and `git diff --check` passed. Push run [#318](https://github.com/mcscwizzy/household-six/actions/runs/47280085186) and PR run [#319](https://github.com/mcscwizzy/household-six/actions/runs/47280090508) passed all five jobs on this test head; both unit/static jobs ran 447 tests (443 passed, 4 skipped), Chromium/WebKit each captured 64 populated screenshots ([push artifact 15815865366](https://github.com/mcscwizzy/household-six/actions/runs/47280085186/artifacts/15815865366), [PR artifact 15815960077](https://github.com/mcscwizzy/household-six/actions/runs/47280090508/artifacts/15815960077)). Compose restart/persistence and both CodeQL jobs passed. Dependency audits found no known advisories, which does not prove zero vulnerabilities. Three provider-related CodeQL review comments remain open for maintainer triage: the PKCE S256 transform, the random OAuth state lookup digest, and its test assertion. This test follow-up does not close the broader query/object-isolation audit or provider and physical-device acceptance.

December 4 shopping-isolation follow-up (`57378b23d3a645b4e68493f7be60268a82b7f11d`): a live two-household test creates a private shopping item and verifies the other household cannot edit, delete or complete it; the owner's item remains unchanged. The local suite passed 447 tests (396 passed, 51 skipped), the focused HTTP test passed 1/1, and compileall, JavaScript view tests and `git diff --check` passed. Push run [#324](https://github.com/mcscwizzy/household-six/actions/runs/47283269735) and PR run [#325](https://github.com/mcscwizzy/household-six/actions/runs/47283276186) passed all five jobs; each unit/static job ran 447 tests (443 passed, 4 skipped), with 64 Chromium/WebKit screenshots ([push artifact 15817085524](https://github.com/mcscwizzy/household-six/actions/runs/47283269735/artifacts/15817085524), [PR artifact 15817150297](https://github.com/mcscwizzy/household-six/actions/runs/47283276186/artifacts/15817150297)). Compose restart/persistence and both CodeQL jobs passed. This closes one direct-object test gap, not the full runtime isolation audit.

December 4 inventory-isolation follow-up (`92af3f072e3c137511c43eb60ecd2f040419b26c`): a live two-household regression denies foreign inventory-item edit and archive operations and verifies the owner's item remains unchanged. The full local suite passed 447 tests (396 passed, 51 skipped), and push run #328 and PR run #329 passed all five jobs. This adds direct-object coverage; it does not close the full runtime isolation audit.

December 4 calendar-isolation follow-up (`9874781c7c5bddf7d2393f9057a37fb9a9ccf839`): a live two-household regression denies a foreign calendar-event deletion after a denied edit, then verifies the owner still has the unchanged event. Push run #330 and PR run #331 passed all five jobs; browser artifacts are linked above. The broader isolation audit remains open.

Household Six is an independently developed, self-hosted household organizer. The local app includes a household calendar, chores with configurable routine order, per-occurrence checklists, durable due alerts and reward approvals, meal planning and recipes with serving scaling and display-only conversion between saved, US customary and metric units for recognized common measures; unit and serving choices are retained across in-app refreshes, shared shopping and pantry inventory with optional local barcode scanning and expiry/low-stock reminders, announcements, daily, selected-weekday or anchored every-N-day habits with durable scheduled-check-in achievements, an allowance ledger with optional weekly/monthly scheduled credits, family/private readings and prayers with optional reading-plan reminders, a per-member configurable Today dashboard, a read-only display with adult-managed widgets, clock/calendar overlays, display hours, quiet hours and screensaver, household member administration, home maintenance and vehicle service records with adult-only due reminders, adult-only emergency information, private household documents and an adult-only manual budget with versioned income/expense edits, cross-month searchable and restorable archives, recurring bill reminders, twelve-month and custom cash-flow comparisons (up to 60 months), CSV export and category trends. Six and private MCP are optional; MCP supports local stdio and a separately enabled authenticated Streamable HTTP endpoint. See [MCP setup and client notes](docs/MCP.md).

See [implementation status](IMPLEMENTATION_STATUS.md) and the [feature matrix](docs/FEATURE_PARITY.md) for tested workflows and the remaining product backlog.

## Run locally

Requires Python 3.12 and the locked runtime dependencies.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --require-hashes -r requirements.lock
APP_URL=http://localhost:3000 python -m app.server
```

Visit <http://localhost:3000>. First-run setup creates the local owner. Use a unique password of at least 12 characters. For LAN use, put the app behind trusted HTTPS; do not expose the plain HTTP service to an untrusted network.

## Optional offline viewing

Offline household records are off by default. A signed-in member can opt in from **Settings → Trusted-device offline access** on a personal browser. Enrollment requires an explicit personal-device confirmation and a separate 12-character offline passphrase. The encrypted, read-only snapshot covers shopping, calendar, chores/tasks and planned meals, expires in 7, 14 or 30 days, and locks after 15 minutes idle. Sign-out and profile switching remove it. Reconnection checks the server session and deletes the snapshot if that session was revoked. Browser storage is not strong protection from someone with full access to an unlocked device, and server-side revocation cannot reach a device while it remains disconnected.

## Docker Compose

```sh
APP_URL=http://localhost:8088 docker compose up -d --build household-six
```

Open <http://localhost:8088> on the host. By default, Compose binds the app to `127.0.0.1:8088` and stores data in persistent Docker volumes. For the included local HTTPS proxy, set up local DNS for `householdsix.home.arpa`, then run:

```sh
docker compose --profile caddy up -d --build
```

Caddy serves on `https://householdsix.home.arpa:8443` by default using its internal certificate authority. Trust that CA on household devices as described in [local HTTPS](docs/LOCAL_HTTPS.md). If you change `CADDY_HTTPS_PORT`, update the port in `APP_URL` too. When using Synology Reverse Proxy instead, set `APP_URL` to the trusted HTTPS URL and keep the default loopback bind. Point DSM's HTTP destination at `127.0.0.1:HOST_PORT` (8088 by default). Only change `BIND_ADDRESS` to `0.0.0.0` if DSM cannot reach loopback, and then restrict the port with NAS firewall rules to the proxy and trusted LAN. See the [Synology deployment guide](docs/SYNOLOGY_DEPLOYMENT.md). Start the app with:

```sh
docker compose up -d --build
```

The app is not published directly on the public internet. Change the host port if it conflicts with another NAS service. Configure data as a persistent Docker volume by default, or set `DATA_PATH` to a writable bind mount for direct Synology volume management.

## Backup

Stop the app for the simplest recovery process. The backup script coordinates a SQLite snapshot with the private document directory and creates a non-secret, allowlisted configuration snapshot:

```sh
docker compose run --rm household-six python3 /app/scripts/backup.py
```

This writes into a persistent Docker volume. Export it to a protected NAS share with `docker compose cp household-six:/app/backups /volume1/household-six-backups` while the app container is running. DSM Task Scheduler can run the backup command daily. Set `BACKUP_PATH` to a host bind folder if desired, and ensure that folder is writable by the container's unprivileged `app` user.

Restore into a new data volume to preserve the current copy:

```sh
docker compose stop household-six
DATA_PATH=household-six-restore-data docker compose run --rm household-six python3 /app/scripts/restore.py /app/backups/household-six-<timestamp>.tar.gz
```

After validating the restored volume, review `configuration.json`, manually reapply the required settings in `.env`, then set `DATA_PATH=household-six-restore-data` and start the app. Restore validates archive paths, database integrity, document file hashes and target paths; it refuses to overwrite existing data. Backups contain household records, password hashes and uploaded documents. Keep them private and encrypt them at rest using the NAS's protected backup target. The app does not load the configuration snapshot. See [backup and restore](docs/BACKUP_AND_RESTORE.md).

## Development checks

```sh
python3 -m unittest discover -s tests -v
python3 -m compileall -q app tests scripts
node --check app/static/app.js
```

Run loopback HTTP tests on a host that permits local sockets:

```sh
HOUSEHOLD_SIX_LIVE=1 python3 -m unittest discover -s tests -v
```

For current verification, browser artifacts and outstanding acceptance items, see [testing](docs/TESTING.md), [implementation status](IMPLEMENTATION_STATUS.md) and [known limitations](docs/KNOWN_LIMITATIONS.md). Historical verification entries are labeled by date and commit in those reports.

Earlier CalDAV implementation verification (December 3, 2026; application commit `2023aea478413d09cb10d0168486187ce8f9363d`): the CalDAV source/transport suite passed 30/30, backup/restore passed 5/5 including encrypted-credential preservation without archiving the key, and authenticated live-Uvicorn CalDAV HTTP passed 1/1. Regressions verify subscriptions accept 101 events while manual import stays at 100 and reject UTF-16 XML that contains a DTD. The run also recorded a Compose v1.29.2 schema-46 restart, separate-volume archive restore and 64 populated screenshots. Provider discovery and actual iCloud acceptance remain unverified; Google/Microsoft OAuth and bidirectional sync remain incomplete.

The Playwright suite needs installed Chromium and WebKit browsers plus a local server configured with an HTTP `APP_URL`:

```sh
npm ci
APP_URL=http://127.0.0.1:3000 DATA_DIR=/tmp/household-six-e2e \
  BIND_ADDRESS=127.0.0.1 APP_PORT=3000 python3 -m app.server
npm run test:e2e
```

For the 112-fixture live Six evaluation, use local Ollama and a fresh disposable `DATA_DIR` for each batch of up to 50 jobs; merge all batch reports with `python3 -m scripts.merge_six_evaluations`. See [AI evaluation](docs/AI_EVALUATION.md) for current coverage, measured results and limitations, including the earlier measured school-schedule date miss, current confidence-gated OCR results and image-size limits. Fresh Compose builds include Tesseract and PDF text extraction by default; set `WITH_LOCAL_OCR=0` to build a smaller image without them. The browser normalizes Six images to a 640-pixel longest edge; the API rejects images with either edge above 768 pixels. Image-derived calendar proposals display a reminder to verify dates against the source image; this review aid does not guarantee OCR accuracy. The checked-in Compose smoke script creates synthetic data, an exact-cent scheduled allowance, shared wall-display settings, a family devotional plan with a daily reminder, a budget bill, a checklist chore, low-stock/expiring inventory, a maintenance schedule, a vehicle with registration and service dates, an inventory barcode, a document and a recurring calendar series with a detached occurrence and future split. It verifies session, records, exact-once allowance credit, scoped source reminders and file/calendar persistence across a container restart. Run it only with a disposable project and data volume. See [testing](docs/TESTING.md).

## Architecture note

Uvicorn serves the FastAPI application. SQLAlchemy configures local SQLite connections with WAL, and Alembic applies the original additive migrations and tracks new ones. Set `DATA_PATH` to a volume backed by local NAS storage.

`requirements.lock` pins and hashes the runtime dependency tree for Python 3.12. `requirements-optional.lock` also includes the MCP SDK. Browser test dependencies are installed with `npm ci`. Set `HOUSEHOLD_SIX_LIVE=1` when running the test suite on a machine that can bind a loopback socket.

This branch is proposed as Household Six v1.0-rc.3 for household acceptance; it is not a final production release. Physical Synology/NAS, iPhone/iPad and household acceptance remain outstanding. Account administration includes one-use local invitations, managed child profiles, parent PIN guarded profile switching, member profile controls and session revocation. Migration 020 adds persistent local reminder jobs and member inboxes with quiet hours, read states, bounded retry and restart recovery; migration 021 adds chore checklists with server-side assignment/version checks and per-occurrence snapshots; migration 022 adds daily or selected-weekday habit schedules; migration 023 persists 7, 30 and 100 consecutive-check-in achievements; migration 024 adds household-specific chore routine ordering; migration 025 adds recipe tags and independent per-member favorites with search and filtering; migration 026 adds household-scoped announcement audiences and generic in-app alerts to the active non-display audience; migration 028 adds source tracking used by inventory expiry/low-stock, home maintenance dates, vehicle registration/service dates and entered odometer thresholds, announcements, chore/reward approval alerts, scheduled chore and meal due alerts, and habit check-ins; migration 029 adds durable hashed login/invitation throttles; migration 030 adds anchored 2–52-day habit intervals; migration 031 adds exact-once weekly/monthly allowance credits without rewriting existing ledger entries; migration 032 adds versioned per-member Today section visibility; migration 033 adds optional daily family/private devotional plan reminders while leaving existing plans unscheduled. Property and vehicle jobs go only to active adults. Scheduled allowance jobs are adult-managed and skip credits while the beneficiary is disabled. Today preferences are stored on the household server and are not cached offline; section order must be a complete permutation of the fixed section allowlist. Migration 034 adds shared, versioned wall-display settings for widgets, clock/calendar overlays, active hours, quiet hours and a screensaver; migration 035 adds private local photo albums, explicit wall-display approval and configurable sequential/random slideshows; migration 036 adds household-local routine reminder times editable by adults; migration 037 adds transactionally maintained household revisions so SSE clients can detect missed changes after reconnects or app restarts; migration 038 adds versioned one-occurrence overrides and safe this-and-future recurring-event splits; migration 039 adds household calendar categories, including yearly birthday and anniversary events, with category filtering and iCalendar round-trip; migration 040 adds household-shared named calendars, assigns existing events to Family while preserving event IDs, and supports event assignment, filtering and same-household calendar-name exchange through iCalendar; migration 041 adds bounded MP4/WebM direct-play video to the private photo library and display, preserving existing photo metadata and files; migration 043 adds optional read-only public HTTPS calendar feeds without rewriting existing events; migration 044 adds versioned per-member Today section ordering without rewriting existing visibility preferences; migration 046 adds separately gated read-only CalDAV collections with encrypted credentials while preserving existing ICS records; migration 047 adds optional read-only Google/Microsoft OAuth sources with AES-GCM encrypted tokens, one-use session-bound PKCE state and provider links while preserving prior subscription rows. Read-only display sessions receive this household configuration but cannot edit it. Photos use PNG/JPEG/WebP originals and bounded client-generated JPEG thumbnails; MP4/WebM videos up to 25 MB use direct playback without transcoding, with thumbnails generated in the uploading browser. The server enforces the video size limit and checks container signatures but does not validate duration, fully decode media or scan for malware; physical-device codec acceptance remains unverified. Scheduled chore due alerts run at the configured routine time (08:00 morning, 09:00 anytime, 19:00 bedtime by default), recur for daily/weekly chores, target assigned members and skip completed occurrences. Adults can edit the three household-local times; DST-gap times move forward to the first valid minute. Daily, custom-weekday and every-N-day habits create local check-in reminders that skip completed due dates. Planned meals produce 9 a.m. household-local alerts that update with their record. Child chore submissions and reward requests requiring adult review queue generic alerts to active adults; children cannot list or cancel those adult-owned source jobs. Adults can target active member profiles; children see household-wide or addressed announcements, and display sessions see household-wide announcements only. Announcement and approval alerts do not copy private details into notification previews. Recipes also have a local cooking mode with scaled ingredients and checkable instruction steps. Timed calendar events now queue source-linked in-app reminders 15 minutes before their next valid occurrence; all-day events queue at 9 a.m. household-local time. Event edits, deletions, imports, recurrence exceptions and DST changes reconcile the job. External push delivery, provider writeback/conflict handling and iCloud OAuth remain incomplete. Google/Microsoft account consent and token refresh have synthetic test coverage only; no real provider credentials have been tested. Public HTTPS ICS and direct-collection CalDAV subscriptions are read-only and disabled by default. Opt-in offline records remain local-only and cannot receive remote revocation while disconnected. Documents support adult uploads of common local PDF and image files, household/adult visibility, metadata search, sandboxed image previews, authenticated sandboxed PDF previews with no-store responses, downloads and links to events, maintenance and vehicles. Medical documents are restricted to adults; PDF previews use the browser's built-in viewer inside a same-origin sandbox. Headless Playwright checks the response and frame policy but does not render PDF pages; physical iPhone/iPad viewer behavior remains unverified. Thumbnail generation is not provided. Emergency records are separate adult-only household records. Devotional and prayer basics support household-entered content. Optional daily plan reminders use generic text, follow member progress, stop after the final day, and limit private-plan delivery to its author; adults can edit plan details and 1–365 reading days while preserving saved notes, progress and reminders; removal is blocked for days with notes or progress. The budget is a manual adult-only module and has no institution integrations. Physical NAS and iPhone acceptance have not been performed. Do not treat the current branch as a production release.

See [implementation status](IMPLEMENTATION_STATUS.md), [known limitations](docs/KNOWN_LIMITATIONS.md), [architecture](docs/ARCHITECTURE.md), and [ADR 0001](docs/adr/0001-approved-runtime-and-data-store.md).

Optional read-only calendar subscriptions remain disabled by default. Public iCalendar feeds use `CALENDAR_ICS_SUBSCRIPTIONS_ENABLED=true`. CalDAV uses `CALENDAR_CALDAV_ENABLED=true` and a persistent `CALDAV_CREDENTIALS_KEY` generated with `openssl rand -hex 32`; its generic read-only path can be used for iCloud with an Apple Account app-specific password, though live Apple-account compatibility is unverified and Apple OAuth is not implemented. Google and Microsoft OAuth sources use `CALENDAR_GOOGLE_ENABLED=true` or `CALENDAR_MICROSOFT_ENABLED=true`, provider client ID/secret values, and a persistent `CALENDAR_PROVIDER_CREDENTIALS_KEY` generated with `openssl rand -hex 32`; register the exact callback URI for the trusted `APP_URL`. All provider sources are adult-managed and read-only. OAuth uses read-only scopes, PKCE and session-bound one-use state. The CalDAV and OAuth encryption keys and OAuth client secrets are excluded from backup archives; preserve them separately before restoring saved connections. Provider transports and UI flows have synthetic tests only; no real Google, Microsoft or Apple account has been accepted. See [calendar integration setup](docs/CALENDAR_INTEGRATIONS.md).
