#!/usr/bin/env python3
"""Create a consistent SQLite snapshot in a timestamped archive."""
import os
import json
import hashlib
import re
import shutil
import sqlite3
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path

os.umask(0o077)
data = Path(os.environ.get("DATA_DIR", "./data"))
db = data / "household.sqlite3"
documents = Path(os.environ.get("DOCUMENTS_DIR", data / "documents"))
photos = Path(os.environ.get("PHOTOS_DIR", data / "photos"))
out = Path(os.environ.get("BACKUP_DIR", "./backups"))
document_key = re.compile(r"^[0-9a-f]{32}\.(?:pdf|png|jpg|webp)$")
photo_key = re.compile(r"^[0-9a-f]{32}\.(?:png|jpg|webp|mp4|webm)$")
config_keys = ("APP_URL", "APP_PORT", "HOST_PORT", "BIND_ADDRESS", "HOUSEHOLD_TIMEZONE", "SESSION_DAYS",
               "AI_ENABLED", "AI_MODEL", "AI_KEEP_ALIVE", "MCP_ENABLED", "MCP_HTTP_ENABLED",
               "MCP_HTTP_ALLOWED_HOSTS", "MCP_HTTP_ALLOWED_ORIGINS", "MCP_HTTP_REQUESTS_PER_MINUTE",
               "CALENDAR_ICS_SUBSCRIPTIONS_ENABLED", "CALENDAR_CALDAV_ENABLED",
               "CALENDAR_CALDAV_BIDIRECTIONAL_ENABLED",
               "CALENDAR_GOOGLE_ENABLED", "CALENDAR_MICROSOFT_ENABLED",
               "GOOGLE_CALENDAR_CLIENT_ID", "MICROSOFT_CALENDAR_CLIENT_ID", "CALENDAR_ICS_POLL_SECONDS",
               "PHOTOS_DIR")
if not db.exists():
    raise SystemExit(f"Database not found at {db}")
