"""Authenticated local document metadata and opaque file storage."""
import hashlib
from io import BytesIO
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import uuid
import warnings
from datetime import datetime, timezone

from PIL import Image

from app import permissions
from app.mutations import DomainError, Mutation, clean, expected_version, row, statement
from app.parser_sandbox import run_limited_parser

MAX_SIZE = 10 * 1024 * 1024
MAX_IMAGE_EDGE = 10_000
MAX_IMAGE_PIXELS = 20_000_000
MAX_IMAGE_FRAMES = 100
ADULT_ROLES = {"owner", "admin", "adult"}
CATEGORIES = {"identity", "insurance", "medical", "home", "vehicle", "school", "other"}
MIME_EXTENSIONS = {"application/pdf": ".pdf", "image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}
IMAGE_FORMATS = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP"}
STORAGE_KEY = re.compile(r"^[0-9a-f]{32}\.(?:pdf|png|jpg|webp)$")


def _adult(user):
    if user["role"] not in ADULT_ROLES or not permissions.allowed(user["role"], "documents.manage"):
        raise DomainError(403, "Only an adult can manage household documents.")


def _can_read(user, record):
    return (permissions.allowed(user["role"], "documents.read") and
            (record["access_scope"] == "household" or user["role"] in ADULT_ROLES))


def _visible_record(connection, user, identifier, *, archived=False):
    query = "SELECT * FROM documents WHERE id=:id AND household_id=:household"
    if not archived:
        query += " AND archived_at IS NULL"
    record = row(connection, query, id=identifier, household=user["household_id"])
    if not record or not _can_read(user, record):
        raise DomainError(404, "This document was not found.")
    return record


def _filename(value):
    if not isinstance(value, str) or len(value) > 300 or "\r" in value or "\n" in value or "\x00" in value:
        raise DomainError(422, "Choose a valid file name.")
    base = value.replace("\\", "/").split("/")[-1]
    base = clean(base, 180, required=True)
    if base in {".", ".."}:
        raise DomainError(422, "Choose a valid file name.")
    return base


def _validate_image(content_type, content):
    expected_format = IMAGE_FORMATS[content_type]
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(content), formats=(expected_format,)) as image:
                width, height = image.size
                frame_count = getattr(image, "n_frames", 1)
                if (image.format != expected_format or not 1 <= width <= MAX_IMAGE_EDGE
                        or not 1 <= height <= MAX_IMAGE_EDGE or width * height > MAX_IMAGE_PIXELS
                        or not 1 <= frame_count <= MAX_IMAGE_FRAMES
                        or width * height * frame_count > MAX_IMAGE_PIXELS):
                    raise ValueError("Unsupported image dimensions or frame count")
                image.verify()
            with Image.open(BytesIO(content), formats=(expected_format,)) as image:
                if (image.format != expected_format or image.size != (width, height)
                        or getattr(image, "n_frames", 1) != frame_count):
                    raise ValueError("Image metadata changed during verification")
                for frame_index in range(frame_count):
                    image.seek(frame_index)
                    image.load()
    except Exception:
        raise DomainError(422, "The selected file type does not match its content.") from None


def _pdf_xref_target(content):
    """Require the final startxref to address an xref table or xref stream."""
    tail_start = max(0, len(content) - 4096)
    footer = re.search(rb"startxref[\x00\x09\x0a\x0c\x0d\x20]+([0-9]{1,20})"
                       rb"[\x00\x09\x0a\x0c\x0d\x20]+%%EOF[\x00\x09\x0a\x0c\x0d\x20]*\Z",
                       content[tail_start:])
    if footer is None:
        return False
    offset = int(footer.group(1))
    if offset >= len(content):
        return False
    target = content[offset:]
    if target.startswith(b"xref") and len(target) > 4 and target[4] in b"\x00\x09\x0a\x0c\x0d\x20":
        return True
    object_header = re.match(rb"[0-9]+[\x00\x09\x0a\x0c\x0d\x20]+[0-9]+"
                             rb"[\x00\x09\x0a\x0c\x0d\x20]+obj\b", target)
    if object_header is None:
        return False
    stream_at = target.find(b"stream", object_header.end(), object_header.end() + 65_536)
    if stream_at < 0:
        return False
    dictionary = target[object_header.end():stream_at]
    return bool(re.search(rb"/Type\s*/XRef\b", dictionary)
                and re.search(rb"/W\s*\[\s*[0-9]+\s+[0-9]+\s+[0-9]+\s*\]", dictionary))


