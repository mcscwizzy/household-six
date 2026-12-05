# Configurable Today sections plan

1. Add failing service and HTTP tests for per-member defaults, invalid sections, optimistic version conflicts, child self-scope, and display denial.
2. Add an additive migration and a strict preference service in `app/dashboard.py`; expose a permission-gated GET/PUT endpoint and include preferences in Today reads.
3. Update the permission matrix with self-only dashboard preference access for owner, admin, adult and child roles.
4. Add a Settings control to select visible sections, persist through the API, and make `dashboardView` render selected sections while retaining current defaults.
5. Extend Chromium and WebKit journeys to save preferences and restore defaults.
6. Reconcile user, parity, security and migration documentation; run regression, browser and compile checks; commit the verified increment.

## Execution evidence

- RED: Service tests failed because preference read/write operations and migration 032 were absent.
- GREEN: Five service tests cover defaults, strict allowlist validation, member separation, optimistic conflicts and exact idempotent replay.
- Live HTTP: The owner saved selections, the child received independent defaults and updated only itself, the display could not read/update preferences, stale writes conflicted, and the wall dashboard response omitted the preference object.
- Browser: Chromium and WebKit saved a hidden section, confirmed it disappeared from Today, then restored all sections. The 42 screenshots are in ignored `artifacts/e2e/today-sections-20261201`.
- Compose: Disposable Compose v1.29.2 applied schema 32, created the synthetic planner records, and retained them and one exact-cent allowance entry across restart. Test volumes were removed.
- Full suite: 158 Python tests (155 passed, 3 expected skips), including 24 live HTTP cases (22 passed, 2 Ollama skips). Compileall, JavaScript syntax and `git diff --check` passed.
