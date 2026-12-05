# Budget obligation reminders

## Intent

Give adults a durable in-app reminder for each active budget bill, so upcoming obligations remain visible after restart and follow bill edits, payment, or archive actions.

## Goals and constraints

- Create one household-local 9 a.m. reminder from each active bill's `due_on` date.
- Deliver only to active owner, administrator, and adult profiles.
- Reconcile the reminder in the same SQLite transaction as create, update, pay, or archive.
- Backfill active bills already stored when the application starts, without duplicating an existing source reminder.
- Keep amounts and bill details out of child/display inboxes. The title may use the bill name because only adults receive it; the body stays generic.
- Preserve existing source reminders and use the source key `budget.bill:<bill id>` for deduplication.
- Use existing durable reminder storage and the current supported category constraint; expose the bill-specific category through the API and notification payload without a database rebuild.
- Keep user-created reminder categories unchanged; `budget.obligation` is generated only from a bill source.

## Approaches

1. **Use the existing source-linked reminder service (selected).** Reconcile during the bill's existing transaction, target adult roles, and derive the public category from the source key. This reuses restart recovery, quiet hours, read states, and deduplication without a schema migration.
2. Add a separate budget-obligation queue and worker. This duplicates durable scheduling, retry, inbox, and restart behavior already supplied by notifications.
3. Require adults to create bill reminders manually. This can drift from edits and payments, and does not satisfy automatic upcoming-obligation reminders.

The first approach best fits the existing code and avoids rewriting the constrained reminder table or risking existing notifications.

## Behavior

- Bill create and update create or reconcile the 9 a.m. household-local reminder.
- Application startup reconciles active bills created before this feature was added.
- Recurring bill payment moves the reminder to the next due date; one-time payment and archive cancel it.
- An unchanged source signature leaves the scheduled occurrence stable.
- Active adults only are stored as recipients. The reminder remains absent from child and display records.
- The generic reminders API cannot accept `budget.obligation` as a user-created category.

## Acceptance

- Service tests cover source creation, edits, monthly advancement, cancellation, exact-once delivery, adult-only recipients, and cross-household isolation.
- Runtime tests cover private inbox visibility and rejection of attempts to create the generated category manually.
- Existing Python, browser, and Compose regression workflows continue to pass.

## Remaining to the builder

Update the budget service, notification serialization/delivery, notification label, and focused tests. No schema migration or external service is required.