def _validate_pdf(content):
    """Validate basic xref structure and parse the PDF in the bounded sandbox."""
    error = DomainError(422, "The selected file type does not match its content.")
    if not _pdf_xref_target(content):
        raise error
    executable = shutil.which("pdfinfo", path=os.environ.get("PATH", os.defpath))
    if not executable:
        raise error
    environment = {"PATH": os.environ.get("PATH", os.defpath)}
    try:
        with tempfile.TemporaryDirectory(prefix="household-six-pdf-") as directory:
            path = Path(directory) / "upload.pdf"
            path.write_bytes(content)
            os.chmod(path, 0o600)
            with tempfile.TemporaryFile() as report, tempfile.TemporaryFile() as diagnostics:
                run_limited_parser([executable, str(path)], kind="pdf", read_paths=(str(path),),
                    timeout=12, env=environment, stdout=report, stderr=diagnostics)
                report.seek(0)
                output = report.read(65_537)
                diagnostics.seek(0)
                errors = diagnostics.read(65_537)
        if len(output) > 65_536 or len(errors) > 65_536 or errors:
            raise error
        match = re.search(rb"^Pages:\s+([0-9]{1,6})\s*$", output, re.MULTILINE)
        if match is None or not 1 <= int(match.group(1)) <= 999_999:
            raise error
    except DomainError:
        raise
    except (OSError, ValueError, subprocess.SubprocessError, TypeError):
        raise error from None


def _detected_type(content_type, content):
    if not isinstance(content_type, str) or content_type not in MIME_EXTENSIONS or not isinstance(content, bytes) or not content or len(content) > MAX_SIZE:
        raise DomainError(422, "Choose a supported PDF or image up to 10 MB.")
    detected = None
    if content.startswith(b"%PDF-") and b"%%EOF" in content[-2048:]:
        _validate_pdf(content)
        detected = "application/pdf"
    elif content_type in IMAGE_FORMATS:
        _validate_image(content_type, content)
        detected = content_type
    if detected != content_type:
        raise DomainError(422, "The selected file type does not match its content.")
    return detected


def _root(file_root):
    root = Path(file_root).expanduser()
    if root.exists() and root.is_symlink():
        raise DomainError(500, "Document storage is unavailable.")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(root, 0o700)
    if not root.is_dir():
        raise DomainError(500, "Document storage is unavailable.")
    return root.resolve()


def _stored_path(file_root, storage_key):
    if not isinstance(storage_key, str) or not STORAGE_KEY.fullmatch(storage_key):
        raise DomainError(404, "This document was not found.")
    root = _root(file_root)
    target = root / storage_key
    if target.parent != root or target.is_symlink() or not target.is_file():
        raise DomainError(404, "This document is unavailable.")
    return target


def _attachments(connection, user, document_id):
    links = statement(connection, """SELECT target_type AS type,target_id AS targetId FROM document_links
        WHERE household_id=:household AND document_id=:document ORDER BY target_type,target_id""",
        household=user["household_id"], document=document_id).mappings()
    queries = {
        "event": "SELECT title FROM items WHERE id=:id AND household_id=:household AND kind='event'",
        "maintenance": "SELECT title FROM maintenance_schedules WHERE id=:id AND household_id=:household",
        "vehicle": "SELECT make || ' ' || model || CASE WHEN nickname='' THEN '' ELSE ' · ' || nickname END title FROM vehicles WHERE id=:id AND household_id=:household",
    }
    result = []
    for link in links:
        title = "Household record"
        if link["type"] == "event" or user["role"] in ADULT_ROLES:
            target = row(connection, queries[link["type"]], id=link["targetId"], household=user["household_id"])
            title = target["title"] if target else "Archived record"
        result.append({"type": link["type"], "targetId": link["targetId"], "targetTitle": title})
    return result


def _json(connection, user, record):
    return {"id": record["id"], "title": record["title"], "description": record["description"],
            "category": record["category"], "accessScope": record["access_scope"],
            "originalName": record["original_name"], "contentType": record["content_type"],
            "sizeBytes": record["size_bytes"], "createdAt": record["created_at"],
            "version": record["version"], "previewUrl": f"/api/documents/{record['id']}/preview",
            "downloadUrl": f"/api/documents/{record['id']}/download",
            "attachments": _attachments(connection, user, record["id"])}


def load(database, user, query="", category=""):
    if not permissions.allowed(user["role"], "documents.read"):
        raise DomainError(403, "This account cannot access household documents.")
    query = clean(query, 120)
    if not isinstance(category, str) or category and category not in CATEGORIES:
        raise DomainError(422, "Choose a valid document category filter.")
    conditions = ["household_id=:household", "archived_at IS NULL"]
    values = {"household": user["household_id"], "query": query, "category": category}
    if user["role"] not in ADULT_ROLES:
        conditions.append("access_scope='household'")
    if category:
        conditions.append("category=:category")
    if query:
        conditions.append("instr(lower(title || ' ' || original_name || ' ' || description || ' ' || category),lower(:query))>0")
    sql = "SELECT * FROM documents WHERE " + " AND ".join(conditions) + " ORDER BY created_at DESC,id LIMIT 250"
    with database.connect() as connection:
        records = statement(connection, sql, **values).mappings()
        return {"documents": [_json(connection, user, record) for record in records]}


