# Private MCP

Current candidate verification (December 4, 2026; application/test commit `b5a58b8a15f3159d57adbbc6897271074db54f28`): the full Python suite passed 447 tests (396 passed, 51 skipped), view tests, compileall, diff check and populated Chromium/WebKit run. This continuation does not change MCP code or protocol behavior; Push run [#314](https://github.com/mcscwizzy/household-six/actions/runs/47277386969) and PR run [#315](https://github.com/mcscwizzy/household-six/actions/runs/47277393245) passed all five jobs on CI head `5015837a37085d7d115ea08bfbcbb09ecca81f0e`; each unit/static job ran 447 tests (443 passed, 4 skipped), and both Chromium/WebKit runs passed with 64 screenshots ([push artifact 15814480361](https://github.com/mcscwizzy/household-six/actions/runs/47277386969/artifacts/15814480361), [PR artifact 15812754630](https://github.com/mcscwizzy/household-six/actions/runs/47277393245/artifacts/15812754630)). Compose restart/persistence and both CodeQL jobs passed. Dependency audits found no known advisories; this does not prove zero vulnerabilities. Existing MCP access remains disabled by default and third-party client acceptance remains outstanding.

MCP is optional and disabled by default. The app offers local stdio and, when separately enabled, authenticated Streamable HTTP. Both use the same SQLite database, household domain services, scoped expiring credentials and confirmation-gated proposals. MCP does not expose uploaded documents, emergency details, budgets, arbitrary files, SQL or administrative secrets.

The v1.0-rc.3 candidate's push run [#47259354650](https://github.com/mcscwizzy/household-six/actions/runs/47259354650) and PR run [#47259363170](https://github.com/mcscwizzy/household-six/actions/runs/47259363170) passed the MCP-containing unit/static job within 444 tests (440 passed, 4 skipped). The local SDK-backed stdio and real-Uvicorn HTTP scope regression remain the compatibility evidence; no third-party client or physical reverse-proxy setup has been acceptance-tested. See the unchecked [physical acceptance checklist](TESTING.md#physical-household-acceptance-checklist).

## Credentials and scopes

Install the optional locked SDK and issue credentials for an enabled adult from a trusted local shell. Read scopes are `calendar`, `chores`, `shopping`, `meals`, `rewards`, `recipes`, `inventory`, `maintenance` and `vehicles`. `household_summary` returns counts only for the sections on that credential.

```sh
python -m pip install --require-hashes -r requirements-optional.lock
MCP_ENABLED=true DATA_DIR=./data python -m app.private_mcp issue <adult-username> --scopes calendar,shopping
```

Credentials expire after 1–90 days (30 by default); SQLite stores a token hash, scope list, expiry and revocation state. Disabled members and revoked or expired credentials are rejected on every request. Tool calls and credential changes are audited without request text. Revoke a credential with:

```sh
MCP_ENABLED=true DATA_DIR=./data python -m app.private_mcp revoke <adult-username> <credential-id>
```

## Local stdio

Configure a compatible local MCP client to launch `python -m app.private_mcp serve` with `MCP_ENABLED=true`, the same `DATA_DIR`, and the issued `MCP_TOKEN` in the client's secret configuration. stdio tools are limited to the granted read scopes and proposal flags.

Calendar returns events for the next 31 days and calendar metadata; chores returns schedules and history; `household_shopping` returns the default grocery list, while `household_shopping_lists` returns each household list with its active items; meals returns this week's planned meals; recipes returns the recipe library; maintenance returns schedules, history and inert templates; vehicles returns profiles and service records; inventory returns stock and history. Both shopping tools require the `shopping` read scope. Meal scope does not include the recipe library or shopping lists.

## Compatible local clients

Household Six speaks standard MCP transports, but the project has not acceptance-tested third-party client apps. Current client setup documented by the publishers includes:

- **Cursor** can launch command-based stdio servers or connect to HTTP servers. Use a user-level `~/.cursor/mcp.json` entry for the LAN endpoint so the bearer token is not placed in a shared repository file. See [Cursor's MCP guide](https://cursor.com/guides/coding-agent-mcp).
- **Visual Studio Code with GitHub Copilot** can add MCP servers using stdio or HTTP from its MCP Servers setup. Store the connection in the personal Copilot configuration, not a shared workspace file. See [VS Code's MCP setup](https://code.visualstudio.com/docs/agent-customization/mcp-servers).
- **Claude Desktop** currently documents local MCP servers through Desktop Extensions. Household Six does not ship a packaged Claude Desktop extension, so connecting it there requires an extension package or a client setup that can launch this server as stdio. See [Anthropic's local MCP guide](https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop).

For HTTP clients, configure the exact trusted HTTPS `/mcp` URL and an `Authorization: Bearer <issued-token>` header. For stdio clients, run the command on the machine that can access the same `DATA_DIR`. Issue read-only credentials by default and keep bearer tokens out of project files, shell history and chat. These publisher docs establish transport setup options; they do not establish Household Six compatibility, which still needs a real client acceptance check.

## Optional Streamable HTTP

The LAN endpoint is mounted at `/mcp`. Enable it only after installing the optional SDK and setting a trusted `APP_URL` for the household site. `MCP_HTTP_ENABLED` is an additional switch; enabling general MCP alone does not open the HTTP route. Configure the reverse proxy to pass the original `Host` and `Origin` headers and terminate trusted HTTPS. No router changes, public tunnel or cloud endpoint is created.

Example `.env` values for a trusted local HTTPS address:

```dotenv
WITH_MCP=1
MCP_ENABLED=true
MCP_HTTP_ENABLED=true
APP_URL=https://householdsix.home.arpa:8443
MCP_HTTP_ALLOWED_HOSTS=householdsix.home.arpa:8443
MCP_HTTP_ALLOWED_ORIGINS=https://householdsix.home.arpa:8443
MCP_HTTP_REQUESTS_PER_MINUTE=120
```

Rebuild the Compose image with the optional SDK, then issue a credential inside the running container:

```sh
docker compose build --build-arg WITH_MCP=1 household-six
docker compose up -d household-six
docker compose exec -T household-six python -m app.private_mcp issue <adult-username> --scopes calendar,shopping
```

Configure a **local** MCP client that supports Streamable HTTP and bearer authorization with the URL `https://householdsix.home.arpa:8443/mcp` and header `Authorization: Bearer <issued-token>`. Native local clients may omit `Origin`; requests that send an Origin must match `MCP_HTTP_ALLOWED_ORIGINS` exactly. The host must match `MCP_HTTP_ALLOWED_HOSTS`. If omitted, both lists are derived from the `APP_URL` origin. Set comma-separated exact values when trusted reverse proxy routing uses additional hostnames. Do not put credentials in URLs.

The optional transport accepts only the app's scoped bearer credentials. It does not run an OAuth authorization server. It checks expiry, revocation, account state and scope for each tool action. Read-only scopes remain the default; proposal tools require separate capability flags. HTTP requests are limited to 120 per credential per 60-second window by default (configurable from 10 to 1,000); invalid bearer attempts are also bounded by client address. Rate-limit keys are hashed in migration 042 and the table is bounded.

## Confirmation and proposal permissions

To allow proposals, issue only the scopes needed and add the matching flags:

```sh
MCP_ENABLED=true DATA_DIR=./data python -m app.private_mcp issue <adult-username> \
  --scopes calendar,chores,shopping,meals,recipes,inventory,maintenance \
  --allow-calendar-proposals --allow-chore-proposals --allow-grocery-proposals \
  --allow-meal-proposals --allow-recipe-proposals --allow-inventory-proposals \
  --allow-maintenance-proposals
```

Flags expose `propose_event`, `propose_chore`, `propose_grocery`, `propose_groceries`, `propose_meal`, `propose_recipe`, `propose_inventory` and `propose_maintenance`. `propose_grocery` keeps the single-item call; `propose_groceries` accepts a JSON array of 1–10 items for one editable review. Event calendars and recipe links must belong to the credential's household; chore and maintenance assignees resolve to one active member by exact display name. Recipe tools accept JSON ingredient and tag arrays; unknown ingredient amounts can stay blank. Inventory proposals validate pantry, refrigerator or freezer location, decimal stock, thresholds and optional expiry dates. Meal proposals validate date, slot and an optional household recipe. Maintenance proposals validate the due date, supported recurrence, category, season, optional assigned member, and exact-cent estimated cost with the maintenance service. Every write creates a one-day, versioned Six proposal. Adults can edit supported fields and must confirm the current proposal in **More → Six** before any household record changes. Proposal actions still require application-level adult authorization when confirmed, including when local inference is disabled.

## Client and network limits

Use a local MCP client with stdio support for the subprocess transport, or Streamable HTTP plus bearer-header support for the LAN endpoint. Run the real-Uvicorn transport regression after installing the optional SDK with `HOUSEHOLD_SIX_MCP_HTTP_LIVE=1 PYTHONPATH=tests:. python -m unittest test_mcp_http.McpHttpTransportTest.test_real_streamable_http_tool_calls_enforce_grant_scopes -v`. It checks allowed and denied tool calls plus revocation over loopback. Cloud-hosted ChatGPT cannot directly reach an isolated LAN service. Do not create a public tunnel to make it reachable. The HTTP endpoint is stateless and designed for the current single-Uvicorn deployment; multi-worker operation has not been validated. Authentication, origin, revocation, rate-limit and scope behavior are covered by local tests, but no third-party client or physical NAS reverse-proxy setup has been acceptance-tested.
