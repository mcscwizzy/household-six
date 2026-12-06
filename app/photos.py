"""Household-scoped local photo albums and approved wall-display images."""
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import uuid
from datetime import datetime, timezone

from app import documents, permissions
from app.mutations import DomainError, Mutation, clean, expected_version, row, statement

MAX_SIZE = 10 * 1024 * 1024
MAX_VIDEO_SIZE = 25 * 1024 * 1024
MAX_THUMBNAIL_SIZE = 256 * 1024
ADULT_ROLES = {"owner", "admin", "adult"}
EXTENSIONS = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}
VIDEO_EXTENSIONS = {"video/mp4": ".mp4", "video/webm": ".webm"}
MEDIA_EXTENSIONS = {**EXTENSIONS, **VIDEO_EXTENSIONS}
KEY = re.compile(r"^[0-9a-f]{32}\.(?:png|jpg|webp|mp4|webm)$")
THUMB_KEY = re.compile(r"^[0-9a-f]{32}\.jpg$")


def _adult(user):
    if user["role"] not in ADULT_ROLES or not permissions.allowed(user["role"], "photos.manage"):
        raise DomainError(403, "Only an adult can manage household photos.")


def _can_read(user, record):
    if record["household_id"] != user["household_id"]:
        return False
    if user["role"] == "display":
        return bool(record["display_allowed"] and record["access_scope"] == "household")
    return (permissions.allowed(user["role"], "photos.read") and
            (record["access_scope"] == "household" or user["role"] in ADULT_ROLES))


def _record(connection, user, identifier, *, archived=False):
    query = "SELECT * FROM photos WHERE id=:id AND household_id=:household"
    if not archived:
        query += " AND archived_at IS NULL"
    record = row(connection, query, id=identifier, household=user["household_id"])
    if not record or not _can_read(user, record):
        raise DomainError(404, "This photo was not found.")
    return record


def _filename(value):
    if not isinstance(value, str) or len(value) > 300 or any(char in value for char in "\r\n\x00"):
        raise DomainError(422, "Choose a valid photo file name.")
    name = value.replace("\\", "/").split("/")[-1]
    return clean(name, 180, required=True)


def _jpeg_dimensions(content):
    if not isinstance(content, bytes) or len(content) < 14 or not content.startswith(b"\xff\xd8") or not content.endswith(b"\xff\xd9"):
        raise DomainError(422, "The photo thumbnail must be a valid JPEG image.")
    index = 2
    while index < len(content) - 4:
        if content[index] != 0xff:
            index += 1
            continue
        while index < len(content) and content[index] == 0xff:
            index += 1
        if index >= len(content):
            break
        marker = content[index]
        index += 1
        if marker in {0xd8, 0xd9, 0x01, *range(0xd0, 0xd8)}:
            continue
        if index + 2 > len(content):
            break
        length = struct.unpack(">H", content[index:index + 2])[0]
        if length < 2 or index + length > len(content):
            break
        if marker in {0xc0, 0xc1, 0xc2, 0xc3, 0xc5, 0xc6, 0xc7, 0xc9, 0xca, 0xcb, 0xcd, 0xce, 0xcf}:
            if length < 8:
                break
            height, width = struct.unpack(">HH", content[index + 3:index + 7])
            return width, height
        if marker == 0xda:
            break
        index += length
    raise DomainError(422, "The photo thumbnail must be a valid JPEG image.")


def _webp_dimensions(content):
    subtype = content[12:16]
    if subtype == b"VP8X" and len(content) >= 30:
        chunk_size = struct.unpack("<I", content[16:20])[0]
        if chunk_size < 10 or chunk_size + 20 > len(content):
            raise DomainError(422, "The photo dimensions could not be validated.")
        width = 1 + int.from_bytes(content[24:27], "little")
        height = 1 + int.from_bytes(content[27:30], "little")
        return width, height
    if subtype == b"VP8 " and len(content) >= 30 and content[23:26] == b"\x9d\x01\x2a":
        width = struct.unpack("<H", content[26:28])[0] & 0x3fff
        height = struct.unpack("<H", content[28:30])[0] & 0x3fff
        return width, height
    if subtype == b"VP8L" and len(content) >= 25 and content[20] == 0x2f:
        width = 1 + content[21] + ((content[22] & 0x3f) << 8)
        height = 1 + (content[22] >> 6) + (content[23] << 2) + ((content[24] & 0x0f) << 10)
        return width, height
    raise DomainError(422, "The photo dimensions could not be validated.")


