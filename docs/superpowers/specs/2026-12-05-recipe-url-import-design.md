# Public recipe URL import design

## Intent

Let an adult explicitly submit one public HTTPS recipe page to Six and receive an editable recipe proposal. This closes the documented URL-import gap while keeping ordinary recipe text, labeled cards, and pasted Schema.org JSON-LD fully offline.

## Goals and limits

- Fetch only after the member selects Recipe extraction and submits a URL.
- Use the existing DNS validation and pinned HTTPS transport; reject private/reserved destinations, redirects, credentials, and non-HTTPS URLs.
- Limit the request to five seconds and 512 KiB, with one in-flight public fetch at a time.
- Send no cookies, authorization, referrer, or household data to the page.
- Extract only `application/ld+json` recipe objects. Do not scrape visible text, execute scripts, or fall back to Ollama for URL input.
- Keep the recipe as a pending editable proposal. Saving still requires the existing explicit adult confirmation.
- Do not add dependencies, migrations, persistent page storage, or provider credentials.

## Approaches considered

1. Browser-side fetch: avoids server-side URL handling, but recipe sites commonly block cross-origin reads and the result depends on browser access to local network destinations.
2. Unrestricted server fetch: broadly compatible, but creates an avoidable SSRF path from the household server.
3. Pinned public HTTPS fetch with strict bounds and JSON-LD-only extraction: fits the current local app and existing calendar transport protections. **Recommended and assumed because the mission calls for recipe import improvements and no preference was returned.**

## Design

Add a bounded raw-page request helper beside the existing safe calendar fetch transport. It validates every DNS answer as globally routable, pins the chosen address, verifies TLS against the hostname, rejects redirects and unexpected encodings/content types, and enforces the body and wall-clock limits. A small standard-library HTML parser collects bounded JSON-LD script bodies without interpreting page markup. Six parses those bodies with the existing recipe schema and returns the first valid recipe; otherwise it returns a generic clarification.

The Six page explains that recipe input accepts pasted cards, JSON-LD, or a public HTTPS page. User submission is the network opt-in. The page URL and fetched markup are not copied into the proposal or logs. No recipe record is created until the member edits if desired and explicitly applies the proposal.

## Acceptance

Transport tests cover valid pinned requests and rejection of private hosts, redirects, invalid media/encoding, oversized responses, and timeout. Parser and assistant tests cover HTML JSON-LD extraction, malformed/no-recipe pages, deterministic no-model behavior, editable proposal approval, and no save before confirmation. The browser view test covers the import guidance. No live internet request is needed for tests; the transport boundary uses a local fake connection and injected resolver.
