# Backup and restore

Create timestamped archives in the persistent backup volume with `docker compose run --rm household-six python3 /app/scripts/backup.py` (or `docker-compose` on a host using Compose v1). Schedule it with DSM Task Scheduler. Copy those archives to a second protected NAS share or other independent backup target. A Docker volume survives app-container replacement, but a second copy is still needed for NAS failure.

The backup contains `household.sqlite3`, `documents/` and `configuration.json`. The script uses SQLite's online backup API, checks that the database did not change before it locks writes for the short file-copy phase, then verifies each document's opaque name, size and SHA-256 against its row. Uploads and database commits share a SQLite writer lock, so a changing household triggers a bounded retry instead of pairing mismatched files and rows. The configuration snapshot is an allowlist of non-secret environment settings; secrets are deliberately excluded, and the app does not load this file automatically.

Restore to a new, empty data path while the app is stopped:

```sh
docker compose stop household-six
DATA_PATH=household-six-restore-data docker compose run --rm household-six \
  python3 /app/scripts/restore.py /app/backups/<archive>.tar.gz
```

Restore rejects traversal, links, unexpected archive entries, mismatched file hashes and existing databases or non-empty document folders. It runs `PRAGMA integrity_check`, then copies the database, documents and configuration snapshot with restrictive permissions. Review the restored `configuration.json` and manually apply needed values to `.env`; do not copy secrets from an archive because none are stored there. Verify owner login and a sample document before switching `DATA_PATH` to the restored volume. Keep the old volume until the application accepts the restored data. Backups contain password hashes, private files and family records; encrypt and restrict them. The migration-019 Compose v1.29.2 separate-volume restore rehearsal verified a completed task, authenticated session, document bytes/hash, schema 19 and configuration snapshot. A schema-27 Compose restart verified the session, task, ordered routines, completed checklist chore, checked weekly habit, uploaded file, due reminder, tagged favorite recipe, targeted announcement audience and inventory barcode, but did not repeat the separate-volume restore. Automated backup/restore tests have passed against schema 27; a separate-volume restore rehearsal at this schema remains outstanding. Physical NAS recovery is not claimed.
