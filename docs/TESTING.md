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

Browser tests create synthetic data and capture PNGs in `artifacts/e2e` by default. The current Homefront account run saved its Chromium/WebKit screenshots under ignored local output `artifacts/homefront-accounts-final-verified`. It exercises the planner, account administration, invitations, managed child switching, property-care, budget, devotional, emergency, document upload/search/preview/child restrictions and offline flows at 320, 375, 390, 430, 768, 1024 and 1440 px widths. Run them on a disposable app instance with `APP_URL` set to the same HTTP loopback URL; WebKit rejects the default Secure cookie on plain HTTP.

The Compose smoke script checks the existing session and household data across a restart. Use a disposable Compose project name, named volumes, a loopback port and a unique `CI_RUN_ID`. For local AI and MCP tests see [the AI evaluation](AI_EVALUATION.md) and [the private MCP guide](MCP.md).

Latest local counts on this continuation: 77 Python tests discovered (75 passed, two skipped because no local Ollama model is configured), 19 live HTTP tests (17 passed, two Ollama-gated skips), and the full Chromium/WebKit suite passed with 36 screenshots. The optional private MCP SDK test ran and passed. Compose v1.29.2 built migration 019, preserved an authenticated session/task/document through restart, and restored a separate volume with SQLite integrity, schema 19, document bytes/hash, completed task, and configuration snapshot verified. A single idle-period resource sample read 0.25% CPU and 57.02 MiB / 512 MiB; it is not a resource benchmark. `pip-audit` on `requirements-optional.lock` and `npm audit --package-lock-only` reported no known advisories; this does not establish zero vulnerabilities. These are local results; GitHub CI, CodeQL and physical-device checks remain outstanding.
