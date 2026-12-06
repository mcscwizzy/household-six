# Budget obligation reminders implementation plan

## Tasks

1. **Prove desired reminder behavior with service tests.** Assert startup backfills existing active bills idempotently, a bill creates an adult-only source reminder in household time, bill edit updates it, recurring payment advances it, and one-time payment/archive cancels it. Verify delivery is idempotent and children receive nothing. Run the new tests and confirm the intended failures.
2. **Connect bill mutations and startup to durable reminder reconciliation.** Add budget helpers using `notifications.sync_date_reminder`; call them before transaction commit on create, edit, payment, and archive, and reconcile existing active bills before starting the worker. Derive household timezone server-side and keep amount data out of reminder text.
3. **Expose the generated category safely.** Map budget source reminders to `budget.obligation` in adult reminder reads and delivered notifications. Add its UI label without adding it to user-creatable categories; test rejection of manual creation.
4. **Verify and document.** Run focused service/runtime tests, full Python regression and compileall, browser suite in Chromium and WebKit, and a disposable Compose restart check if the environment supports it. Update status and limitation docs with measured results.

## Review focus

- Recipients must be selected by server-side active role and household scope.
- Reminder reconciliation must share the bill transaction so a failure rolls back both changes.
- Mutation replay must not create duplicate reminders or payments.
- No amount, payment, or category note may leak into a child/display notification.
