# Configurable Today sections

## Intent

Let each signed-in household member choose which sections appear on their Today dashboard, with defaults matching the current dashboard.

## Requirements

- Preferences are stored server-side, scoped to the authenticated member and household, and never accept a target member ID from the client.
- Owner, administrator, adult and child roles can read and update only their own preferences. Read-only display accounts cannot update them.
- The app accepts only a fixed allowlist of section IDs, rejects malformed/duplicate input, and uses expected-version checks for writes.
- A fresh account sees all currently supported sections. Existing users receive this behavior without a migration backfill.
- Preferences configure visibility only; dashboard data queries and their role/household authorization do not change.
- The UI can restore defaults and explain that preferences follow the signed-in profile across devices.

## Sections

`appointments`, `upcoming`, `meals`, `chores`, `overdue`, `unscheduled`, `maintenance`, `vehicles`, `shopping`, `rewards`.

## Non-goals

- Reordering Today sections, editing widget content, or configuring the separate read-only wall display.
- Offline preference caching.

## Storage and API

Add one row per member in `dashboard_preferences` with household ID, ordered `visible_sections`, version and update timestamp. Add `GET /api/dashboard/preferences` and `PUT /api/dashboard/preferences`; the update accepts `visibleSections`, `expectedVersion`, `mutationId` and CSRF protection. Include the member's current preference object in `/api/dashboard` for rendering.

## Acceptance

- Migration tests preserve existing records and upgrade to the next schema version.
- Service and HTTP tests cover default preferences, strict validation, expected-version conflicts, self-scope and role denial.
- Browser tests save a custom selection, verify hidden sections disappear, and restore all defaults in Chromium and WebKit.
- Existing Python and browser suites continue to pass.
