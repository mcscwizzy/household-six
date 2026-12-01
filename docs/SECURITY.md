# Security

- Use only behind trusted HTTPS for LAN access. The default Compose bind is loopback.
- The service hashes passwords with scrypt and stores only a SHA-256 digest of random session IDs and CSRF tokens.
- Cookies are HttpOnly and SameSite=Strict, and are marked Secure when `APP_URL` is HTTPS.
- Mutations validate Origin and a session-bound CSRF value. Database lookups for household records include the authenticated household ID.
- Server permissions are declared for owner, administrator, adult, child and display roles. The child role has a deliberately narrow set of chore, shopping, reward, personal routine, reading-progress, private-note, prayer and household-document read actions; display accounts have read-only display surfaces and cannot read devotional, emergency, budget or document records. Budget, property-care, emergency information, document management and family devotional management require adult permissions.
- Announcement audiences are stored per household. Adults can select active member profiles, child sessions see only household-wide notices or notices addressed to their own member ID, and display sessions see household-wide notices only. Target IDs are returned only to adults; generic item and summary routes use the same audience-filtered view. Targeting affects in-app visibility and does not create notification jobs.
- Only the owner can add an administrator. Administrators can add adult, child and display profiles; ordinary adults, children and display sessions cannot create members. This rule is enforced by the service as well as reflected in the form.
- Role matrix (all entries are enforced by the server):

  | Operation group | Owner | Administrator | Adult | Child | Display |
  |---|---:|---:|---:|---:|---:|
  | Read shared calendar, chores, meals, announcements, member directory and display | Yes | Yes | Yes | Yes | Yes |
  | Read shopping and rewards | Yes | Yes | Yes | Yes | No |
  | Read household inventory | Yes | Yes | Yes | No | No |
  | Edit own profile | Yes | Yes | Yes | Yes | No |
  | List/revoke own sessions and change own password | Yes | Yes | Yes | No | No |
  | Create/administer member accounts, invitations and other members' sessions | Yes | Yes, except owner accounts | No | No | No |
  | Set parent PIN or switch an adult session to a managed child | Yes | Yes | Yes | No | No |
  | Manage budget, maintenance, vehicles, emergency records, documents or family devotional content | Yes | Yes | Yes | No | No |
  | Perform limited child actions (own task, assigned chore, shopping, reward request, own habit/progress/prayer) | As household manager | As household manager | As household manager | Yes, within each domain rule | No |
  | Read own notifications and change own notification preferences | Yes | Yes | Yes | Yes | No |
  | Create household reminder / personal child reminder | Yes | Yes | Yes | Personal chore/routine/habit/meal only | No |

  The owner alone can create administrators. Managed profiles are child accounts with no direct sign-in; a linked adult PIN gates switching.
- Completion writes require a positive expected item version and a bounded unique mutation ID. A stale version returns a conflict; an exact replay is bound to household, actor, operation and entity through a receipt.
- Offline policy is default-deny for records: no household cache is stored in localStorage or IndexedDB. IndexedDB is limited to task completion intents keyed to the active member. An offline reload is signed out; these intents are not a strong encryption boundary and cannot guarantee revocation while disconnected.
- Profile edits, disable/reactivate, assisted password reset, member session listing and session revocation are household-scoped. Only owner/admin can manage another member; admins cannot manage owner accounts. Disabling or resetting a password revokes that member's sessions. Disabled accounts are rejected at session lookup.
- Household invitations use random single-use codes whose SHA-256 digests alone are stored. Codes expire after seven days, can be revoked by owner/admin, and cannot grant administrator access. Managed child profiles have no usable password login. An adult can switch one authenticated session to a managed child only after parent PIN verification; returning to the linked adult requires the PIN again. The session's CSRF token rotates on a successful switch, and disabling/resetting the linked adult revokes switched sessions too.
- Parent PINs are hashed with the password hash function and never returned by status APIs. Five failed attempts trigger a persistent 15-minute household-wide lockout. This protects the switching action and is not a substitute for locking the device itself.
- Budget reads, writes and CSV export require adult permissions; every budget row is household-scoped, uses integer cents and export responses are marked private/no-store. Budget records are not part of the offline cache.
- Devotional and prayer reads filter private records to their creator and household. Children cannot create or edit family readings or plans, and can only modify their own prayer requests. Reading progress and personal notes are keyed to the authenticated member. Devotional content is escaped in the UI; uploaded content is not accepted by this module.
- Emergency information is adult-only and household-scoped. API responses use private/no-store headers; emergency records are not included in dashboard, display, PWA or offline-cache payloads.
- Document uploads are adult-only, streamed with a hard size cap and stored outside public static directories under generated opaque names. The server accepts a small PDF/image allowlist, checks claimed MIME against file signatures and never processes documents with a server-side renderer. File names are sanitized; metadata and search terms are sent in request bodies rather than URLs. Document reads are authenticated and scoped to both household and record access level: child roles can read only `household` files, adults can read adult-only files, and display sessions cannot read any document. The `medical` category is forced to adults-only.
- Image previews are served only after the same record authorization as downloads, with `no-store`, `nosniff`, frame denial and a route-specific sandbox CSP. PDFs are served as attachments, never inline. The browser does not place document API responses in the service-worker cache. Original files have no antivirus scanning or app-level encryption; protect the local data volume and backups. File formats are signature-checked without full decoder validation, and thumbnail/transcoding processing is not implemented.
- Self-service session listing/revocation and owner/admin member-session listing/revocation are available. Session revocation cannot reach an already disconnected device until it reconnects. Invitation claim throttling is process-local; broader per-route persistent throttling has not been implemented.
- Login failures are delayed and temporarily throttled in process memory. This throttle is not shared across replicas and does not persist through restart.
- Static content uses a restrictive CSP. There is no remote URL fetch surface, public file URL or unauthenticated document-serving route.
- Uvicorn HTTP access logging is disabled so request paths, document identifiers and search strings are not written to container logs. Keep Docker startup/error logs private and rotated.
- Reminder jobs and inbox records are household/member-scoped, bounded, deduplicated and retried at most five times. Delivery happens only inside the authenticated application; no push subscription or external message is sent. Child reminder writes bind recipients to the authenticated child, and display roles have no notification permission.
- Containers drop Linux capabilities, use a non-root account, and mount the app filesystem read-only.

This implementation needs a professional security review before broad LAN exposure. Automated checks do not establish zero vulnerabilities. There is no PostgreSQL RLS or persistent distributed authentication rate limiter. Browser-based PIN entry cannot protect a device that is already unlocked, and browser storage is not a strong isolation boundary. Use unique household passwords, keep backups private, and restrict ingress at the reverse proxy/firewall.
