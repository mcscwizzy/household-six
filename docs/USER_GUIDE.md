# User guide

1. Open the local HTTPS site and create the household owner on the first-run screen.
2. Sign in with the local username and password. The account does not use an outside identity provider.
3. Use the bottom navigation for Today, Calendar, Tasks, Meals and More. Tap **+** or **Add** to save an event, task, meal, shopping entry, recipe, inventory item, reward, or announcement.
4. An owner or admin can add member profiles under More → Members. Child profiles do not need an email. An adult profile needs a password to sign in.
5. Mark a task or list entry complete with its check button. A task with points assigned to a member adds those points exactly once.
6. Adults can schedule chores from Tasks → New chore. Add optional checklist steps one per line; an assigned member checks each step before checking off the chore. Adults can edit the schedule, while a checklist already started for an occurrence keeps its original steps. In Tasks, choose **Reorder routines** to set the household order and local reminder time for morning, anytime and bedtime chores. Defaults are 08:00, 09:00 and 19:00; edits update active chore reminders. During a spring daylight-saving gap, a reminder moves forward to the first valid minute.
7. Create a habit from More → Habits. Habits default to every day; choose **Selected weekdays** or **Every N days** to set a schedule. Interval habits repeat from their selected household-local start date. A check-in is available only on a scheduled day, and rest days do not break the streak. Consecutive streaks unlock badges at 7, 30 and 100 scheduled check-ins.
8. More → Settings changes appearance or password. Household records are not cached in the browser. A completion may be queued only within the authenticated member's current browser context; offline reload is signed out. Signing out clears that member's pending completion intents.

## Today dashboard

Open More → Settings and adjust **Today dashboard sections** to hide sections you do not use. Use the up and down buttons to arrange the full section order. Save to keep visibility and order with your signed-in profile across devices, or choose **Restore defaults** to reset both. Children may change only their own dashboard. These preferences are stored on the household server and are not available offline.

Adults can also configure **Household display** in More → Settings. Choose among the existing appointment, chore, meal, pinned-announcement and photos widgets; toggle clock and date overlays; and set optional display and quiet-hour windows in the household timezone. Start/end windows can cross midnight. During quiet hours or outside display hours the display shows the selected overlays as a screensaver, or a blank screen if the screensaver is disabled. Open More → Photos to create albums, upload PNG/JPEG/WebP photos and MP4/WebM videos, add captions, mark favorites and choose household or adult visibility. Videos are limited to 25 MB; the browser creates a small poster image and the server stores the original for direct playback without transcoding. Only household-visible photos individually approved for display appear on the wall. Adults can set slideshow timing and sequential or randomized order. Photos are stored privately on the household server and are not cached by the browser. Video playback depends on the device browser and has not been verified on a physical iPhone. iOS may limit screen wake and fullscreen behavior.

## Allowance

Adults can create weekly or monthly allowance credits from More → Allowance by choosing a member, amount and first credit date. Scheduled credits use exact cents and appear in the existing allowance ledger. Monthly credits stay anchored to the selected day (for example, a schedule set for the 31st runs on the month's last day when needed, then returns to the 31st). Adults can cancel a schedule; it does not delete earlier ledger entries. If a beneficiary account is disabled, scheduled dates are skipped without backpay. Children can see only their own schedules and allowance balance; display profiles cannot access allowance records.

## Announcements

An announcement is household-wide by default. When publishing or editing one, adults can select active member profiles; child accounts see household-wide announcements and notices addressed to them, while read-only display sessions see household-wide notices only. If an addressed account is disabled, its saved audience is retained when editing. The form offers an explicit control to remove unavailable recipients; clearing the last recipient makes that notice household-wide. Publishing queues a generic in-app notification for each active non-display audience member; it does not include the announcement text. Archiving cancels notifications that are still pending.

## Reminders and notifications

Open More → Reminders & notifications to create a one-time or repeating reminder. Adults can choose active household members; children can create only personal chore, routine, habit or meal reminders. Active budget bills also create persistent 9 a.m. household-local due alerts for adults; editing or paying a bill updates the next due date and archiving it cancels the pending reminder. Chores alert at the saved morning, anytime or bedtime time; habit check-ins and planned meals use persistent 9 a.m. household-local alerts on their due dates. Chore or reward requests that need adult review alert active adults. Choose the date and time in the device's local timezone for manual reminders. Each member can set their own quiet hours, timezone and in-app notification preference. Inbox items appear when available and have separate read states for each member. Delivery is local to the signed-in app; background web push is not configured.

Calendar events also create a persistent in-app reminder for their next valid occurrence: timed events alert 15 minutes before start, and all-day events alert at 9 a.m. household-local time. An assigned event alerts its assignee; an unassigned event alerts active non-display members. Event edits, deletions, imports and recurrence exceptions update the reminder automatically.

## Documents and emergency information

Adults can open More → Documents and upload a PDF, PNG, JPEG or WebP file up to 10 MB. Choose whether the file is visible to household members or adults only, then optionally attach it to an event, maintenance schedule or vehicle. Medical-category files are always adults-only. Children can read only household-scoped documents; read-only display profiles cannot access documents. Images have a protected in-app preview. PDFs download as attachments for viewing in a trusted local app.

Files are stored on the household server, outside the public static site. Keep the data volume and backups private. More → Emergency information is adult-only and holds household-entered emergency contacts, trusted contacts, shutoff instructions, procedures and allergy/medical notes. Neither module appears on the wall display or the offline cache.

The calendar, recipes, inventory and rewards still have gaps against the full Operation Homefront requirements. See [feature parity](FEATURE_PARITY.md) and [known limitations](KNOWN_LIMITATIONS.md).
