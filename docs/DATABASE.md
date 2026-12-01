# Database

## Runtime database

The application stores household data in one local SQLite file at `$DATA_DIR/household.sqlite3`. SQLite runs in WAL mode with foreign keys and a bounded busy timeout. The container keeps this file in its persistent data volume; do not place an active database on SMB or NFS storage.

`app/database.py` configures the SQLAlchemy engine for SQLite. Domain services use that shared engine and keep short, household-scoped transactions. Alembic applies the versioned revisions in `app/db_migrations/versions/` in a single SQLite write transaction. The original alpha SQL bootstrap remains under `migrations/` and is adopted by revision 001; existing IDs, password hashes, timestamps, assignments, mutation receipts and ledger entries are preserved.

The current schema is version 29. Revisions 020–025 add durable reminders, chore checklist definitions and per-occurrence snapshots, daily or selected-weekday habit schedules, persistent habit streak achievements, household chore routine preferences, and household-scoped recipe tags and per-member favorites. Revision 026 adds the household-scoped `announcement_targets` relation. Revision 027 adds an optional `barcode` column to `inventory_stock`; existing inventory records remain valid with a null value. Revision 028 adds nullable source tracking to scheduled reminders and a partial unique household/source index. Inventory, maintenance, vehicle, meal, announcement, chore/reward approval, chore due and habit due sources use these fields for generated jobs; manual reminders receive null source metadata and remain unchanged. Revision 029 adds a bounded table of hashed login and invitation failure buckets; no household records are rewritten. The historical `items` table remains for the original planner records; normalized domain tables support the newer modules.

## Upgrade and recovery

The migration tests upgrade a disposable alpha-shaped database through version 29 and verify that original task, user and reward-ledger values remain. A disposable Compose v1.29.2 schema-29 run preserved an authenticated session and synthetic household records across app restart. A previous backup restore rehearsal in a separate named volume passed SQLite integrity at schema 28 and retained seven source reminders, a document and the configuration snapshot. No production household database or physical NAS was available for a live upgrade.

Before upgrading household data, make a protected backup of the database, uploaded documents and configuration snapshot with `scripts/backup.py`. Check the archive and restore into a separate empty data directory before switching the application. Roll back by stopping the app and restoring the verified pre-upgrade backup into a new data directory; do not edit migration history or downgrade the active database in place. See [backup and restore](BACKUP_AND_RESTORE.md) and [upgrades](UPGRADES.md).
