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

Browser tests create synthetic data and capture PNGs in `artifacts/e2e` by default. The latest Homefront run saved 48 Chromium/WebKit screenshots under ignored local output `artifacts/e2e/homefront-photo-video-20261202`, including the photo library and wall display in portrait and landscape at all required widths, Today preference settings, cooking mode, announcement audiences, inventory barcode details, budget obligation reminders and devotional reminder creation/time changes and plan detail/day editing with add/remove controls, preserving notes, progress and reminders, retaining blurred drafts during offline-state re-renders, waiting for current settings before versioned edits, canceling/replaying member-keyed offline completion intents, and editing a later recurrence while checking occurrence/future/series date contexts. It exercises the planner, recipe creation/tagging/favorites/ingredient search/tag filtering/cooking-mode progress, targeted announcement selection, child/display visibility and disabled-recipient edit preservation, barcode manual fallback and mocked local camera capture, per-occurrence chore checklists and adult-only routine ordering and reminder times, daily, selected-weekday and custom-interval habits with milestone status, reminder create/delivery/read, account administration, invitations, managed child switching, property-care, budget, devotional, emergency, document upload/search/preview/child restrictions, photo upload/favorite/search/display approval/slideshow settings and offline flows at 320, 375, 390, 430, 768, 1024 and 1440 px widths. The scanner test stubs `BarcodeDetector` and the camera stream; it does not test physical cameras. Run the suite on a disposable app instance with `HOUSEHOLD_SIX_URL` set to the same HTTP loopback URL; use an HTTP `APP_URL` for loopback because the browser suite runs without HTTPS.

The Compose smoke script checks the existing session and household data across a restart. It adds a scheduled allowance, a family devotional plan/reminder, an adult-only budget bill/reminder, synthetic inventory, maintenance, vehicle, future meal and assigned calendar event, announcement and approval-required chore records, plus a recurring calendar event with a one-off override and a this-and-future split. It verifies source state, recurrence results and role-scoped reminder delivery. Use a disposable Compose project name, named volumes, a loopback port and a unique `CI_RUN_ID`. For local AI and MCP tests see [the AI evaluation](AI_EVALUATION.md) and [the private MCP guide](MCP.md).

Most recent standard Python run: 233 tests completed, 203 passed and 30 skipped (environment-gated loopback, Ollama and optional MCP cases). The activated live HTTP suite completed 29 tests (27 passed; two Ollama-gated cases skipped), including authenticated video upload and private playback. After the latest assistant change, both gated live inference tests passed with the temporary local model service. Its disposable inline server avoids an AnyIO worker-pool stall in this sandbox; ordinary worker-pool concurrency is not fully verified. Browser tests passed in Chromium and WebKit with 48 screenshots under `artifacts/e2e/homefront-photo-video-20261202`; populated synthetic household flows cover the seven requested widths, but did not decode a real uploaded video or use a physical camera. The Docker Compose v1.29.2 build reached healthy status at schema 41. Authenticated synthetic records and files survived restart. A backup restored into a separate named volume passed SQLite integrity, document/photo SHA-256 and configuration checks. A one-time post-smoke `docker stats` sample showed 2.21% CPU and 77.32 MiB / 512 MiB; it is not a workload benchmark. The disposable Compose project and volumes were removed. On December 2, `pip-audit -r requirements.lock --require-hashes` and `npm audit --audit-level=moderate` found no known advisories; this does not establish zero vulnerabilities. GitHub CI, CodeQL and physical-device checks remain outstanding. The latest live Six evaluation scored 100/100 across 100 fixtures; see [AI evaluation](AI_EVALUATION.md) for runtime split, latency and remaining unevaluated inputs.
