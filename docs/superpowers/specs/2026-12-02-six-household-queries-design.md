# Six household queries and proposals

## Intent

Extend Six so an adult can ask about pantry/freezer inventory, home maintenance, vehicle service history, and the household schedule. Six should also prepare reviewable proposals for adding inventory and scheduling home maintenance, then apply a proposal only after the existing explicit confirmation step.

## Goals and constraints

- Keep the existing FastAPI, SQLite, local Ollama, versioned proposal, and explicit-confirmation paths.
- Load household facts with the existing domain services and household scope.
- Let deterministic application logic choose query topics and format answers; the model may classify an uncaught question but never queries the database, calculates stock, or authorizes access.
- Validate proposal data with the domain rules before saving. A proposal remains editable and unapplied until an adult confirms its current version.
- Add no provider dependency, cloud fallback, external lookup, or database migration.
- Continue to restrict Six to adults and keep answer data out of logs.

## Non-goals

- Mutating inventory or maintenance records without confirmation.
- Vehicle registration or service proposals, provider telemetry, or paid maintenance data.
- Free-form model-generated answers containing household data.
- Reworking the Six visual identity or replacing its current request flow.

## Approaches

1. **Extend the existing Six routes and proposal pipeline (selected).** Add deterministic topic routing, application-owned household queries, typed inventory and maintenance proposals, and matching edit controls. This keeps authorization, audit receipts, and confirmation in the existing flow.
2. **Ask the model to answer directly from household records.** This would mix private data retrieval and inference, making authorization and factual accuracy harder to audit; it conflicts with the requirement that application logic performs queries and calculations.
3. **Create separate query and mutation APIs outside Six.** This duplicates the current pending-action workflow and would add an unnecessary parallel interface.

## Behavior

- A clear inventory, maintenance, vehicle, calendar, or schedule question is routed deterministically. Queries accept targeted details (for example, an item and freezer location or a vehicle and service type), filter matching rows before applying result limits, and return bounded, display-safe text.
- Schedule questions for today or tomorrow cover that household-local date's calendar events, scheduled chores, and meals. "This week" covers Monday through Sunday in the household timezone; a general schedule summary covers today through the next seven days. An explicit ISO date selects that date.
- Unrecognized question wording may use the existing local model only to select a strict topic enum. The application performs the query and constructs the answer.
- Inventory additions and maintenance schedules create typed pending proposals. Missing required location, quantity, due date, or schedule details ask for clarification rather than guessing.
- Adults can edit a proposal. The server validates the edited data, increments its version, and only applies the exact current version after explicit confirmation.
- Existing grocery, meal, calendar, chore, recipe, document, and MCP proposal paths remain intact.

## Builder choices

Reuse `inventory.load`, `property_care.load`, `dashboard.load`, and the property-care domain validation/write path. Store proposals in existing assistant jobs; no schema changes are needed. Keep query responses to short, HTML-escaped lines already supported by the Six view.
