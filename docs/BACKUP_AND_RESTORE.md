# Backup and restore

Create timestamped archives in the persistent backup volume with `docker compose run --rm household-six python3 /app/scripts/backup.py` (or `docker-compose` on a host using Compose v1). Schedule it with DSM Task Scheduler. Copy those archives to a second protected NAS share or other independent backup target. A Docker volume survives app-container replacement, but a second copy is still needed for NAS failure.

The backup contains `household.sqlite3`, `documents/`, `photos/` and `configuration.json`. The script uses SQLite's online backup API, checks that the database did not change before it locks writes for the short file-copy phase, then verifies every document, photo original and thumbnail against its opaque database key, size and SHA-256. Uploads and database commits share a SQLite writer lock, so a changing household triggers a bounded retry instead of pairing mismatched files and rows. Photo preferences and metadata are in the database snapshot. The configuration snapshot is an allowlist of non-secret environment settings; secrets are deliberately excluded, and the app does not load this file automatically.

Restore to a new, empty data path while the app is stopped:

```sh
docker compose stop household-six
DATA_PATH=household-six-restore-data docker compose run --rm household-six \
  python3 /app/scripts/restore.py /app/backups/<archive>.tar.gz
```

Restore rejects traversal, links, unexpected archive entries, mismatched file hashes and existing databases or non-empty document/photo folders. It runs `PRAGMA integrity_check`, then copies the database, private files and configuration snapshot with restrictive permissions. Review the restored `configuration.json` and manually apply needed values to `.env`; do not copy secrets from an archive because none are stored there. Verify owner login, a sample document and a display-approved photo before switching `DATA_PATH` to the restored volume. Keep the old volume until the application accepts the restored data. Backups contain password hashes, private files and family records; encrypt and restrict them. The schema-28 Compose v1.29.2 rehearsal restored a backup to a separate named volume, passed SQLite integrity, and retained seven source-linked inventory, maintenance, vehicle, announcement and chore-review reminders, one document plus its file, and the configuration snapshot. A schema-38 Compose v1.29.2 restart smoke verified the photo original, thumbnail, slideshow preferences, chore routine reminder times, recurring calendar override and future-series split. Physical NAS recovery is not claimed.
