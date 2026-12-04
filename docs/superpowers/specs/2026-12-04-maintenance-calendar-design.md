# Property Maintenance Calendar Integration

## Intent

Show household maintenance due dates in Calendar as well as the existing adult Today maintenance section. The calendar is a date-oriented overview; maintenance completion, edits, cost and instructions stay in the maintenance module.

## Existing design

`app/property_care.py` owns active schedules and advances a recurring schedule when its current due occurrence is completed. `app/calendar_service.py` renders persisted calendar events and is also called by dashboard, Six, MCP and the calendar HTTP API. The `/api/calendar` response feeds the calendar UI and opt-in offline snapshot.

## Approaches

1. **Derived read-only overlay (chosen):** add the active schedule's current `due_on` as a synthetic all-day calendar entry at read time. No migration or duplicate event is created. The calendar HTTP endpoint opts in; internal dashboard, assistant and MCP reads keep their existing data shape. The overlay appears in the household's default Family calendar, uses the maintenance category, follows the member filter, and exposes no costs, notes or instructions.
2. **Persist a mirrored calendar item:** create/update/archive a second row whenever the schedule changes. This duplicates state, requires migration and transactional reconciliation, and risks reminders or external synchronization acting on a synthetic row.
3. **Merge a separate maintenance request in the browser:** this splits calendar range, category, member and calendar filtering across two APIs and makes offline snapshots/UI state harder to reconcile.

The derived overlay is selected because the schedule remains the sole source of truth and the current due date already advances only when the family records completion.

## Goals

- Show each active, unarchived household schedule's next due date as a read-only all-day Family calendar item.
- Preserve household scope and assigned-member filtering.
- Keep item text minimal: schedule title and assigned member/color; omit costs, notes, location and instructions.
- Keep calendar writes, iCalendar export and provider synchronization limited to persisted calendar events.
- Preserve the existing Today maintenance section, adult-only property maintenance API, reminders and database schema.

## Non-goals

- Forecast occurrences beyond the schedule's current `due_on`; the next occurrence is calculated after completion.
- Add maintenance-specific calendar reminders; the existing source-linked maintenance reminder remains authoritative.
- Add vehicle service entries to Calendar in this change.
- Change role permissions or add a database migration.

## Validation

Service and live HTTP tests will verify date-range inclusion, default-calendar and assignee filters, same-household isolation, read-only response shape, omitted sensitive fields, unchanged ICS export, and no overlay in dashboard-internal calendar reads. A JavaScript view test will verify the maintenance category and absence of edit controls. The feature matrix, requirements and changelog will be reconciled with the resulting behavior.
