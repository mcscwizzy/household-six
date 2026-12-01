# Testing

Install the runtime dependencies in a Python 3.12 virtual environment before running tests.

```sh
python -m pip install --require-hashes -r requirements.lock
HOUSEHOLD_SIX_LIVE=1 python -m unittest discover -s tests -v
python -m compileall -q app tests scripts
npm ci
npx playwright install --with-deps chromium webkit
```

Run the browser journeys against a fresh data directory and a loopback HTTP instance.

```sh
DATA_DIR="$(mktemp -d)" APP_URL=http://127.0.0.1:3000 python -m app.server
npm run test:e2e
```

Browser tests create synthetic data and capture PNGs in `artifacts/e2e` by default. The latest Homefront run saved 42 Chromium/WebKit screenshots under ignored local output `artifacts/e2e/devotional-reminders-20261201`, including Today preference settings, cooking mode, announcement audiences, inventory barcode details, budget obligation reminders and devotional reminder creation/time changes. It exercises the planner, recipe creation/tagging/favorites/ingredient search/tag filtering/cooking-mode progress, targeted announcement selection, child/display visibility and disabled-recipient edit preservation, barcode manual fallback and mocked local camera capture, per-occurrence chore checklists and adult-only routine ordering, daily, selected-weekday and custom-interval habits with milestone status, reminder create/delivery/read, account administration, invitations, managed child switching, property-care, budget, devotional, emergency, document upload/search/preview/child restrictions and offline flows at 320, 375, 390, 430, 768, 1024 and 1440 px widths. The scanner test stubs `BarcodeDetector` and the camera stream; it does not test physical cameras. Run the suite on a disposable app instance with `HOUSEHOLD_SIX_URL` set to the same HTTP loopback URL; use an HTTP `APP_URL` for loopback because the browser suite runs without HTTPS.

The Compose smoke script checks the existing session and household data across a restart. It adds a scheduled allowance, a family devotional plan/reminder, an adult-only budget bill/reminder, and synthetic inventory, maintenance, vehicle, future meal and assigned calendar event, announcement and approval-required chore records and verifies source state and role-scoped reminder delivery. Use a disposable Compose project name, named volumes, a loopback port and a unique `CI_RUN_ID`. For local AI and MCP tests see [the AI evaluation](AI_EVALUATION.md) and [the private MCP guide](MCP.md).

Latest working-tree verification: 165 Python tests (162 passed, three skipped: two require a configured local Ollama model and one optional MCP test), including all 24 live HTTP cases (22 passed; the two Ollama cases skipped). The live HTTP runner used a disposable test-only shim to execute Starlette's synchronous callbacks inline because the normal AnyIO worker bridge stalls in this execution sandbox; ordinary worker-pool behavior is not fully verified here. Chromium and WebKit passed with 42 screenshots at 320, 375, 390, 430, 768, 1024 and 1440 px, including targeted announcements, child/display visibility, recipe flows, barcode fallback/local-scan UI, saved inventory details, scheduled allowance creation/cancellation, Today preference save/default restore, bill obligation reminders and devotional reminder creation/time changes. Docker Compose v1.29.2 built schema 33 in an isolated loopback project; after an in-place restart it preserved the authenticated session, synthetic records, uploaded document, exactly one 325-cent allowance credit, the budget bill/reminder and the family devotional plan/reminder with expected member scope. Test volumes were removed. Forced container recreation previously failed with a `ContainerConfig` compatibility error. A previous backup restoration into a separate named volume passed `PRAGMA integrity_check` at schema 28 and retained seven source reminders, one document plus its file, and configuration. One post-restart sample from that rehearsal read 0.24% CPU and 73.7 MiB / 512 MiB; this is not a workload benchmark. Auth limiter tests verify persisted buckets, clearing, expiry, hashed-only storage and fail-closed capacity. Custom-habit tests cover interval anchoring, due-date check-ins, streaks, reminder reconciliation and invalid input. Scheduled allowance tests cover exact-cent posting, monthly anchor behavior, disabled accounts, retries/reopen, bounded execution, role checks and household isolation. Budget tests cover startup backfill and reminder privacy/reconciliation. Compileall, JavaScript syntax checks and `git diff --check` pass. Earlier dependency audits reported no known advisories; this does not establish zero vulnerabilities. GitHub CI, CodeQL, live Ollama evaluation and physical-device checks remain outstanding.
