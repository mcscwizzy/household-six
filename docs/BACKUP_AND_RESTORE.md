# Backup and restore

Create timestamped archives in the persistent backup volume with `docker compose run --rm household-six python3 /app/scripts/backup.py` (or `docker-compose` on a host using Compose v1). Schedule it with DSM Task Scheduler. Copy those archives to a second protected NAS share or other independent backup target. A Docker volume survives app-container replacement, but a second copy is still needed for NAS failure.

The backup contains `household.sqlite3`, `documents/`, `photos/` and `configuration.json`. The script uses SQLite online backup, checks for concurrent changes before its bounded file-copy phase, then verifies every document, photo original and thumbnail against its opaque database key, size and SHA-256. The configuration snapshot includes allowlisted non-secret settings, including the optional MCP HTTP enablement, exact host/origin lists and request limit; tokens and other secrets are excluded, and the app does not load this file automatically.

Restore to a new, empty data path while the app is stopped:

```sh
docker compose stop household-six
DATA_PATH=household-six-restore-data docker compose run --rm household-six \
  python3 /app/scripts/restore.py /app/backups/<archive>.tar.gz
```

Restore rejects traversal, links, unexpected archive entries, mismatched file hashes and existing databases or non-empty document/photo folders. It runs `PRAGMA integrity_check`, then copies the database, private files and configuration snapshot with restrictive permissions. Review the restored `configuration.json` and manually apply needed values to `.env`; do not copy secrets from an archive because none are stored there. Verify owner login, a sample document and a display-approved photo before switching `DATA_PATH` to the restored volume. Keep the old volume until the application accepts the restored data. Backups include MP4/WebM video originals and their JPEG thumbnails alongside photos, documents and household records; every media file is checked against its stored size and SHA-256. Backups contain password hashes, private files and family records; encrypt and restrict them. On December 2, 2026, a schema-42 Compose archive restored into a separately named empty volume. The restored database passed `PRAGMA integrity_check` at Alembic revision `042_mcp_http_rate_limits`; the document, photo original and thumbnail matched their database sizes and SHA-256 hashes, and the format-1 allowlisted configuration snapshot validated. The existing authenticated Compose smoke suite then verified the restored session and household records through the app, including a downloaded document and displayed photo/thumbnail. The disposable project and restore volume were removed. This is local Linux evidence; physical NAS recovery is not claimed.
