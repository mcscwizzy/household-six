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

Browser tests create synthetic data and capture PNGs in `artifacts/e2e` by default. The latest Homefront run saved 42 Chromium/WebKit screenshots under ignored local output `artifacts/e2e`, including cooking mode, announcement audiences and inventory barcode details. It exercises the planner, recipe creation/tagging/favorites/ingredient search/tag filtering/cooking-mode progress, targeted announcement selection, child/display visibility and disabled-recipient edit preservation, barcode manual fallback and mocked local camera capture, per-occurrence chore checklists and adult-only routine ordering, daily and selected-weekday habits with milestone status, reminder create/delivery/read, account administration, invitations, managed child switching, property-care, budget, devotional, emergency, document upload/search/preview/child restrictions and offline flows at 320, 375, 390, 430, 768, 1024 and 1440 px widths. The scanner test stubs `BarcodeDetector` and the camera stream; it does not test physical cameras. Run the suite on a disposable app instance with `HOUSEHOLD_SIX_URL` set to the same HTTP loopback URL; use an HTTP `APP_URL` for loopback because the browser suite runs without HTTPS.

The Compose smoke script checks the existing session and household data across a restart. Use a disposable Compose project name, named volumes, a loopback port and a unique `CI_RUN_ID`. For local AI and MCP tests see [the AI evaluation](AI_EVALUATION.md) and [the private MCP guide](MCP.md).

Latest working-tree verification: 111 Python tests (108 passed, three skipped: two require a configured local Ollama model and one optional MCP test), including all 22 live HTTP cases (20 passed; the two Ollama cases skipped). The live HTTP runner used a disposable test-only shim to execute Starlette's synchronous callbacks inline because the normal AnyIO worker bridge stalls in this execution sandbox; ordinary threadpool concurrency remains unverified here. Chromium and WebKit passed with 42 screenshots at 320, 375, 390, 430, 768, 1024 and 1440 px, including targeted announcements, child/display visibility, recipe flows and barcode manual fallback, mocked local scan capture and saved inventory details. Compose v1.29.2 built schema 27 and preserved an authenticated session, task, ordered routines, completed checklist chore, checked weekly habit, uploaded document, delivered reminder, tagged favorite recipe, targeted announcement audience and inventory barcode across restart. A separate disposable schema-27 database passed `PRAGMA integrity_check` and contained the barcode column. A one-time 20-second idle sample measured 0.26% CPU and 61.25 MiB / 512 MiB; this is not a sustained workload benchmark. Grocery generation has tests for partial stock subtraction, expired and mismatched-unit stock, and removing covered uncompleted generated items. The separate-volume restore rehearsal was run at schema 19; automated backup/restore tests pass against schema 27. Compileall, JavaScript syntax checks and `git diff --check` pass. Earlier `pip-audit` and `npm audit` runs reported no known advisories; this does not establish zero vulnerabilities. GitHub CI, CodeQL, local Ollama evaluation and physical-device checks remain outstanding.