def _checked_image(content_type, content, *, thumbnail=False):
    if thumbnail:
        if not isinstance(content, bytes) or not 1 <= len(content) <= MAX_THUMBNAIL_SIZE:
            raise DomainError(422, "Choose a thumbnail up to 256 KB.")
        width, height = _jpeg_dimensions(content)
        if not 1 <= width <= 512 or not 1 <= height <= 512 or width * height > 262144:
            raise DomainError(422, "Choose a small photo thumbnail.")
        return "image/jpeg"
    if not isinstance(content_type, str) or content_type not in EXTENSIONS:
        raise DomainError(422, "Choose a PNG, JPEG or WebP photo up to 10 MB.")
    detected = documents._detected_type(content_type, content)
    if detected == "image/jpeg":
        width, height = _jpeg_dimensions(content)
    elif detected == "image/webp":
        width, height = _webp_dimensions(content)
    else:
        return detected
    if width < 1 or height < 1 or width > 10000 or height > 10000 or width * height > 20000000:
        raise DomainError(422, "The photo dimensions are too large.")
    return detected


def _checked_media(content_type, content):
    if content_type in EXTENSIONS:
        return _checked_image(content_type, content)
    if content_type not in VIDEO_EXTENSIONS or not isinstance(content, bytes):
        raise DomainError(422, "Choose a PNG, JPEG, WebP, MP4 or WebM file.")
    if not 1 <= len(content) <= MAX_VIDEO_SIZE:
        raise DomainError(422, "Choose a supported video up to 25 MB.")
    if content_type == "video/mp4":
        if len(content) < 16 or content[4:8] != b"ftyp":
            raise DomainError(422, "The MP4 container could not be validated.")
        box_size = int.from_bytes(content[:4], "big")
        if box_size == 1:
            extended_size = int.from_bytes(content[8:16], "big")
            if extended_size < 16 or extended_size > len(content):
                raise DomainError(422, "The MP4 container could not be validated.")
        elif box_size != 0 and (box_size < 16 or box_size > len(content)):
            raise DomainError(422, "The MP4 container could not be validated.")
    elif len(content) < 8 or content[:4] != b"\x1a\x45\xdf\xa3":
        raise DomainError(422, "The WebM container could not be validated.")
    return content_type


def _root(file_root):
    root = Path(file_root).expanduser()
    if root.exists() and root.is_symlink():
        raise DomainError(500, "Photo storage is unavailable.")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(root, 0o700)
    if not root.is_dir():
        raise DomainError(500, "Photo storage is unavailable.")
    return root.resolve()


def _path(file_root, key, *, thumbnail=False):
    pattern = THUMB_KEY if thumbnail else KEY
    if not isinstance(key, str) or not pattern.fullmatch(key):
        raise DomainError(404, "This photo was not found.")
    root = _root(file_root)
    path = root / key
    if path.parent != root or path.is_symlink() or not path.is_file():
        raise DomainError(404, "This photo is unavailable.")
    return path


def _json(record):
    return {"id": record["id"], "album": record["album"], "caption": record["caption"],
            "accessScope": record["access_scope"], "displayAllowed": bool(record["display_allowed"]),
            "favorite": bool(record["favorite"]), "originalName": record["original_name"],
            "contentType": record["content_type"], "mediaType": "video" if record["content_type"].startswith("video/") else "image",
            "sizeBytes": record["size_bytes"],
            "createdAt": record["created_at"], "version": record["version"],
            "thumbnailUrl": f"/api/photos/{record['id']}/thumbnail", "imageUrl": f"/api/photos/{record['id']}/image"}