out.mkdir(parents=True, exist_ok=True)
os.chmod(out, 0o700)
stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
archive = out / f"household-six-{stamp}.tar.gz"
with tempfile.TemporaryDirectory(prefix="household-six-backup-", dir=out) as staging:
    snapshot = Path(staging) / "household.sqlite3"
    staged_documents = Path(staging) / "documents"
    staged_documents.mkdir(mode=0o700)
    staged_photos = Path(staging) / "photos"
    staged_photos.mkdir(mode=0o700)
    config_snapshot = Path(staging) / "configuration.json"
    config_snapshot.write_text(json.dumps({"format": 1, "environment": {
        key: os.environ[key] for key in config_keys if key in os.environ
    }}, indent=2) + "\n", encoding="utf-8")
    os.chmod(config_snapshot, 0o600)
    with sqlite3.connect(db) as source:
        source.row_factory = sqlite3.Row
        # SQLite's online backup API can wait indefinitely if the source
        # connection already owns a write transaction. Snapshot first, then
        # acquire the writer lock and verify that no other connection committed
        # between those two steps. A changed data_version means retry the
        # database snapshot before pairing it with the document files.
        for attempt in range(5):
            snapshot.unlink(missing_ok=True)
            starting_version = source.execute("PRAGMA data_version").fetchone()[0]
            with sqlite3.connect(snapshot) as target:
                source.backup(target)
            source.execute("BEGIN IMMEDIATE")
            if source.execute("PRAGMA data_version").fetchone()[0] != starting_version:
                source.rollback()
                continue
            try:
                has_documents = source.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='documents'").fetchone()
                expected = ({
                    record["storage_key"]: (record["size_bytes"], record["sha256"])
                    for record in source.execute("SELECT storage_key,size_bytes,sha256 FROM documents").fetchall()
                } if has_documents else {})
                if documents.exists():
                    if documents.is_symlink() or not documents.is_dir():
                        raise SystemExit("Document storage is not a regular directory")
                    entries = list(documents.iterdir())
                    if len(entries) > 3000 or {entry.name for entry in entries} != set(expected):
                        raise SystemExit("Document storage does not match the database records")
                    total_documents = 0
                    for entry in entries:
                        if entry.is_symlink() or not entry.is_file() or not document_key.fullmatch(entry.name):
                            raise SystemExit("Document storage contains an unexpected entry")
                        expected_size, expected_hash = expected[entry.name]
                        if entry.stat().st_size != expected_size or expected_size > 10 * 1024 * 1024:
                            raise SystemExit("A document file does not match its metadata")
                        total_documents += expected_size
                        if total_documents > 2 * 1024 * 1024 * 1024:
                            raise SystemExit("Document storage exceeds the backup limit")
                        digest = hashlib.sha256()
                        with entry.open("rb") as source_file, (staged_documents / entry.name).open("xb") as staged_file:
                            while chunk := source_file.read(1024 * 1024):
                                digest.update(chunk)
                                staged_file.write(chunk)
                        if digest.hexdigest() != expected_hash:
                            raise SystemExit("A document file failed its integrity check")
                        os.chmod(staged_documents / entry.name, 0o600)
                elif expected:
                    raise SystemExit("Document files are missing from local storage")
                has_photos = source.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='photos'").fetchone()
                photo_expected = {}
                if has_photos:
                    for record in source.execute("""SELECT storage_key,size_bytes,sha256,content_type,thumbnail_key,
                            thumbnail_size_bytes,thumbnail_sha256 FROM photos""").fetchall():
                        maximum = 25 * 1024 * 1024 if record["content_type"].startswith("video/") else 10 * 1024 * 1024
                        photo_expected[record["storage_key"]] = (record["size_bytes"], record["sha256"], maximum)
                        photo_expected[record["thumbnail_key"]] = (record["thumbnail_size_bytes"], record["thumbnail_sha256"], 256 * 1024)
                if photos.exists():
                    if photos.is_symlink() or not photos.is_dir():
                        raise SystemExit("Photo storage is not a regular directory")
                    entries = list(photos.iterdir())
                    if len(entries) > 30000 or {entry.name for entry in entries} != set(photo_expected):
                        raise SystemExit("Photo storage does not match the database records")
                    total_photos = 0
                    for entry in entries:
                        if entry.is_symlink() or not entry.is_file() or not photo_key.fullmatch(entry.name):
                            raise SystemExit("Photo storage contains an unexpected entry")
                        expected_size, expected_hash, maximum = photo_expected[entry.name]
                        if entry.stat().st_size != expected_size or expected_size > maximum:
                            raise SystemExit("A photo file does not match its metadata")
                        total_photos += expected_size
                        if total_photos > 2 * 1024 * 1024 * 1024:
                            raise SystemExit("Photo storage exceeds the backup limit")
                        digest = hashlib.sha256()
                        with entry.open("rb") as source_file, (staged_photos / entry.name).open("xb") as staged_file:
                            while chunk := source_file.read(1024 * 1024):
                                digest.update(chunk)
                                staged_file.write(chunk)
                        if digest.hexdigest() != expected_hash:
                            raise SystemExit("A photo file failed its integrity check")
                        os.chmod(staged_photos / entry.name, 0o600)
                elif photo_expected:
                    raise SystemExit("Photo files are missing from local storage")
                source.commit()
                break
            except Exception:
                source.rollback()
                raise
        else:
            raise SystemExit("Household data changed during backup. Retry when the household is quieter.")
    archive_fd, temporary_archive_name = tempfile.mkstemp(prefix=".household-six-backup-", suffix=".tmp", dir=out)
    os.close(archive_fd)
    temporary_archive = Path(temporary_archive_name)
    try:
        with tarfile.open(temporary_archive, "w:gz") as tar:
            tar.add(snapshot, arcname="household.sqlite3")
            tar.add(staged_documents, arcname="documents")
            tar.add(staged_photos, arcname="photos")
            tar.add(config_snapshot, arcname="configuration.json")
        os.chmod(temporary_archive, 0o600)
        os.link(temporary_archive, archive)
    finally:
        temporary_archive.unlink(missing_ok=True)
os.chmod(archive, 0o600)
print(f"Created {archive}")
