# Changelog

## Unreleased

- Continued from the FastAPI/Uvicorn + SQLite/WAL baseline on `feat/operation-homefront`; PR #1 remains open and unmerged.
- Added an explicit owner, administrator, adult, child and read-only display permission matrix and additive account fields for member avatars, managed-profile markers and device sessions.
- Added household-scoped profile edits, account disable/reactivation, administrator-assisted password reset, session revocation and owner/administrator session listing.
- Added maintenance assets/schedules and completion history, inert editable home-maintenance templates, exact-cent costs, seasonal/recurring dates, household assignments and Today reminders.
- Added vehicle profiles for gasoline, diesel, hybrid and electric vehicles, odometer/service history, mileage and date intervals, registration dates, costs and Today reminders.
- Added an adult-only manual budget with monthly income, recurring bills and payments, exact-cent expenses, category targets, savings goals, six-month comparisons and CSV export. Allowance remains separate.
- Expanded Chromium/WebKit UI coverage for account administration, property-care screens, responsive widths and signed-out offline reload. Added the new app module to the versioned PWA shell cache.
- Added migration 015 for household-scoped budget records, with exact integer-cent storage, scoped HTTP routes, export cache restrictions and adult-only authorization.
- Kept the v1.0 release candidate unprepared: invitations, parent PIN/profile switching, documents, emergency records, expanded budgeting, devotional/prayer, photos, durable reminders, provider integrations and other feature gaps remain. No physical NAS/iPhone verification is claimed.