def _preferences(connection, household):
    record = row(connection, "SELECT interval_seconds,playback_order,version FROM photo_preferences WHERE household_id=:household",
        household=household)
    if not record:
        return {"intervalSeconds": 10, "playbackOrder": "sequential", "version": 0}
    return {"intervalSeconds": record["interval_seconds"], "playbackOrder": record["playback_order"], "version": record["version"]}


def load(database, user, *, query="", album="", favorites_only=False):
    if not permissions.allowed(user["role"], "photos.read"):
        raise DomainError(403, "This account cannot access household photos.")
    query, album = clean(query, 120), clean(album, 80)
    if type(favorites_only) is not bool:
        raise DomainError(422, "Choose valid photo filters.")
    conditions = ["household_id=:household", "archived_at IS NULL",
                  "(:adult_access=1 OR access_scope='household')",
                  "(:display_only=0 OR (display_allowed=1 AND access_scope='household'))"]
    values = {"household": user["household_id"], "adult_access": int(user["role"] in ADULT_ROLES),
              "display_only": int(user["role"] == "display"), "query": query, "album": album}
    if album:
        conditions.append("album=:album")
    if query:
        conditions.append("instr(lower(album || ' ' || caption || ' ' || original_name),lower(:query))>0")
    if favorites_only:
        conditions.append("favorite=1")
    with database.connect() as connection:
        records = statement(connection, "SELECT * FROM photos WHERE " + " AND ".join(conditions) +
            " ORDER BY created_at DESC,id LIMIT 500", **values).mappings()
        albums = statement(connection, """SELECT DISTINCT album FROM photos WHERE household_id=:household
            AND archived_at IS NULL AND (:adult_access=1 OR access_scope='household')
            AND (:display_only=0 OR (display_allowed=1 AND access_scope='household'))
            ORDER BY album COLLATE NOCASE LIMIT 100""",
            household=user["household_id"], adult_access=values["adult_access"],
            display_only=values["display_only"]).scalars()
        return {"photos": [_json(record) for record in records], "albums": list(albums),
                "preferences": _preferences(connection, user["household_id"]) if user["role"] in ADULT_ROLES else None}


def display(database, user):
    if not permissions.allowed(user["role"], "photos.display.read"):
        raise DomainError(403, "This account cannot access display photos.")
    with database.connect() as connection:
        records = statement(connection, """SELECT * FROM photos WHERE household_id=:household AND archived_at IS NULL
            AND display_allowed=1 AND access_scope='household' ORDER BY created_at,id LIMIT 500""",
            household=user["household_id"]).mappings()
        return {"photos": [_json(record) for record in records], "preferences": _preferences(connection, user["household_id"])}


def update_preferences(database, user, data):
    if not permissions.allowed(user["role"], "photos.manage"):
        raise DomainError(403, "Only an adult can manage household photo settings.")
    allowed_fields = {"csrf", "intervalSeconds", "playbackOrder", "expectedVersion", "mutationId"}
    if not isinstance(data, dict) or set(data) - allowed_fields:
        raise DomainError(422, "Check the slideshow settings and try again.")
    interval, order = data.get("intervalSeconds"), data.get("playbackOrder")
    expected = data.get("expectedVersion")
    if (type(interval) is not int or not 5 <= interval <= 300
            or not isinstance(order, str) or order not in {"sequential", "random"}):
        raise DomainError(422, "Choose a slideshow interval from 5 to 300 seconds and a playback order.")
    if type(expected) is not int or expected < 0:
        raise DomainError(422, "Refresh slideshow settings and try again.")
    household = user["household_id"]
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        mutation = Mutation(connection, user, "photo.preferences.update", data, household)
        if mutation.replay_id:
            result = _preferences(connection, household)
            connection.commit()
            return result
        current = _preferences(connection, household)
        if current["version"] != expected:
            raise DomainError(409, "Slideshow settings changed. Refresh and try again.")
        version = expected + 1
        statement(connection, """INSERT INTO photo_preferences(household_id,interval_seconds,playback_order,version,updated_at)
            VALUES(:household,:interval,:order,:version,:updated)
            ON CONFLICT(household_id) DO UPDATE SET interval_seconds=excluded.interval_seconds,
            playback_order=excluded.playback_order,version=excluded.version,updated_at=excluded.updated_at""",
            household=household, interval=interval, order=order, version=version, updated=datetime.now(timezone.utc).isoformat())
        mutation.finish(household, version)
        connection.commit()
        return _preferences(connection, household)