def _target_exists(connection, household, target_type, target_id):
    queries = {
        "event": """SELECT 1 FROM items i JOIN calendar_events c ON c.item_id=i.id AND c.household_id=i.household_id
            WHERE i.id=:id AND i.household_id=:household AND i.kind='event' AND i.deleted_at IS NULL""",
        "maintenance": """SELECT 1 FROM maintenance_schedules s JOIN maintenance_assets a
            ON a.id=s.asset_id AND a.household_id=s.household_id WHERE s.id=:id AND s.household_id=:household
            AND s.active=1 AND a.archived_at IS NULL""",
        "vehicle": "SELECT 1 FROM vehicles WHERE id=:id AND household_id=:household AND archived_at IS NULL",
    }
    if not isinstance(target_type, str) or target_type not in queries or not isinstance(target_id, str) or not target_id or len(target_id) > 100:
        raise DomainError(422, "Choose an available event, maintenance record or vehicle.")
    if not row(connection, queries[target_type], id=target_id, household=household):
        raise DomainError(404, "The linked household record was not found.")


def targets(database, user):
    _adult(user)
    with database.connect() as connection:
        events = statement(connection, """SELECT i.id,i.title FROM items i JOIN calendar_events c
            ON c.item_id=i.id AND c.household_id=i.household_id WHERE i.household_id=:household
            AND i.kind='event' AND i.deleted_at IS NULL ORDER BY c.starts_at LIMIT 250""",
            household=user["household_id"]).mappings()
        maintenance = statement(connection, """SELECT s.id,s.title FROM maintenance_schedules s JOIN maintenance_assets a
            ON a.id=s.asset_id AND a.household_id=s.household_id WHERE s.household_id=:household AND s.active=1
            AND a.archived_at IS NULL ORDER BY s.due_on LIMIT 250""", household=user["household_id"]).mappings()
        vehicles = statement(connection, """SELECT id,make || ' ' || model || CASE WHEN nickname='' THEN '' ELSE ' · ' || nickname END title
            FROM vehicles WHERE household_id=:household AND archived_at IS NULL ORDER BY make,model LIMIT 250""",
            household=user["household_id"]).mappings()
        return ([{"id": item["id"], "title": item["title"], "type": "event"} for item in events] +
                [{"id": item["id"], "title": item["title"], "type": "maintenance"} for item in maintenance] +
                [{"id": item["id"], "title": item["title"], "type": "vehicle"} for item in vehicles])


def _link(connection, household, document_id, data):
    target_type, target_id = data.get("targetType", ""), data.get("targetId", "")
    if not isinstance(target_type, str) or not isinstance(target_id, str):
        raise DomainError(422, "Choose both an attachment type and record.")
    if bool(target_type) != bool(target_id):
        raise DomainError(422, "Choose both an attachment type and record.")
    if target_type:
        _target_exists(connection, household, target_type, target_id)
        statement(connection, """INSERT INTO document_links(id,household_id,document_id,target_type,target_id)
            VALUES(:id,:household,:document,:type,:target)""", id=str(uuid.uuid4()), household=household,
            document=document_id, type=target_type, target=target_id)


