#!/usr/bin/env python3
"""Restore a validated archive. Stop the application before running."""
import os
import json
import hashlib
import re
import shutil
import sqlite3
import sys
import tarfile
import tempfile
from pathlib import Path

os.umask(0o077)

if len(sys.argv) != 2:
    raise SystemExit("Usage: python3 scripts/restore.py backups/household-six-<timestamp>.tar.gz")
target = Path(os.environ.get("DATA_DIR", "./data")) / "household.sqlite3"
target_documents = Path(os.environ.get("DOCUMENTS_DIR", target.parent / "documents"))
target_photos = Path(os.environ.get("PHOTOS_DIR", target.parent / "photos"))
target_configuration = target.parent / "configuration.json"
archive = Path(sys.argv[1])
document_key = re.compile(r"^[0-9a-f]{32}\.(?:pdf|png|jpg|webp)$")
photo_key = re.compile(r"^[0-9a-f]{32}\.(?:png|jpg|webp|mp4|webm)$")
config_keys = {"APP_URL", "APP_PORT", "HOST_PORT", "BIND_ADDRESS", "HOUSEHOLD_TIMEZONE", "SESSION_DAYS",
               "AI_ENABLED", "AI_MODEL", "AI_KEEP_ALIVE", "MCP_ENABLED", "MCP_HTTP_ENABLED",
               "MCP_HTTP_ALLOWED_HOSTS", "MCP_HTTP_ALLOWED_ORIGINS", "MCP_HTTP_REQUESTS_PER_MINUTE",
               "CALENDAR_ICS_SUBSCRIPTIONS_ENABLED", "CALENDAR_CALDAV_ENABLED",
               "CALENDAR_CALDAV_BIDIRECTIONAL_ENABLED",
               "CALENDAR_GOOGLE_ENABLED", "CALENDAR_MICROSOFT_ENABLED",
               "GOOGLE_CALENDAR_CLIENT_ID", "MICROSOFT_CALENDAR_CLIENT_ID", "CALENDAR_ICS_POLL_SECONDS",
               "PHOTOS_DIR"}
if not archive.is_file() or not tarfile.is_tarfile(archive):
    raise SystemExit("Backup archive was not found or is not a tar archive")
