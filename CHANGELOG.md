# Changelog

## Unreleased

- Continued from the FastAPI/Uvicorn + SQLite/WAL baseline on `feat/operation-homefront`; PR #1 remains open and unmerged.
- Added an explicit owner, administrator, adult, child and read-only display permission matrix and additive account fields for member avatars, managed-profile markers and device sessions.
- Added household-scoped profile edits, account disable/reactivation, administrator-assisted password reset, session revocation and owner/administrator session listing.
- Added migration 019 for local one-use invitations, durable parent-PIN lockout state and session links for managed profiles. Invitations cannot grant administrator access; managed child profiles cannot sign in directly. Adult profile switching is PIN-protected, household-scoped and limited to the current session; successful switches rotate CSRF credentials.
- Added account UI and service/HTTP coverage for invite creation, revocation and claim; managed profile creation; parent PIN setup, lockout and switching; and cleanup of sessions linked to disabled or reset adult accounts.
- Added maintenance assets/schedules and completion history, inert editable home-maintenance templates, exact-cent costs, seasonal/recurring dates, household assignments and Today reminders.
- Added vehicle profiles for gasoline, diesel, hybrid and electric vehicles, odometer/service history, mileage and date intervals, registration dates, costs and Today reminders.
- Added an adult-only manual budget with monthly income, recurring bills and payments, exact-cent expenses, category targets, savings goals, six-month comparisons and CSV export. Allowance remains separate.
- Added family and private user-authored devotional entries, editable reading-plan content at creation, per-member completion progress and private notes, and family/private prayer requests with answered tracking. No Bible translation is bundled; scheduled devotional reminders still require the general reminder scheduler.
- Added migration 016 for devotional entries, plans, per-member progress, private notes and household prayer records. Added server role checks, household and creator visibility filters, mutation receipts, HTTP coverage, and responsive Chromium/WebKit flows.
- Added adult-only emergency records for emergency/trusted contacts, utility shutoff instructions, procedures and household-provided allergy/medical information. Added validation, optimistic versions, mutation receipts and household scoping in migration 017; records are excluded from child/display routes and browser caches.
- Added emergency information navigation, create/edit/archive forms and responsive Chromium/WebKit flows across the required widths.
- Added migration 018 and authenticated local PDF/PNG/JPEG/WebP document storage. Adults manage uploads; child access is limited to household-scoped files; medical documents are forced to adult-only access. Metadata search, image previews, downloads and links to household events, maintenance and vehicles are available. Files use generated names, bounded sizes, content/signature checks, per-document authorization and storage outside static directories.
- Kept document metadata and search terms in request bodies rather than URLs. Image previews receive a route-specific sandbox CSP and no-store headers; PDFs are downloads. Added backup/restore of document files and an allowlisted configuration snapshot, with SQLite/file consistency checks and safe path validation.
- Added document service, live HTTP, backup/restore and Chromium/WebKit tests. The latest account-enabled screenshots are saved under the ignored `artifacts/homefront-accounts-final-verified/` directory.
- Verified Compose migration 019 restart persistence and a restore into a separate named volume; the restored volume passed SQLite integrity and preserved the task, document bytes/hash and configuration snapshot.
- Bound document-upload mutation receipts to the SHA-256 of the file bytes, so reusing an upload operation ID with altered content returns a conflict.
- Expanded Chromium/WebKit UI coverage for account administration, invitations, managed child switching, property-care screens, responsive widths and signed-out offline reload. Added the new app module to the versioned PWA shell cache.
- Added migration 015 for household-scoped budget records, with exact integer-cent storage, scoped HTTP routes, export cache restrictions and adult-only authorization.
- Kept the v1.0 release candidate unprepared: photos, durable reminders, provider integrations and other feature gaps remain. Devotional reminders and additional plan editing remain incomplete. No physical NAS/iPhone verification is claimed.
