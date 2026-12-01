# Upgrades and rollback

1. Stop writes or schedule a quiet period; create and protect a current backup.
2. Preserve a copy of the previous image and database path.
3. Review the ordered Alembic revisions under `app/db_migrations/versions/`. Revision 001 adopts the original alpha SQL migration ledger; subsequent revisions are additive and versioned.
4. On a disposable local database, run `python3 -m unittest discover -s tests -v` and `python3 -m compileall -q app tests scripts` before upgrading the household copy.
5. Start the new application, check `/api/health`, then verify sign-in, household lists and point ledger data.
6. Keep the previous database and backup until the updated data has been validated.

Migration 002 adds account state and mutation receipts. Migration 018 adds document metadata and household links; the corresponding files remain in the private document directory within the persistent data volume. Revisions 020–026 add durable reminders, chore checklists, weekday habit schedules, persistent habit achievements, household routine ordering, recipe tags/per-member favorites and targeted announcement audiences. Migration 027 adds a nullable barcode field to inventory stock records. Migration 028 adds nullable source keys/signatures and a partial unique index for generated reminder sources used by inventory, maintenance and vehicle records; existing manual reminders remain source-free. Back up database and files together using `scripts/backup.py`. Migration tests preserve alpha records through version 28 in a disposable database. No production household DB was available to upgrade. For rollback, stop the app and restore a verified archive into a new empty data directory; do not reverse-edit or overwrite the active copy. A schema-28 Compose restart rehearsal preserved the authenticated session, household records, uploaded document, inventory expiry/low-stock jobs, and adult-only maintenance/vehicle reminders. A separate named-volume restore passed SQLite integrity and retained five reminder sources, one document plus its file, and the configuration snapshot.

Alembic adopts the existing `schema_migrations` ledger and applies additive revisions inside a SQLite write transaction. The app performs the upgrade at startup while holding a write lock. Roll back from a verified backup rather than relying on migration downgrade scripts.
