# Persistent authentication rate limits

## Goal

Keep the existing login and invitation attempt limits effective across application restarts while staying on the household's local SQLite database.

## Behavior

- Failed login attempts use a 10-minute window, blocking a normalized username after 8 failures and a client address after 24.
- Invalid invitation claims use the same window, blocking a code after 5 failures and a client address after 20.
- Successful login clears the username bucket; invitation success does not change existing behavior.
- Persist only namespaced SHA-256 bucket digests, counts, window timestamps and block timestamps. Do not persist raw usernames, IP addresses or invitation codes. The unkeyed digest is pseudonymization, not encryption.
- Apply counter changes under SQLite `BEGIN IMMEDIATE`. Delete expired buckets. Keep at most 10,000 active buckets; when full, reject unseen buckets until an expired bucket is available, while preserving existing counters.
- Keep generic HTTP responses and existing failure delays. No external limiter or new service.
- Add a versioned, additive migration; existing household rows and identifiers remain unchanged.

## Acceptance

Tests prove restart durability, thresholds and bucket isolation, successful-login clearing, expiry/reset, hashed-only storage, capacity fail-closed behavior and alpha-database upgrade preservation.
