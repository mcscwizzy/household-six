# Private MCP

Proposed v1.0-rc.33 makes no MCP runtime or protocol change (CI commit `927f4141be03f9236c3f7a598fd845a5bc35b7d4`, schema 50). Push [#776](https://github.com/mcscwizzy/household-six/actions/runs/47663421934) and PR [#777](https://github.com/mcscwizzy/household-six/actions/runs/47663426108) passed all five jobs, including 592 live tests (588 passed, 4 skipped), the SQL trace, Compose restore, dependency audits, CodeQL and Chromium/WebKit. The Linux ARM64 image also started under QEMU and passed its health check after retries. Browser artifacts contain 66 screenshots each ([push 15992758588](https://github.com/mcscwizzy/household-six/actions/runs/47663421934/artifacts/15992758588), [PR 15993137901](https://github.com/mcscwizzy/household-six/actions/runs/47663426108/artifacts/15993137901)). MCP remains disabled by default; this candidate had no new local-client or provider acceptance. CI and dependency audits do not establish zero vulnerabilities or full tenant isolation.


Proposed Household Six v1.0-rc.25 (schema 50; application commit `b00c4d1719193f96b09d1e1d552f27d352aff180`; test/CI commit `036aa8f22c840b7a00d9d681d5522f3ad16c59d1`; docs head `3003c79efe39bec7d7debd969089d37399df2beb`): PDF upload validation does not change MCP code or protocol behavior. Push #698 and PR #699 passed all four CI jobs, including live MCP, authorization, Compose restore and Chromium/WebKit. Dedicated client interoperability evidence remains the earlier schema-48 run below. MCP remains disabled by default; no third-party client or reverse-proxy acceptance was performed for this candidate.

MCP is optional and disabled by default. The app offers local stdio and, when separately enabled, authenticated Streamable HTTP. Both use the same SQLite database, household domain services, scoped expiring credentials and confirmation-gated proposals. MCP does not expose uploaded documents, emergency details, budgets, arbitrary files, SQL or administrative secrets.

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