def write(database, user, operation, target, data, *, file_bytes=None, file_root=None):
    _adult(user)
    if operation == "document.create":
        data = {key: value for key, value in data.items() if key != "fileSha256"}
        if isinstance(file_bytes, bytes):
            data["fileSha256"] = hashlib.sha256(file_bytes).hexdigest()
    household, actor = user["household_id"], user["id"]
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        mutation = Mutation(connection, user, operation, data, target)
        entity = mutation.replay_id or target or str(uuid.uuid4())
        final_path = None
        temp_path = None
        try:
            if operation == "document.create":
                if mutation.replay_id:
                    return 201, _json(connection, user, _visible_record(connection, user, entity, archived=True)), None
                if not isinstance(file_bytes, bytes):
                    raise DomainError(422, "Select a document to upload.")
                if row(connection, "SELECT COUNT(*) amount FROM documents WHERE household_id=:household AND created_by=:actor AND created_at>=datetime('now','-1 hour')",
                        household=household, actor=actor)["amount"] >= 30:
                    raise DomainError(429, "The upload limit has been reached. Try again later.")
                content_type = _detected_type(data.get("contentType"), file_bytes)
                original_name = _filename(data.get("originalName"))
                category = data.get("category")
                access_scope = data.get("accessScope")
                if not isinstance(category, str) or category not in CATEGORIES or not isinstance(access_scope, str) or access_scope not in {"adults", "household"}:
                    raise DomainError(422, "Choose a valid document category and access level.")
                if category == "medical" and access_scope != "adults":
                    raise DomainError(422, "Medical documents must be restricted to adults.")
                if data.get("fileSize") != len(file_bytes):
                    raise DomainError(422, "The uploaded file size did not match.")
                fields = {"title": clean(data.get("title"), 120, required=True),
                          "description": clean(data.get("description", ""), 2000),
                          "category": category, "scope": access_scope,
                          "name": original_name, "key": "",
                          "type": content_type, "size": len(file_bytes),
                          "sha256": hashlib.sha256(file_bytes).hexdigest()}
                root = _root(file_root)
                temp_path = root / ("." + uuid.uuid4().hex + ".upload")
                fd = os.open(temp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as stream:
                    stream.write(file_bytes)
                    stream.flush()
                    os.fsync(stream.fileno())
                for _ in range(5):
                    storage_key = uuid.uuid4().hex + MIME_EXTENSIONS[content_type]
                    candidate_path = root / storage_key
                    if row(connection, "SELECT 1 FROM documents WHERE storage_key=:key", key=storage_key) or candidate_path.exists():
                        continue
                    try:
                        os.link(temp_path, candidate_path)
                    except FileExistsError:
                        continue
                    fields["key"] = storage_key
                    final_path = candidate_path
                    break
                if final_path is None:
                    raise DomainError(503, "Document storage could not complete. Try again.")
                temp_path.unlink()
                temp_path = None
                directory_fd = os.open(root, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
                temp_path = None
                statement(connection, """INSERT INTO documents(id,household_id,title,description,category,access_scope,
                    original_name,storage_key,content_type,size_bytes,sha256,created_by)
                    VALUES(:id,:household,:title,:description,:category,:scope,:name,:key,:type,:size,:sha256,:actor)""",
                    id=entity, household=household, actor=actor, **fields)
                _link(connection, household, entity, data)
                mutation.finish(entity, 1)
                connection.commit()
                return 201, _json(connection, user, _visible_record(connection, user, entity)), entity

            previous = _visible_record(connection, user, target, archived=operation == "document.archive" or bool(mutation.replay_id))
            if mutation.replay_id:
                return 200, _json(connection, user, previous), None
            version = expected_version(data)
            if version != previous["version"]:
                raise DomainError(409, "This document changed. Refresh and try again.")
            version += 1
            if operation == "document.update":
                category = data.get("category")
                access_scope = data.get("accessScope")
                if not isinstance(category, str) or category not in CATEGORIES or not isinstance(access_scope, str) or access_scope not in {"adults", "household"}:
                    raise DomainError(422, "Choose a valid document category and access level.")
                if category == "medical" and access_scope != "adults":
                    raise DomainError(422, "Medical documents must be restricted to adults.")
                statement(connection, """UPDATE documents SET title=:title,description=:description,category=:category,
                    access_scope=:scope,updated_at=:updated,version=:version WHERE id=:id AND household_id=:household""",
                    title=clean(data.get("title"), 120, required=True),
                    description=clean(data.get("description", ""), 2000), category=category, scope=access_scope,
                    updated=datetime.now(timezone.utc).isoformat(), version=version, id=target, household=household)
            elif operation == "document.archive":
                statement(connection, """UPDATE documents SET archived_at=:at,updated_at=:at,version=:version
                    WHERE id=:id AND household_id=:household""", at=datetime.now(timezone.utc).isoformat(),
                    version=version, id=target, household=household)
            else:
                raise DomainError(404, "This document operation was not found.")
            mutation.finish(target, version)
            connection.commit()
            if operation == "document.archive":
                return 204, None, target
            return 200, _json(connection, user, _visible_record(connection, user, target)), target
        except Exception:
            if connection.in_transaction():
                connection.rollback()
            if temp_path:
                temp_path.unlink(missing_ok=True)
            if final_path:
                final_path.unlink(missing_ok=True)
            raise


def read_file(database, user, identifier, file_root, *, preview):
    if not permissions.allowed(user["role"], "documents.read"):
        raise DomainError(403, "This account cannot access household documents.")
    with database.connect() as connection:
        record = _visible_record(connection, user, identifier)
        if preview and not (record["content_type"].startswith("image/") or record["content_type"] == "application/pdf"):
            raise DomainError(415, "A preview is not available for this file type.")
        path = _stored_path(file_root, record["storage_key"])
        content = path.read_bytes()
        if len(content) != record["size_bytes"] or hashlib.sha256(content).hexdigest() != record["sha256"]:
            raise DomainError(404, "This document is unavailable.")
        return {"path": path, "contentType": record["content_type"], "extension": MIME_EXTENSIONS[record["content_type"]],
                "originalName": record["original_name"], "content": content}
