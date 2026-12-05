# Household API

Household Six exposes a same-origin JSON API through FastAPI. It is a private application API, not a stable third-party integration contract. API documentation is intentionally not published by the app's OpenAPI endpoint.

Protected routes require the HTTP-only session cookie and enforce role permissions and household scope on the server. Mutations also validate the request origin and session-bound CSRF token. Public routes are limited to health/setup state, first-run setup, login, invitation redemption and the optional-session `/api/me` status check. A managed child profile cannot sign in directly. Most JSON request bodies are limited to 32 KiB; document and photo uploads have separate bounded raw-body handling. Errors use short generic messages, and unexpected failures return an opaque request ID.

Many writes require a UUID `mutationId`; versioned edits and decisions also require the current `expectedVersion`. Exact retries are idempotent, while stale versions and reuse of an operation ID with different content return a conflict. List and history endpoints use their documented filters and bounded paging; there is no single cursor format shared by every domain.

## Route families

| Area | Main routes |
|---|---|
| Session and household accounts | `/api/me`, `/api/login`, `/api/logout`, `/api/password`, `/api/members`, `/api/members/profile`, `/api/members/status`, `/api/members/password/reset`, `/api/sessions`, `/api/sessions/list`, `/api/sessions/revoke`, `/api/invitations`, `/api/invitations/redeem`, `/api/parent-pin`, `/api/profiles/switch` |
| Today and notifications | `/api/dashboard`, `/api/dashboard/preferences`, `/api/dashboard/display-preferences`, `/api/notifications`, `/api/notifications/preferences`, `/api/notifications/{id}/read`, `/api/reminders` |
| Calendar | `/api/calendar`, `/api/calendars`, `/api/calendar/export`, `/api/calendar/import`, `/api/calendar/subscriptions`, `/api/calendar/providers/{provider}/connect`, `/api/calendar/providers/{provider}/callback`, `/api/calendar/providers/{provider}/calendars`, `/api/calendar/providers/accounts/{id}` |
| Shopping and chores | `/api/shopping`, `/api/shopping/lists`, `/api/chores`, `/api/chores/history`, `/api/chores/routines/order`, `/api/chores/{id}/complete`, `/api/chores/{id}/steps/toggle`, `/api/chores/occurrences/{id}/review` |
| Rewards, recipes, meals and announcements | `/api/rewards`, `/api/rewards/{id}/request`, `/api/rewards/redemptions/{id}/review`, `/api/recipes`, `/api/recipes/{id}/favorite`, `/api/meals`, `/api/meals/groceries`, `/api/announcements`, `/api/announcements/{id}/ack` |
| Habits, allowance and inventory | `/api/habits`, `/api/habits/{id}/check`, `/api/allowance`, `/api/allowance/schedules`, `/api/inventory`, `/api/inventory/history`, `/api/inventory/{id}/stock` |
| Maintenance and vehicles | `/api/maintenance`, `/api/maintenance/templates`, `/api/maintenance/history`, `/api/maintenance/{id}/complete`, `/api/vehicles`, `/api/vehicles/history`, `/api/vehicles/services` |
| Budget | `/api/budget`, `/api/budget/report`, `/api/budget/archive-search`, `/api/budget/export`, `/api/budget/income`, `/api/budget/expenses`, `/api/budget/bills`, `/api/budget/targets`, `/api/budget/goals` |
| Six assistant | `/api/six` for local proposals, edits and confirmation-gated decisions |
| Devotional and emergency information | `/api/devotional`, `/api/devotional/plans`, `/api/devotional/progress`, `/api/devotional/notes`, `/api/devotional/prayers`, `/api/emergency` |
| Documents and photos | `/api/documents`, `/api/documents/search`, `/api/documents/targets`, `/api/documents/{id}/preview`, `/api/documents/{id}/download`, `/api/photos`, `/api/photos/search`, `/api/photos/display`, `/api/photos/preferences`, `/api/photos/{id}/thumbnail`, `/api/photos/{id}/image` |
| Compatibility and live updates | `/api/items`, `/api/items/{id}/complete`, `/api/summary`, `/api/events` (Server-Sent Events) |

The route list groups common paths; check the current server route registry and domain permissions before writing an integration. The legacy `/api/items` endpoints remain for alpha-client compatibility, but new clients should use the domain routes and should not depend on internal identifiers or undocumented response details.

## Private files

Document and photo delivery re-checks the authenticated member, household, role and record visibility for every request. File keys are opaque and stored outside public static directories. Responses are private and `no-store`; documents are sent as attachments unless the user explicitly opens the sandboxed same-origin preview. Image previews are sandboxed. PDF preview behavior depends on the browser's built-in viewer; the server does not render PDF pages or generate document thumbnails. Uploads have bounded size, extension and content-signature validation, but server-side antivirus scanning and full media decoding are not implemented. Search terms and document metadata are sent in request bodies rather than URLs.

## Legacy endpoints

`GET /api/health`, `GET /api/setup-state`, `POST /api/setup`, `POST /api/login`, and `POST /api/invitations/redeem` support first-run and authentication flows. `GET /api/me` reports the current session when present and does not select an identity from browser storage. The original task/shopping compatibility endpoints use the same authorization, version and household protections as the newer domain routes.
