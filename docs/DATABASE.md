# Database

## Runtime database

The application stores household data in one local SQLite file at `$DATA_DIR/household.sqlite3`. SQLite runs in WAL mode with foreign keys and a bounded busy timeout. The container keeps this file in its persistent data volume; do not place an active database on SMB or NFS storage.

`app/database.py` configures the SQLAlchemy engine for SQLite. Domain services use that shared engine and keep short, household-scoped transactions. Alembic applies the versioned revisions in `app/db_migrations/versions/` in a single SQLite write transaction. The original alpha SQL bootstrap remains under `migrations/` and is adopted by revision 001; existing IDs, password hashes, timestamps, assignments, mutation receipts and ledger entries are preserved.

The current schema is version 27. Revisions 020–025 add durable reminders, chore checklist definitions and per-occurrence snapshots, daily or selected-weekday habit schedules, persistent habit streak achievements, household chore routine preferences, and household-scoped recipe tags and per-member favorites. Revision 026 adds the household-scoped `announcement_targets` relation. Revision 027 adds an optional `barcode` column to `inventory_stock`; existing inventory records remain valid with a null value. Legacy habits receive a daily schedule by database default; existing households use the morning, anytime, bedtime routine order until they save a different order. Recipe favorites are keyed by household, recipe and member, and these migrations add no active schedules or external services. The historical `items` table remains for the original planner records; normalized domain tables support the newer modules.

## Upgrade and recovery

The migration tests upgrade a disposable alpha-shaped database and verify that original task, user and reward-ledger values remain. A local Compose v1.29.2 smoke ran through version 27, restarted the container, and confirmed session, task, ordered routines, checklist chore, weekly habit, document, reminder, recipe tag/favorite, targeted announcement audience and barcode persistence. A separate disposable schema-27 container passed `PRAGMA integrity_check` and verified the new column. The Compose smoke did not unlock a habit achievement. No production household database or physical NAS was available for a live upgrade.

Before upgrading household data, make a protected backup of the database, uploaded documents and configuration snapshot with `scripts/backup.py`. Check the archive and restore into a separate empty data directory before switching the application. Roll back by stopping the app and restoring the verified pre-upgrade backup into a new data directory; do not edit migration history or downgrade the active database in place. See [backup and restore](BACKUP_AND_RESTORE.md) and [upgrades](UPGRADES.md).
