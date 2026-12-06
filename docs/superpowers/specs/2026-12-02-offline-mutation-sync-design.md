# Offline Mutation Synchronization Design

## Intent

Make the existing offline completion queue understandable and safe to resume after connectivity or session loss. Queue only the minimal completion intent already supported by the app; never cache credentials, form contents, restricted records or an inferred active identity.

## Goals

- Bind each queued completion to both the authenticated household and member.
- Keep its stable operation ID, target item ID and expected version so server idempotency and stale-write checks still apply.
- Show durable states for waiting, syncing, retrying, reauthentication, conflict and exhausted retries.
- Retry transient failures at most three times. Keep conflicts and exhausted work visible until the member cancels it.
- Check the server session and both identity fields before replay; after reauthentication, replay only for the exact same household and member.
- Preserve explicit cancel behavior and ensure another signed-in profile cannot see or replay a queued operation.

## Non-goals

- Queue arbitrary edits, financial records, emergency data, documents or assistant proposals.
- Store authentication cookies, CSRF tokens, task titles, notes or raw server error messages in IndexedDB.
- Change the trusted-device encrypted read-only snapshot or its default-deny policy.
- Add server workers, schema migrations or multi-process coordination.

## Constraints

- Keep FastAPI/Uvicorn, SQLite/WAL and the existing vanilla JavaScript/PWA architecture.
- The authenticated server response supplies identity; IndexedDB may only be queried by the current `householdId` and `memberId`.
- One queued operation uses one stable UUID as its server mutation ID and is protected by the original `expectedVersion`.
- Explicit user sign-out may clear that member's queue. A server 401 pauses queued work for reauthentication; matching identity after sign-in is required before replay.

## Approaches

1. **Extend the existing IndexedDB queue (selected).** Add a compound household/member scope and durable status fields, then improve the existing replay and review UI. This preserves the small local-only queue and server mutation receipt path.
2. **Move offline intents to a server-side pending table.** This cannot accept intents while disconnected and would require a schema migration and a new authenticated submission path.
3. **Queue arbitrary offline form edits.** This conflicts with the repository's default-deny/minimal-intent policy and would widen conflict and privacy risks.

The first approach is selected because the user requested a bounded completion queue and the app already has an idempotent, version-checked completion endpoint.

## Behavior

- A queued row contains only household ID, member ID, item ID, mutation/operation UUID, expected version, attempt count, next attempt time, state and a small fixed outcome code.
- The compound scope index is the only query used to list/replay operations. A legacy row without a household is upgraded only while an authenticated server identity is available and only when its stored member ID exactly matches that identity; rows without a stable member or mutation ID remain failed and are never replayed.
- On reconnect, the client calls `/api/me`; it must match both the current member and household before a queued request is sent.
- Interrupted `syncing` rows recover to `pending` only at authenticated startup/login, never during ordinary queue reads while a request may still be active.
- A 401 marks the operation as awaiting reauthentication and returns to sign-in without deleting the intent. A later matching login can resume it.
- Network and 5xx failures receive bounded exponential retry. After the third failure, state becomes `failed` and stays reviewable until cancellation.
- 403, 404, 409 and 422 responses become durable `conflict` outcomes; no stale request is silently dropped or retried. The UI explains that the member should refresh and submit again after cancelling.
- Successful replay removes the row. Explicit cancellation removes the row and refreshes the affected household view.
- The signed-in UI displays each operation's durable state and available cancel action. It never displays queued rows to a different identity.

## Acceptance

- Chromium and WebKit verify scope binding, no credential or record text in IndexedDB, cancel, successful replay, retry exhaustion, stale conflict retention, sign-in after 401, and no queue disclosure/replay to another household.
- Existing offline-vault, auth, completion, idempotency and revision/SSE tests continue to pass.
- Standard Python suite, browser suite, compileall, JS checks and diff validation pass.
