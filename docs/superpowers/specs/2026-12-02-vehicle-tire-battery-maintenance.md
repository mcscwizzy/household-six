# Vehicle tire and battery maintenance

## Intent

Give adults direct, clearly named ways to record tire and battery service for a household vehicle and set local date or odometer reminders. The existing vehicle service form already records service date, odometer, costs, notes and user-selected intervals.

## Goals and constraints

- Keep records household-scoped and adult-managed through the existing vehicle service API.
- Make tire and battery actions easy to find from each vehicle card.
- Let the adult choose the due date or interval; do not assume a manufacturer interval or contact an external service.
- Reuse existing service history, costs, odometer tracking and reminder generation. Add no migration or provider dependency.
- A quick action opens an editable form only; no service record or reminder exists until the adult saves it.

## Approaches

- **Recommended:** Add tire and battery quick actions that open the existing form with an editable service label and the current date/mileage/reminder fields. This uses the existing role checks and source-linked reminder path without duplicating vehicle data.
- Add dedicated tire and battery tables and new reminder code. This would duplicate the service ledger and require a migration without a user requirement for extra tire or battery fields.
- Keep the single generic action. This already permits these records but does not expose the workflows clearly.

The recommended reuse is the implementation choice because it satisfies the requested workflows while preserving the current data model and avoiding guessed intervals.

## Acceptance

- Adults see separate tire and battery actions; child and display roles do not.
- Each action opens the existing editable form with a sensible service label and no preselected due interval.
- Saving creates a normal household-scoped service record and synchronizes its existing date/mileage reminders.
- Browser flows and service tests cover both categories; saved records appear in service history.
