# Calendar integrations

Household Six supports local calendar records with authenticated iCalendar import and export. Import accepts 1–100 events up to 128 KB, including daily through yearly recurring masters, skipped dates, and detached `RECURRENCE-ID` modified occurrences. Exports include timezone definitions, event categories, and the household calendar name in `X-HOUSEHOLD-SIX-CALENDAR`; unknown imported calendar names are assigned to Family. Unsupported recurrence-range edits and exception-only feed updates fail closed. Core calendar use needs no provider account or internet access.

## Read-only subscriptions

Optional subscriptions are adult-managed and disabled by default. Public HTTPS iCalendar feeds use `CALENDAR_ICS_SUBSCRIPTIONS_ENABLED=true`. CalDAV uses `CALENDAR_CALDAV_ENABLED=true` and a persistent 32-byte hex `CALDAV_CREDENTIALS_KEY`, generated with `openssl rand -hex 32`. Keep secrets in a protected `.env` or secret store outside the backup archive. CalDAV discovery follows DAV principal and calendar-home-set properties on the explicitly entered HTTPS origin; direct collection URLs remain supported. Username and app password are encrypted in SQLite and are never returned to the browser after saving.

### iCloud Calendar through CalDAV

The optional iCloud path uses the existing generic, read-only CalDAV integration; Household Six does not use a separate iCloud API or Apple OAuth flow. Apple classifies an iCloud calendar as a [CalDAV calendar](https://developer.apple.com/documentation/eventkit/ekcalendartype/caldav). Use the Apple Account email and an app-specific password. Apple requires two-factor authentication to generate app-specific passwords and documents their creation at [account.apple.com](https://support.apple.com/en-us/102654). In the Household Six calendar form, enter the HTTPS CalDAV address for the account and use **Find calendars on this server** to discover the event collections. The address remains user-supplied; Apple’s general third-party account guide directs users to the account provider for manual server details rather than publishing a fixed endpoint ([Apple Calendar account setup](https://support.apple.com/guide/calendar/add-calendars-and-calendar-accounts-icl4308d6701/mac)).

Credentials are encrypted in the local database and the source remains read-only. iCloud CalDAV has synthetic protocol coverage only; no real Apple account has been used to verify discovery, authentication, recurrence behavior or sync reliability. Treat live iCloud compatibility as unverified until household acceptance.

Google Calendar and Microsoft Outlook can also be connected as read-only sources. Each provider is independently disabled by default. Register the exact callback URI `https://<APP_URL-host>/api/calendar/providers/google/callback` or `https://<APP_URL-host>/api/calendar/providers/microsoft/callback`; `APP_URL` must be the trusted household origin with no path. For local development, an HTTP callback is accepted only on loopback. Enable the provider and set its client ID and client secret in `.env`:

```dotenv
CALENDAR_GOOGLE_ENABLED=true
GOOGLE_CALENDAR_CLIENT_ID=...
GOOGLE_CALENDAR_CLIENT_SECRET=...
CALENDAR_MICROSOFT_ENABLED=true
MICROSOFT_CALENDAR_CLIENT_ID=...
MICROSOFT_CALENDAR_CLIENT_SECRET=...
CALENDAR_PROVIDER_CREDENTIALS_KEY=<64 hex characters>
```

Generate `CALENDAR_PROVIDER_CREDENTIALS_KEY` with `openssl rand -hex 32`. Register Google as a web application, enable the Google Calendar API, and allow the exact callback URI. Register Microsoft as a web platform redirect URI and grant delegated `Calendars.ReadBasic` plus `offline_access`. Household Six requests Google `calendar.readonly`; neither integration requests write access. Google documents its read-only scope and event listing in the [Calendar API reference](https://developers.google.com/workspace/calendar/api/v3/reference/events/list?hl=en). Microsoft documents the [calendarView endpoint](https://learn.microsoft.com/en-us/graph/api/user-list-calendarview?view=graph-rest-1.0) and [delegated permission model](https://learn.microsoft.com/en-us/graph/permissions-reference).

The authorization-code flow uses PKCE and a short-lived, one-use state bound to the initiating adult's session and household. Access and refresh tokens are AES-GCM encrypted in SQLite with account/household/provider-bound authentication data. The encryption key and client secrets are excluded from backups; store them separately and restore the original values before reusing saved connections. Rotating or losing the key requires reconnecting the provider. One account per provider per household is supported. Remove that provider's subscriptions before disconnecting its account. Disconnect removes the local token record; revoke the app grant in the provider's account settings separately if you want to end provider-side authorization immediately.

Choose a connected provider calendar in the subscription form. Household Six imports a bounded snapshot over a moving window from 365 days in the past to 730 days ahead, up to 5,000 events per refresh. Imported events are read-only; edits, conflict resolution and provider writeback are not implemented. Automatic sync is bounded and uses `CALENDAR_ICS_POLL_SECONDS` when the existing subscription worker is enabled. Provider access requires outbound HTTPS; local calendars remain available without it. Provider flows and responses have synthetic transport, HTTP and Chromium/WebKit coverage, but no real Google or Microsoft account credentials were used, so live consent, refresh and provider-specific tenant behavior still need household acceptance.

## Network and processing limits

ICS, CalDAV, Google, and Microsoft requests use HTTPS on port 443 only, reject redirects, validate public DNS answers and pin a vetted address while retaining TLS hostname checks. Each request has a five-second deadline and a 512 KiB response ceiling. Feed parsing is capped at 5,000 events. CalDAV XML must be UTF-8 and declarations/entities are rejected. Reconciliation is read-only and serialized in the single application process. Feed URLs, CalDAV credentials, OAuth tokens, encryption keys, and backups are sensitive; URLs and credentials are omitted from API response bodies and the application has HTTP access logging disabled. Providers return a short-lived authorization code and state in the callback query string. Configure any reverse proxy/NAS access logs to omit or redact query strings for `/api/calendar/providers/*/callback`; if the proxy cannot do that, leave provider OAuth disabled.

These integrations require outbound internet access and are opt-in. There is no bidirectional sync, conflict handling, iCloud OAuth adapter, or provider writeback. See [feature parity](FEATURE_PARITY.md), [security](SECURITY.md), and [known limitations](KNOWN_LIMITATIONS.md) for acceptance evidence and remaining limits.
