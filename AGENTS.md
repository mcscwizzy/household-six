# Household Six repository notes

- Keep household data local and do not add analytics or external identity dependencies.
- All reads and writes must include server-side household scoping. Treat the browser as untrusted.
- Validate request bodies, keep errors generic, and avoid logging identifiers or private content.
- Do not claim full feature parity or physical NAS/iPhone verification without evidence.
- The approved continuation architecture is Python + FastAPI/Uvicorn + SQLite/WAL + SQLAlchemy/Alembic, modular JavaScript, IndexedDB, SSE, and optional Ollama/MCP. See `docs/adr/0001-approved-runtime-and-data-store.md`.
- FastAPI/Uvicorn is the web runtime. Keep SQLite on local storage and avoid PostgreSQL, Redis, hosted infrastructure, or another parallel architecture.
- Preserve alpha household IDs, users, password hashes, timestamps, assignments, and reward ledger records in additive, versioned migrations.
- Offline storage is default-deny for household data. Only member-keyed, minimal completion intents may be persisted; never infer the active identity from browser storage.
- Role checks, household scoping, expected versions, and idempotency must be enforced server-side.
- Run `python3 -m unittest discover -s tests -v` and `python3 -m compileall -q app tests scripts` after service changes.

## Current continuation facts

- The current branch adds additive database migrations through version 19. Preserve the original household identifiers and all existing user, password, timestamp, assignment, mutation receipt and reward ledger data.
- Account administration supports profile name/color/avatar edits, disable/reactivate, administrator-assisted password reset, self session management, owner/administrator member-session listing and revocation, expiring one-use local invitations, managed child profiles, parent PIN protection and per-session shared-device profile switching. Admin access is never assignable through invitations, and managed profiles cannot sign in directly.
- Home maintenance and vehicle service records are local, adult-managed modules. Templates are inert until explicitly saved. Upcoming due dates appear in Today for adult roles. General reminder delivery remains unfinished.
- The manual budget is restricted to owner/admin/adult roles. Store amounts as integer cents, keep it separate from allowance, and never cache its records in the PWA.
- Devotional entries and plans are adult-managed; reading progress, private notes and prayer requests are member-scoped. Store only scripture references and text entered by the household. Scheduled devotional reminders are not implemented.
- Emergency contacts, utility shutoffs, procedures and household-provided medical notes are adult-only, household-scoped database records. Do not show them on display sessions or cache them in the browser.
- Document files live outside public static directories. Adults manage uploads; child accounts can read only household-scoped documents; display accounts have no document access; medical category files must remain adult-only. Files use opaque generated names, size/type/signature checks, per-file authorization, private/no-store delivery, attachment downloads and sandboxed image previews. PDF inline rendering, AV scanning and thumbnails are not implemented. Keep document metadata and search terms out of request URLs and access logs.
- Backups include the SQLite snapshot, every database-matched document file and an allowlisted non-secret configuration snapshot. Check database integrity, file hashes and restore destination safety. Never overwrite the live data directory.
- Browser smoke coverage is `npm run test:e2e`; the local suite exercises Chromium and WebKit at common phone, tablet and desktop widths. Physical iPhone, iPad and NAS acceptance must be reported separately.
- Keep feature and security documentation explicit about partial work. Do not describe the branch as Household Six v1.0 or as production-ready until the full acceptance checklist is met.