def write(database, user, operation, target, data, *, file_bytes=None, thumbnail_bytes=None, file_root=None):
    _adult(user)
    if not isinstance(data, dict):
        raise DomainError(422, "Check the photo details and try again.")
    household = user["household_id"]
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        final_paths, temp_paths = [], []
        try:
            if operation == "photo.create":
                if not isinstance(file_bytes, bytes) or not isinstance(thumbnail_bytes, bytes):
                    raise DomainError(422, "Select a photo and its thumbnail.")
                data = dict(data)
                data["fileSha256"] = hashlib.sha256(file_bytes).hexdigest()
                data["thumbnailSha256"] = hashlib.sha256(thumbnail_bytes).hexdigest()
            mutation = Mutation(connection, user, operation, data, target)
            entity = mutation.replay_id or target or str(uuid.uuid4())
            if operation == "photo.create":
                if mutation.replay_id:
                    result = _json(_record(connection, user, entity, archived=True))
                    connection.commit()
                    return 201, result, None
                content_type = _checked_media(data.get("contentType"), file_bytes)
                _checked_image("image/jpeg", thumbnail_bytes, thumbnail=True)
                name = _filename(data.get("originalName"))
                album = clean(data.get("album"), 80, required=True)
                caption = clean(data.get("caption", ""), 500)
                scope, display_allowed = data.get("accessScope"), data.get("displayAllowed")
                if (not isinstance(scope, str) or scope not in {"household", "adults"}
                        or type(display_allowed) is not bool or display_allowed and scope != "household"):
                    raise DomainError(422, "Choose a valid photo access level and display setting.")
                if data.get("fileSize") != len(file_bytes) or data.get("thumbnailSize") != len(thumbnail_bytes):
                    raise DomainError(422, "The uploaded photo size did not match.")
                if row(connection, "SELECT COUNT(*) amount FROM photos WHERE household_id=:household AND created_by=:actor AND created_at>=datetime('now','-1 hour')",
                       household=household, actor=user["id"])["amount"] >= 60:
                    raise DomainError(429, "The photo upload limit has been reached. Try again later.")
                root = _root(file_root)
                pairs = ((file_bytes, MEDIA_EXTENSIONS[content_type]), (thumbnail_bytes, ".jpg"))
                keys = []
                for content, extension in pairs:
                    temp = root / ("." + uuid.uuid4().hex + ".upload")
                    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    with os.fdopen(fd, "wb") as stream:
                        stream.write(content)
                        stream.flush()
                        os.fsync(stream.fileno())
                    temp_paths.append(temp)
                    destination = None
                    key = None
                    for _ in range(5):
                        candidate_key = uuid.uuid4().hex + extension
                        candidate_path = root / candidate_key
                        try:
                            os.link(temp, candidate_path)
                        except FileExistsError:
                            continue
                        key, destination = candidate_key, candidate_path
                        break
                    if destination is None:
                        raise DomainError(503, "Photo storage could not complete. Try again.")
                    final_paths.append(destination)
                    temp.unlink()
                    temp_paths.remove(temp)
                    keys.append(key)
                statement(connection, """INSERT INTO photos(id,household_id,album,caption,access_scope,display_allowed,
                    original_name,storage_key,thumbnail_key,content_type,size_bytes,sha256,thumbnail_size_bytes,
                    thumbnail_sha256,created_by) VALUES(:id,:household,:album,:caption,:scope,:display,:name,:key,
                    :thumbkey,:type,:size,:sha,:thumbsize,:thumbsha,:actor)""",
                    id=entity, household=household, album=album, caption=caption, scope=scope, display=int(display_allowed),
                    name=name, key=keys[0], thumbkey=keys[1], type=content_type, size=len(file_bytes),
                    sha=hashlib.sha256(file_bytes).hexdigest(), thumbsize=len(thumbnail_bytes),
                    thumbsha=hashlib.sha256(thumbnail_bytes).hexdigest(), actor=user["id"])
                mutation.finish(entity, 1)
                connection.commit()
                with database.connect() as read_connection:
                    return 201, _json(_record(read_connection, user, entity)), entity

            previous = _record(connection, user, target, archived=operation == "photo.archive" or bool(mutation.replay_id))
            if mutation.replay_id:
                connection.commit()
                return 200, _json(previous), None
            version = expected_version(data)
            if version != previous["version"]:
                raise DomainError(409, "This photo changed. Refresh and try again.")
            version += 1
            if operation == "photo.update":
                album = clean(data.get("album"), 80, required=True)
                caption = clean(data.get("caption"), 500)
                scope, display_allowed, favorite = data.get("accessScope"), data.get("displayAllowed"), data.get("favorite")
                if (not isinstance(scope, str) or scope not in {"household", "adults"}
                        or any(type(value) is not bool for value in (display_allowed, favorite))):
                    raise DomainError(422, "Choose valid photo details and access settings.")
                if display_allowed and scope != "household":
                    raise DomainError(422, "Private photos cannot appear on the household display.")
                statement(connection, """UPDATE photos SET album=:album,caption=:caption,access_scope=:scope,
                    display_allowed=:display,favorite=:favorite,version=:version,updated_at=:updated
                    WHERE id=:id AND household_id=:household""", album=album, caption=caption, scope=scope,
                    display=int(display_allowed), favorite=int(favorite), version=version,
                    updated=datetime.now(timezone.utc).isoformat(), id=target, household=household)
            elif operation == "photo.archive":
                statement(connection, "UPDATE photos SET archived_at=:at,updated_at=:at,version=:version WHERE id=:id AND household_id=:household",
                    at=datetime.now(timezone.utc).isoformat(), version=version, id=target, household=household)
            else:
                raise DomainError(404, "This photo operation was not found.")
            mutation.finish(target, version)
            connection.commit()
            if operation == "photo.archive":
                return 204, None, target
            with database.connect() as read_connection:
                return 200, _json(_record(read_connection, user, target)), target
        except Exception:
            if connection.in_transaction():
                connection.rollback()
            for path in temp_paths + final_paths:
                path.unlink(missing_ok=True)
            raise


def read_file(database, user, identifier, file_root, *, thumbnail):
    permission = "photos.display.read" if user["role"] == "display" else "photos.read"
    if not permissions.allowed(user["role"], permission):
        raise DomainError(403, "This account cannot access household photos.")
    with database.connect() as connection:
        record = _record(connection, user, identifier)
        is_thumb = bool(thumbnail)
        key = record["thumbnail_key"] if is_thumb else record["storage_key"]
        expected_size = record["thumbnail_size_bytes"] if is_thumb else record["size_bytes"]
        expected_hash = record["thumbnail_sha256"] if is_thumb else record["sha256"]
        path = _path(file_root, key, thumbnail=is_thumb)
        content = path.read_bytes()
        if len(content) != expected_size or hashlib.sha256(content).hexdigest() != expected_hash:
            raise DomainError(404, "This photo is unavailable.")
        return {"path": path, "content": content, "contentType": "image/jpeg" if is_thumb else record["content_type"],
                "extension": ".jpg" if is_thumb else MEDIA_EXTENSIONS[record["content_type"]]}
