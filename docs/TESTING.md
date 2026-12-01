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

Browser tests create synthetic data and capture PNGs in `artifacts/e2e` by default. The Homefront run saved 34 Chromium/WebKit screenshots under ignored local output `artifacts/homefront-emergency-e2e`. It exercised the main planner, account administration, property-care, budget, devotional, emergency and offline flows at 320, 375, 390, 430, 768, 1024 and 1440 px widths. Run them on a disposable application instance with `APP_URL` set to the same HTTP loopback URL; WebKit rejects the default Secure cookie on plain HTTP.

The Compose smoke script checks the existing session and household data across a restart. Use a disposable Compose project name, named volumes, a loopback port and a unique `CI_RUN_ID`. For local AI and MCP tests see [the AI evaluation](AI_EVALUATION.md) and [the private MCP guide](MCP.md).

Latest local counts on this continuation: 59 unit tests discovered (41 passed, 18 environment-gated skips), 17 live HTTP tests (15 passed, two skipped because no local Ollama model is configured), and the full Chromium/WebKit suite passed with 34 screenshots. Compose v1.29.2 built migration 017, preserved an authenticated session/task through restart, and restored the database to a separate volume with SQLite integrity and schema version verified. These are local results; GitHub CI and physical-device checks are outstanding.
