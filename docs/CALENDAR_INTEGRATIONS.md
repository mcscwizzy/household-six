# Calendar integrations

Household Six supports local calendar records with authenticated iCalendar import and export. Import accepts 1–100 events up to 128 KB, including daily through yearly recurring masters, skipped dates, and detached `RECURRENCE-ID` modified occurrences. Exports include timezone definitions, event categories, and the household calendar name in `X-HOUSEHOLD-SIX-CALENDAR`; unknown imported calendar names are assigned to Family. Unsupported recurrence-range edits and exception-only feed updates fail closed. See [feature parity](FEATURE_PARITY.md) for current status.

File import and export provide manual exchange. Pull-based ICS subscriptions, CalDAV, Google Calendar, Microsoft Outlook, iCloud/EventKit, provider credentials, synchronization status and conflict resolution are not implemented. These optional integrations are disabled for ordinary local use and require a later provider-specific design and credentials; local calendar use requires no external account.
