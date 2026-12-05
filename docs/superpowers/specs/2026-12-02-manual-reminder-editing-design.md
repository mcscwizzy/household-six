# Manual Reminder Editing Design

## Intent and scope

Let authorized adults edit household-created reminders and let children edit only their own low-risk personal reminders. Existing source-linked jobs remain editable through their owning calendar, chore, meal, budget, inventory, property-care, devotional, or announcement record.

## Constraints and anti-goals

- Keep SQLite persistence, household scoping, the existing scheduler, and the current visual identity.
- Require a mutation ID and expected version; preserve audit receipts and conflict behavior.
- Preserve already delivered notification history. Reset bounded retry state when an active manual reminder is revised.
- Do not add provider delivery, database changes, or an edit path for generated reminders.

## Approaches

1. **Update manual reminders in place (selected):** preserves the reminder ID, notification history, recipients, and scheduler identity; generated jobs stay source-owned.
2. Cancel and recreate: reuses existing operations but changes identity, complicates history, and can create duplicate reminders after a lost response.
3. Edit any active reminder: simpler UI, but lets manual edits fight with source reconciliation and risks stale property or financial reminders.

The in-place edit best fits the current versioned reminder table and the rule that each source module owns its generated jobs.

## Builder decisions

- Adults may edit any active manual reminder in their household and choose active, non-display household recipients.
- Children may edit only reminders they created, may select only their own profile, and remain limited to chore, routine, habit, and meal categories.
- A stale version returns the existing 409 conflict; a foreign-household or unauthorized child target uses the generic not-found response.
- Editing an active schedule updates title, details, category, due time, recurrence, interval, and recipients atomically; delivery remains in-app.
- The serialized view exposes a boolean editability flag rather than internal source keys, and a child form always submits the child's own ID.
