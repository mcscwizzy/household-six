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

Browser tests create synthetic data and capture PNGs in `artifacts/e2e` by default. The latest Homefront run saved 48 Chromium/WebKit screenshots under ignored local output `artifacts/e2e/homefront-offline-queue-20261201`, including the photo library and wall display in portrait and landscape at all required widths, Today preference settings, cooking mode, announcement audiences, inventory barcode details, budget obligation reminders and devotional reminder creation/time changes and plan detail/day editing with add/remove controls, preserving notes, progress and reminders, retaining blurred drafts during offline-state re-renders, waiting for current settings before versioned edits, and canceling then replaying member-keyed offline completion intents. It exercises the planner, recipe creation/tagging/favorites/ingredient search/tag filtering/cooking-mode progress, targeted announcement selection, child/display visibility and disabled-recipient edit preservation, barcode manual fallback and mocked local camera capture, per-occurrence chore checklists and adult-only routine ordering and reminder times, daily, selected-weekday and custom-interval habits with milestone status, reminder create/delivery/read, account administration, invitations, managed child switching, property-care, budget, devotional, emergency, document upload/search/preview/child restrictions, photo upload/favorite/search/display approval/slideshow settings and offline flows at 320, 375, 390, 430, 768, 1024 and 1440 px widths. The scanner test stubs `BarcodeDetector` and the camera stream; it does not test physical cameras. Run the suite on a disposable app instance with `HOUSEHOLD_SIX_URL` set to the same HTTP loopback URL; use an HTTP `APP_URL` for loopback because the browser suite runs without HTTPS.

The Compose smoke script checks the existing session and household data across a restart. It adds a scheduled allowance, a family devotional plan/reminder, an adult-only budget bill/reminder, and synthetic inventory, maintenance, vehicle, future meal and assigned calendar event, announcement and approval-required chore records and verifies source state and role-scoped reminder delivery. Use a disposable Compose project name, named volumes, a loopback port and a unique `CI_RUN_ID`. For local AI and MCP tests see [the AI evaluation](AI_EVALUATION.md) and [the private MCP guide](MCP.md).

Most recent standard Python run: 186 tests completed, 159 passed and 27 skipped (environment-gated loopback, Ollama and optional MCP cases). Latest live HTTP run: 186 tests completed, 183 passed and three skipped (two require a configured local Ollama model and one requires the optional MCP SDK); all 26 live HTTP cases executed, 24 passed and two Ollama cases were skipped. The disposable live test server uses an inline callback shim because AnyIO worker bridging stalls in this sandbox, so ordinary worker-pool concurrency is not fully verified. The latest browser run passed in Chromium and WebKit with 48 screenshots at the seven required widths, including settings-load regression and queued-completion cancellation/replay; the configured wall display, photo library and slideshow also passed no-overflow checks at 320, 375, 390, 430, 768, 1024 and 1440 px. Compose v1.29.2 built schema 37 in a loopback-only isolated project; an in-place restart preserved the authenticated session, synthetic records, versioned wall-display, photo slideshow and routine reminder settings, uploaded document, photo original and thumbnail, exact-once 325-cent allowance credit, budget bill/reminder, family devotional plan/reminder and stale `Last-Event-ID` revision replay. The test project and volumes were removed. A previous backup restoration into a separate named volume passed `PRAGMA integrity_check` at schema 28 and retained seven source reminders, one document plus its file, and configuration. The old resource sample of 0.24% CPU and 73.7 MiB / 512 MiB is not a workload benchmark. On December 1, 2026, `pip-audit -r requirements.lock --require-hashes` and `npm audit --audit-level=moderate` found no known advisories; this does not establish zero vulnerabilities. GitHub CI, CodeQL, live Ollama evaluation and physical-device checks remain outstanding.
