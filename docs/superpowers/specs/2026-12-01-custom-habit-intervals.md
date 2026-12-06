# Custom habit intervals

## Goal

Let a household member schedule a habit every N days while retaining existing daily and selected-weekday behavior.

## Behavior

- Add an `interval` frequency with an integer interval of 2–52 days and a household-local start date.
- The start date is the first due date. Later due dates stay anchored to that date, including after missed check-ins.
- A check-in is accepted only on a due date. Streaks count consecutive scheduled check-ins, not calendar days.
- One source-linked 9 a.m. reminder follows the anchored schedule and the existing member preference, quiet-hour, retry and deduplication behavior.
- Editing the interval/start date resynchronizes the existing reminder; archiving cancels it.
- Daily and selected-weekday records retain their existing stored meaning and behavior.

## Acceptance

Tests cover due-date arithmetic, non-due rejection, interval streaks, reminder persistence/reconciliation, invalid intervals and dates, and alpha migration preservation.
