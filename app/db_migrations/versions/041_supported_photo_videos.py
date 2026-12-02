"""Allow bounded MP4/WebM assets in the existing private photo library."""
from alembic import op

revision = "041_supported_photo_videos"
down_revision = "040_household_calendars"
branch_labels = None
depends_on = None


def _rebuild(connection, allow_video):
    content_types = "'image/png','image/jpeg','image/webp'"
    if allow_video:
        content_types += ",'video/mp4','video/webm'"
        size_check = """((content_type LIKE 'image/%' AND size_bytes BETWEEN 1 AND 10485760)
            OR (content_type LIKE 'video/%' AND size_bytes BETWEEN 1 AND 26214400))"""
    else:
        size_check = "size_bytes BETWEEN 1 AND 10485760"
    connection.exec_driver_sql(f"""CREATE TABLE photos_new (
        id TEXT PRIMARY KEY,
        household_id TEXT NOT NULL REFERENCES households(id) ON DELETE CASCADE,
        album TEXT NOT NULL,
        caption TEXT NOT NULL DEFAULT '',
        access_scope TEXT NOT NULL,
        display_allowed INTEGER NOT NULL DEFAULT 0,
        favorite INTEGER NOT NULL DEFAULT 0,
        original_name TEXT NOT NULL,
        storage_key TEXT NOT NULL UNIQUE,
        thumbnail_key TEXT NOT NULL UNIQUE,
        content_type TEXT NOT NULL,
        size_bytes INTEGER NOT NULL,
        sha256 TEXT NOT NULL,
        thumbnail_size_bytes INTEGER NOT NULL,
        thumbnail_sha256 TEXT NOT NULL,
        created_by TEXT NOT NULL REFERENCES users(id),
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        version INTEGER NOT NULL DEFAULT 1,
        archived_at TEXT,
        CHECK (access_scope IN ('adults','household')),
        CHECK (display_allowed=0 OR access_scope='household'),
        CHECK (favorite IN (0,1) AND display_allowed IN (0,1)),
        CHECK (content_type IN ({content_types})),
        CHECK ({size_check}),
        CHECK (thumbnail_size_bytes BETWEEN 1 AND 262144),
        CHECK (version > 0)
    )""")
    connection.exec_driver_sql("INSERT INTO photos_new SELECT * FROM photos")
    connection.exec_driver_sql("DROP TABLE photos")
    connection.exec_driver_sql("ALTER TABLE photos_new RENAME TO photos")
    connection.exec_driver_sql(
        "CREATE INDEX photos_by_household_album ON photos(household_id,album,archived_at,created_at)"
    )
    connection.exec_driver_sql(
        "CREATE INDEX photos_by_display ON photos(household_id,display_allowed,access_scope,archived_at)"
    )


def _create_photo_revision_triggers(connection):
    for action, source in (("insert", "NEW"), ("update", "NEW"), ("delete", "OLD")):
        trigger = f"household_revision_photos_{action}"
        connection.exec_driver_sql(f'''CREATE TRIGGER "{trigger}" AFTER {action.upper()} ON photos
            WHEN {source}.household_id IS NOT NULL BEGIN
            INSERT INTO household_revisions(household_id,revision) VALUES({source}.household_id,1)
            ON CONFLICT(household_id) DO UPDATE SET revision=revision+1;
            END''')


def upgrade():
    connection = op.get_bind()
    _rebuild(connection, allow_video=True)
    _create_photo_revision_triggers(connection)
    connection.exec_driver_sql("INSERT INTO schema_migrations(version) VALUES (41)")


def downgrade():
    connection = op.get_bind()
    if connection.exec_driver_sql("SELECT 1 FROM photos WHERE content_type LIKE 'video/%' LIMIT 1").first():
        raise RuntimeError("Cannot downgrade photo video support while video records exist.")
    _rebuild(connection, allow_video=False)
    _create_photo_revision_triggers(connection)
    connection.exec_driver_sql("DELETE FROM schema_migrations WHERE version=41")
