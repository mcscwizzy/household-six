# Private MCP

The optional MCP server is launched as a local stdio subprocess by a compatible local MCP client. It uses the same SQLite database and domain services as the web application. Network transports, including Streamable HTTP, are not implemented or registered. MCP remains disabled by default.

Install the optional SDK and create an expiring, scoped credential for an existing adult member from a trusted local shell. Supported read scopes are `calendar`, `chores`, `shopping`, `meals`, `rewards`, `recipes`, `inventory`, `maintenance` and `vehicles`. The credential also receives a `household_summary` tool whose counts are limited to the scopes granted to that credential.

```sh
python -m pip install --require-hashes -r requirements-optional.lock
MCP_ENABLED=true DATA_DIR=./data python -m app.private_mcp issue <adult-username> --scopes calendar,shopping
```

Configure the local client to launch `python -m app.private_mcp serve` with the same `DATA_DIR`, `MCP_ENABLED=true`, and the issued `MCP_TOKEN` from its secret configuration. Read tools expose the granted household section: calendar returns events for the next 31 days and calendar metadata; chores returns schedules and history; shopping returns the default grocery list; meals returns this week's planned meals; recipes returns the recipe library; property maintenance returns schedules, history and inert templates; vehicle scope returns profiles and service records; inventory returns stock and history. The summary reports counts only for granted sections. The meal scope omits the recipe library and shopping-list collection. Credentials expire in 1–90 days (30 by default). The database stores the token hash, expiry and revocation state. Tool calls and grant changes are audited without recording request text. MCP does not expose uploaded documents, emergency details, budgets, unrestricted files, SQL or administrative secrets.

To allow proposals, issue only the scopes needed and add matching opt-in flags. For example:

```sh
MCP_ENABLED=true DATA_DIR=./data python -m app.private_mcp issue <adult-username> \
  --scopes calendar,chores,shopping,meals,recipes,inventory \
  --allow-calendar-proposals --allow-chore-proposals --allow-grocery-proposals \
  --allow-meal-proposals --allow-recipe-proposals --allow-inventory-proposals
```

Flags expose matching tools: `propose_event`, `propose_chore`, `propose_grocery`, `propose_meal`, `propose_recipe` and `propose_inventory`. Event calendars and recipe links must belong to the credential's household; chore assignees resolve to one active member by exact display name. Recipe tools accept a JSON array of ingredient objects and a JSON array of tags; unknown amounts can stay blank. Inventory proposals validate pantry, refrigerator or freezer location, decimal stock, thresholds and optional expiry dates. Meal proposals validate their date, slot and optional household recipe. Each action stays a one-day, versioned Six proposal. Adults can edit the supported proposal fields and must apply each proposal in **More → Six** before the calendar, chore schedule, grocery list, meal plan, recipe library or inventory changes. Proposal creation and review work with local AI inference disabled.

Use `python -m app.private_mcp revoke <adult-username> <credential-id>` under the same environment to revoke a credential. Compose users can build with `WITH_MCP=1` and launch the local stdio process using `docker compose exec -T` with the associated token in its environment. No public tunnel or LAN listener is supported. Authenticated Streamable HTTP, origin validation, MCP-specific rate limiting and multi-client network access remain unimplemented. Cloud-hosted ChatGPT cannot directly reach an isolated LAN service; use compatible local stdio clients only. All available writes remain proposals requiring adult approval in the household app.