with tempfile.TemporaryDirectory(prefix="household-six-restore-") as tmp:
    staging = Path(tmp)
    staged_documents = staging / "documents"
    staged_documents.mkdir(mode=0o700)
    staged_photos = staging / "photos"
    staged_photos.mkdir(mode=0o700)
    with tarfile.open(archive, "r:gz") as tar:
        members = tar.getmembers()
        if not 1 <= len(members) <= 33005:
            raise SystemExit("Backup archive has an unsupported number of entries")
        database_member = None
        config_member = None
        document_members = []
        photo_members = []
        total_size = 0
        for member in members:
            name = member.name
            if member.issym() or member.islnk() or member.isdev() or name.startswith("/") or "\\" in name or ".." in Path(name).parts:
                raise SystemExit("Backup archive contains an unsafe path")
            if name == "household.sqlite3" and member.isfile() and database_member is None:
                if member.size < 1 or member.size > 8 * 1024 * 1024 * 1024:
                    raise SystemExit("Backup database size is outside the supported limit")
                database_member = member
            elif name == "configuration.json" and member.isfile() and config_member is None:
                if member.size > 100_000:
                    raise SystemExit("Backup configuration snapshot is too large")
                config_member = member
            elif name in {"documents", "documents/"} and member.isdir():
                continue
            elif name in {"photos", "photos/"} and member.isdir():
                continue
            elif name.startswith("documents/") and member.isfile() and document_key.fullmatch(name.removeprefix("documents/")):
                if member.size > 10 * 1024 * 1024:
                    raise SystemExit("Backup contains an oversized document")
                total_size += member.size
                if total_size > 2 * 1024 * 1024 * 1024:
                    raise SystemExit("Backup document storage exceeds the restore limit")
                document_members.append(member)
            elif name.startswith("photos/") and member.isfile() and photo_key.fullmatch(name.removeprefix("photos/")):
                if member.size > 25 * 1024 * 1024:
                    raise SystemExit("Backup contains oversized photo or video media")
                total_size += member.size
                if total_size > 2 * 1024 * 1024 * 1024:
                    raise SystemExit("Backup photo and document storage exceeds the restore limit")
                photo_members.append(member)
            else:
                raise SystemExit("Backup archive contains an unexpected entry")
        if database_member is None:
            raise SystemExit("Backup archive is missing household.sqlite3")
        if len(document_members) > 3000 or len(photo_members) > 30000:
            raise SystemExit("Backup contains too many document files")
        database_stream = tar.extractfile(database_member)
        candidate = staging / "household.sqlite3"
        with candidate.open("xb") as output:
            shutil.copyfileobj(database_stream, output)
        os.chmod(candidate, 0o600)
        for member in document_members:
            name = member.name.removeprefix("documents/")
            stream = tar.extractfile(member)
            with (staged_documents / name).open("xb") as output:
                shutil.copyfileobj(stream, output)
            os.chmod(staged_documents / name, 0o600)
        for member in photo_members:
            name = member.name.removeprefix("photos/")
            stream = tar.extractfile(member)
            with (staged_photos / name).open("xb") as output:
                shutil.copyfileobj(stream, output)
            os.chmod(staged_photos / name, 0o600)
        staged_configuration = None
        if config_member:
            stream = tar.extractfile(config_member)
            raw_config = json.loads(stream.read(100_000).decode("utf-8"))
            if (not isinstance(raw_config, dict) or raw_config.get("format") != 1
                    or not isinstance(raw_config.get("environment"), dict)
                    or set(raw_config["environment"]) - config_keys
                    or any(not isinstance(value, str) or len(value) > 1000 for value in raw_config["environment"].values())):
                raise SystemExit("Backup configuration snapshot is invalid")
            staged_configuration = staging / "configuration.json"
            staged_configuration.write_text(json.dumps(raw_config, indent=2) + "\n", encoding="utf-8")
            os.chmod(staged_configuration, 0o600)
    with sqlite3.connect(candidate) as con:
        result = con.execute("PRAGMA integrity_check").fetchone()[0]
        if result != "ok":
            raise SystemExit(f"Backup integrity check failed: {result}")
        has_documents = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='documents'").fetchone()
        if has_documents:
            rows = con.execute("SELECT storage_key,size_bytes,sha256 FROM documents").fetchall()
            expected = {row[0]: (row[1], row[2]) for row in rows}
            staged_entries = list(staged_documents.iterdir())
            if {entry.name for entry in staged_entries} != set(expected):
                raise SystemExit("Backup documents do not match the database records")
            for entry in staged_entries:
                size, expected_hash = expected[entry.name]
                if entry.is_symlink() or not entry.is_file() or not document_key.fullmatch(entry.name):
                    raise SystemExit("Backup contains an invalid document file")
                digest = hashlib.sha256()
                with entry.open("rb") as stream:
                    while chunk := stream.read(1024 * 1024):
                        digest.update(chunk)
                if entry.stat().st_size != size or digest.hexdigest() != expected_hash:
                    raise SystemExit("Backup document integrity check failed")
        elif any(staged_documents.iterdir()):
            raise SystemExit("Backup files are not supported by this database")
        has_photos = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='photos'").fetchone()
        if has_photos:
            expected_photos = {}
            for record in con.execute("""SELECT storage_key,size_bytes,sha256,content_type,thumbnail_key,
                    thumbnail_size_bytes,thumbnail_sha256 FROM photos""").fetchall():
                maximum = 25 * 1024 * 1024 if record[3].startswith("video/") else 10 * 1024 * 1024
                expected_photos[record[0]] = (record[1], record[2], maximum)
                expected_photos[record[4]] = (record[5], record[6], 256 * 1024)
            staged_photo_entries = list(staged_photos.iterdir())
            if {entry.name for entry in staged_photo_entries} != set(expected_photos):
                raise SystemExit("Backup photos do not match the database records")
            for entry in staged_photo_entries:
                size, expected_hash, maximum = expected_photos[entry.name]
                if entry.is_symlink() or not entry.is_file() or not photo_key.fullmatch(entry.name):
                    raise SystemExit("Backup contains an invalid photo file")
                digest = hashlib.sha256()
                with entry.open("rb") as stream:
                    while chunk := stream.read(1024 * 1024):
                        digest.update(chunk)
                if entry.stat().st_size != size or size > maximum or digest.hexdigest() != expected_hash:
                    raise SystemExit("Backup photo integrity check failed")
        elif any(staged_photos.iterdir()):
            raise SystemExit("Backup photos are not supported by this database")
    if target.is_symlink() or target.exists():
        raise SystemExit(f"Refusing to overwrite {target}. Move it aside after taking a backup, then retry.")
    if target_documents.is_symlink() or (target_documents.exists() and
            (not target_documents.is_dir() or any(target_documents.iterdir()))):
        raise SystemExit(f"Refusing to overwrite document storage at {target_documents}.")
    if target_photos.is_symlink() or (target_photos.exists() and
            (not target_photos.is_dir() or any(target_photos.iterdir()))):
        raise SystemExit(f"Refusing to overwrite photo storage at {target_photos}.")
    if target_configuration.is_symlink() or target_configuration.exists():
        raise SystemExit(f"Refusing to overwrite {target_configuration}.")
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(target.parent, 0o700)
    try:
        shutil.copyfile(candidate, target)
        os.chmod(target, 0o600)
        if document_members:
            target_documents.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            shutil.copytree(staged_documents, target_documents, dirs_exist_ok=True)
            os.chmod(target_documents, 0o700)
        if photo_members:
            target_photos.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            shutil.copytree(staged_photos, target_photos, dirs_exist_ok=True)
            os.chmod(target_photos, 0o700)
        if staged_configuration:
            shutil.copyfile(staged_configuration, target_configuration)
            os.chmod(target_configuration, 0o600)
    except Exception:
        target.unlink(missing_ok=True)
        if document_members:
            shutil.rmtree(target_documents, ignore_errors=True)
        if photo_members:
            shutil.rmtree(target_photos, ignore_errors=True)
        target_configuration.unlink(missing_ok=True)
        raise
print(f"Restored {archive} to {target}")
