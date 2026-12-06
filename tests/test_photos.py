"""Private local photo albums and wall-display photo access."""
import importlib
from io import BytesIO
import tempfile
import unittest
from pathlib import Path
from PIL import Image

from app import database

def image_bytes(format_name):
    image = BytesIO()
    mode = "RGB" if format_name == "JPEG" else "RGBA"
    pixel = (35, 90, 60) if mode == "RGB" else (35, 90, 60, 255)
    Image.new(mode, (1, 1), pixel).save(image, format=format_name)
    return image.getvalue()


PNG = image_bytes("PNG")
JPEG = image_bytes("JPEG")
MP4 = b"\x00\x00\x00\x20ftypisom\x00\x00\x02\x00isomiso2avc1mp41"
EXTENDED_MP4 = b"\x00\x00\x00\x01ftyp" + (40).to_bytes(8, "big") + MP4[8:]
OVERSIZED_EXTENDED_MP4 = b"\x00\x00\x00\x01ftyp" + (64).to_bytes(8, "big") + MP4[8:]


class PhotosTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.service = importlib.import_module("app.photos")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="household-six-photos-")
        self.path = Path(self.temp.name) / "household.sqlite3"
        self.files = Path(self.temp.name) / "private-photos"
        database.migrate(self.path)
        self.engine = database.engine(self.path)
        with self.engine.begin() as con:
            con.exec_driver_sql("INSERT INTO households(id,name) VALUES('home','Home'),('other','Other')")
            con.exec_driver_sql("""INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                VALUES('owner','home','owner','unused','Owner','owner'),
                      ('admin','home','admin','unused','Administrator','admin'),
                      ('adult','home','adult','unused','Adult','adult'),
                      ('child','home','child','unused','Child','child'),
                      ('display','home','display','unused','Display','display'),
                      ('foreign','other','foreign','unused','Foreign','owner')""")

    def tearDown(self):
        database.engine.cache_clear()
        self.temp.cleanup()

    def actor(self, member="owner"):
        with self.engine.connect() as con:
            return dict(con.exec_driver_sql("SELECT id,household_id,role FROM users WHERE id=?", (member,)).mappings().one())

    def mutation(self, suffix, **fields):
        return {"mutationId": f"123e4567-e89b-42d3-a456-{suffix:012d}", **fields}

    def create(self, suffix, *, scope="household", display=True, album="Family", caption="Sunday walk"):
        fields = self.mutation(suffix, album=album, caption=caption, accessScope=scope,
            displayAllowed=display, originalName="../../family.png", contentType="image/png",
            fileSize=len(PNG), thumbnailSize=len(JPEG))
        return self.service.write(self.engine, self.actor(), "photo.create", None, fields,
            file_bytes=PNG, thumbnail_bytes=JPEG, file_root=self.files)

    def create_video(self, suffix, *, scope="household", display=True):
        fields = self.mutation(suffix, album="Family", caption="Birthday clip", accessScope=scope,
            displayAllowed=display, originalName="party.mp4", contentType="video/mp4",
            fileSize=len(MP4), thumbnailSize=len(JPEG))
        return self.service.write(self.engine, self.actor(), "photo.create", None, fields,
            file_bytes=MP4, thumbnail_bytes=JPEG, file_root=self.files)

    def test_album_metadata_is_searchable_and_photo_access_is_household_scoped(self):
        family = self.create(1)[1]
        private = self.create(2, scope="adults", display=False, album="Documents", caption="Private note")[1]
        self.assertEqual([photo["id"] for photo in self.service.load(self.engine, self.actor(), query="walk")["photos"]], [family["id"]])
        self.assertEqual([photo["id"] for photo in self.service.load(self.engine, self.actor("child"))["photos"]], [family["id"]])
        self.assertEqual([photo["id"] for photo in self.service.display(self.engine, self.actor("display"))["photos"]], [family["id"]])
        with self.assertRaises(self.service.DomainError) as denied:
            self.service.read_file(self.engine, self.actor("child"), private["id"], self.files, thumbnail=False)
        self.assertEqual(denied.exception.status, 404)
        with self.assertRaises(self.service.DomainError) as isolated:
            self.service.read_file(self.engine, self.actor("foreign"), family["id"], self.files, thumbnail=True)
        self.assertEqual(isolated.exception.status, 404)

    def test_load_visibility_keeps_household_and_display_access_separate(self):
        household = self.create(4, display=False, album="Household only")[1]
        display = self.create(5, display=True, album="Display approved")[1]
        private = self.create(6, scope="adults", display=False, album="Adult only")[1]

        for member in ("owner", "admin", "adult"):
            with self.subTest(member=member):
                self.assertCountEqual(
                    [photo["id"] for photo in self.service.load(self.engine, self.actor(member))["photos"]],
                    [private["id"], display["id"], household["id"]],
                )
        self.assertCountEqual(
            [photo["id"] for photo in self.service.load(self.engine, self.actor("child"))["photos"]],
            [display["id"], household["id"]],
        )
        with self.assertRaises(self.service.DomainError) as denied:
            self.service.load(self.engine, self.actor("display"))
        self.assertEqual(denied.exception.status, 403)
        self.assertEqual(
            [photo["id"] for photo in self.service.display(self.engine, self.actor("display"))["photos"]],
            [display["id"]],
        )
        self.assertEqual(
            self.service.load(self.engine, self.actor("child"))["albums"],
            ["Display approved", "Household only"],
        )

    def test_photo_and_thumbnail_are_private_generated_files_with_verified_hashes(self):
        photo = self.create(3)[1]
        original = self.service.read_file(self.engine, self.actor(), photo["id"], self.files, thumbnail=False)
        thumbnail = self.service.read_file(self.engine, self.actor("display"), photo["id"], self.files, thumbnail=True)
        self.assertEqual((original["content"], original["contentType"]), (PNG, "image/png"))
        self.assertEqual((thumbnail["content"], thumbnail["contentType"]), (JPEG, "image/jpeg"))
        files = list(self.files.iterdir())
        self.assertEqual(len(files), 2)
        self.assertTrue(all(path.parent.resolve() == self.files.resolve() for path in files))
        self.assertTrue(all(path.stat().st_mode & 0o777 == 0o600 for path in files))
        next(path for path in files if path.stat().st_size == len(PNG)).write_bytes(b"changed")
        with self.assertRaises(self.service.DomainError):
            self.service.read_file(self.engine, self.actor(), photo["id"], self.files, thumbnail=False)

    def test_supported_video_is_stored_for_authorized_direct_playback_without_transcoding(self):
        video = self.create_video(30)[1]
        self.assertEqual((video["contentType"], video["mediaType"]), ("video/mp4", "video"))
        original = self.service.read_file(self.engine, self.actor(), video["id"], self.files, thumbnail=False)
        self.assertEqual((original["content"], original["contentType"], original["extension"]),
                         (MP4, "video/mp4", ".mp4"))
        wall = self.service.read_file(self.engine, self.actor("display"), video["id"], self.files, thumbnail=True)
        self.assertEqual(wall["contentType"], "image/jpeg")
        self.assertEqual(self.service.display(self.engine, self.actor("display"))["photos"][0]["id"], video["id"])
        self.assertEqual(self.service.read_file(self.engine, self.actor("child"), video["id"], self.files,
                                                thumbnail=False)["content"], MP4)
        private_video = self.create_video(32, scope="adults", display=False)[1]
        with self.assertRaises(self.service.DomainError) as private:
            self.service.read_file(self.engine, self.actor("child"), private_video["id"], self.files, thumbnail=False)
        self.assertEqual(private.exception.status, 404)

    def test_photo_mutations_advance_durable_household_revision_after_video_migration(self):
        with self.engine.connect() as connection:
            before = connection.exec_driver_sql(
                "SELECT revision FROM household_revisions WHERE household_id='home'",
            ).scalar_one()
            triggers = {row[0] for row in connection.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'household_revision_photos_%'",
            )}
        self.assertEqual(triggers, {
            "household_revision_photos_insert", "household_revision_photos_update", "household_revision_photos_delete",
        })
        with self.engine.begin() as connection:
            connection.exec_driver_sql("""INSERT INTO photos(id,household_id,album,access_scope,original_name,
                storage_key,thumbnail_key,content_type,size_bytes,sha256,thumbnail_size_bytes,thumbnail_sha256,created_by)
                VALUES('revision-photo','home','Family','household','photo.png',
                '11111111111111111111111111111111.png','22222222222222222222222222222222.jpg',
                'image/png',1,'a',1,'b','owner')""")
            inserted = connection.exec_driver_sql(
                "SELECT revision FROM household_revisions WHERE household_id='home'",
            ).scalar_one()
            connection.exec_driver_sql("UPDATE photos SET caption='updated' WHERE id='revision-photo'")
            updated = connection.exec_driver_sql(
                "SELECT revision FROM household_revisions WHERE household_id='home'",
            ).scalar_one()
            connection.exec_driver_sql("DELETE FROM photos WHERE id='revision-photo'")
            deleted = connection.exec_driver_sql(
                "SELECT revision FROM household_revisions WHERE household_id='home'",
            ).scalar_one()
        self.assertLess(before, inserted)
        self.assertLess(inserted, updated)
        self.assertLess(updated, deleted)

    def test_video_signature_and_size_are_validated(self):
        fields = self.mutation(31, album="Family", caption="Bad", accessScope="household", displayAllowed=False,
            originalName="bad.mp4", contentType="video/mp4", fileSize=len(PNG), thumbnailSize=len(JPEG))
        with self.assertRaises(self.service.DomainError) as bad_signature:
            self.service.write(self.engine, self.actor(), "photo.create", None, fields,
                file_bytes=PNG, thumbnail_bytes=JPEG, file_root=self.files)
        self.assertEqual(bad_signature.exception.status, 422)
        self.assertLessEqual(len(MP4), self.service.MAX_VIDEO_SIZE)
        with self.assertRaises(self.service.DomainError) as too_large:
            self.service._checked_media("video/mp4", bytes(self.service.MAX_VIDEO_SIZE + 1))
        self.assertEqual(too_large.exception.status, 422)

    def test_extended_mp4_box_size_must_fit_upload(self):
        self.assertEqual(self.service._checked_media("video/mp4", EXTENDED_MP4), "video/mp4")
        with self.assertRaises(self.service.DomainError) as oversized:
            self.service._checked_media("video/mp4", OVERSIZED_EXTENDED_MP4)
        self.assertEqual(oversized.exception.status, 422)

    def test_video_migration_preserves_photos_and_refuses_downgrade_with_video_data(self):
        from alembic import command, config

        legacy = self.create(33)[1]
        video = self.create_video(34)[1]
        settings = config.Config()
        settings.set_main_option("script_location", str(database.ROOT / "app" / "db_migrations"))
        with self.engine.connect() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            settings.attributes["connection"] = connection
            with self.assertRaisesRegex(RuntimeError, "video records exist"):
                command.downgrade(settings, "040_household_calendars")
            connection.rollback()
        with self.engine.connect() as connection:
            rows = connection.exec_driver_sql("SELECT id,content_type FROM photos ORDER BY id").all()
            self.assertEqual(set(rows), {(legacy["id"], "image/png"), (video["id"], "video/mp4")})
            self.assertEqual(connection.exec_driver_sql("SELECT count(*) FROM schema_migrations WHERE version=41").scalar_one(), 1)

    def test_video_migration_upgrade_preserves_existing_photo_metadata(self):
        from alembic import command, config

        temp = tempfile.TemporaryDirectory(prefix="household-six-photo-video-migration-")
        path = Path(temp.name) / "legacy.sqlite3"
        engine = database.engine(path)
        settings = config.Config()
        settings.set_main_option("script_location", str(database.ROOT / "app" / "db_migrations"))
        try:
            with engine.connect() as connection:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
                settings.attributes["connection"] = connection
                command.upgrade(settings, "040_household_calendars")
                connection.commit()
            with engine.begin() as connection:
                connection.exec_driver_sql("INSERT INTO households(id,name) VALUES('home','Home')")
                connection.exec_driver_sql("""INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                    VALUES('owner','home','owner','unused','Owner','owner')""")
                connection.exec_driver_sql("""INSERT INTO photos(id,household_id,album,caption,access_scope,display_allowed,
                    original_name,storage_key,thumbnail_key,content_type,size_bytes,sha256,thumbnail_size_bytes,
                    thumbnail_sha256,created_by) VALUES('legacy-photo','home','Family','Old caption','household',1,
                    'old.png','aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.png','bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb.jpg',
                    'image/png',10,'a',12,'b','owner')""")
            with engine.connect() as connection:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
                settings.attributes["connection"] = connection
                command.upgrade(settings, "head")
                connection.commit()
            with engine.connect() as connection:
                photo = connection.exec_driver_sql("SELECT id,album,caption,storage_key,content_type,size_bytes FROM photos").one()
                self.assertEqual(photo, ("legacy-photo", "Family", "Old caption",
                    "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.png", "image/png", 10))
        finally:
            database.engine.cache_clear()
            temp.cleanup()

    def test_image_only_video_downgrade_recreates_photo_revision_triggers(self):
        from alembic import command, config

        settings = config.Config()
        settings.set_main_option("script_location", str(database.ROOT / "app" / "db_migrations"))
        with self.engine.connect() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            settings.attributes["connection"] = connection
            command.downgrade(settings, "040_household_calendars")
            connection.commit()
        with self.engine.connect() as connection:
            triggers = {row[0] for row in connection.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'household_revision_photos_%'",
            )}
        self.assertEqual(triggers, {
            "household_revision_photos_insert", "household_revision_photos_update", "household_revision_photos_delete",
        })

    def test_management_is_adult_only_and_display_approval_fails_closed(self):
        for member in ("child", "display"):
            with self.subTest(member=member), self.assertRaises(self.service.DomainError) as denied:
                self.service.write(self.engine, self.actor(member), "photo.create", None,
                    self.mutation(4, album="Family", caption="No", accessScope="household", displayAllowed=True,
                        originalName="no.png", contentType="image/png", fileSize=len(PNG), thumbnailSize=len(JPEG)),
                    file_bytes=PNG, thumbnail_bytes=JPEG, file_root=self.files)
            self.assertEqual(denied.exception.status, 403)
        with self.assertRaises(self.service.DomainError):
            self.create(5, scope="adults", display=True)
        hidden = self.create(6, display=False)[1]
        self.assertNotIn(hidden["id"], [photo["id"] for photo in self.service.display(self.engine, self.actor())["photos"]])

    def test_upload_rejects_mismatched_or_oversized_thumbnails_and_replays_exact_bytes(self):
        first = self.create(7)[1]
        replay = self.create(7)[1]
        self.assertEqual(replay["id"], first["id"])
        fields = self.mutation(8, album="Family", caption="Bad thumbnail", accessScope="household",
            displayAllowed=False, originalName="bad.png", contentType="image/png", fileSize=len(PNG), thumbnailSize=5)
        with self.assertRaises(self.service.DomainError):
            self.service.write(self.engine, self.actor(), "photo.create", None, fields,
                file_bytes=PNG, thumbnail_bytes=b"bad!!", file_root=self.files)

    def test_webp_dimensions_are_bounded_before_photo_storage(self):
        width = (20000 - 1).to_bytes(3, "little")
        height = (20000 - 1).to_bytes(3, "little")
        webp = b"RIFF" + (22).to_bytes(4, "little") + b"WEBPVP8X" + (10).to_bytes(4, "little")
        webp += b"\x00\x00\x00\x00" + width + height
        with self.assertRaises(self.service.DomainError) as rejected:
            self.service._checked_image("image/webp", webp)
        self.assertEqual(rejected.exception.status, 422)

    def test_favorites_caption_and_album_updates_require_current_version(self):
        photo = self.create(9)[1]
        updated = self.service.write(self.engine, self.actor(), "photo.update", photo["id"],
            self.mutation(10, expectedVersion=photo["version"], album="Camping", caption="Lake trip",
                favorite=True, displayAllowed=False, accessScope="household"))[1]
        self.assertEqual((updated["album"], updated["caption"], updated["favorite"]), ("Camping", "Lake trip", True))
        self.assertEqual(self.service.load(self.engine, self.actor(), favorites_only=True)["photos"][0]["id"], photo["id"])
        with self.assertRaises(self.service.DomainError) as stale:
            self.service.write(self.engine, self.actor(), "photo.update", photo["id"],
                self.mutation(11, expectedVersion=photo["version"], album="Lost update", caption="",
                    favorite=False, displayAllowed=False, accessScope="household"))
        self.assertEqual(stale.exception.status, 409)

    def test_slideshow_settings_are_versioned_bounded_and_adult_managed(self):
        payload = {"csrf": "csrf-token", "intervalSeconds": 25, "playbackOrder": "random", "expectedVersion": 0,
            "mutationId": "123e4567-e89b-42d3-a456-000000000020"}
        saved = self.service.update_preferences(self.engine, self.actor(), payload)
        self.assertEqual(saved, {"intervalSeconds": 25, "playbackOrder": "random", "version": 1})
        self.assertEqual(self.service.display(self.engine, self.actor("display"))["preferences"], saved)
        self.assertEqual(self.service.update_preferences(self.engine, self.actor(), payload), saved)
        with self.assertRaises(self.service.DomainError) as denied:
            self.service.update_preferences(self.engine, self.actor("child"), {
                **payload, "mutationId": "123e4567-e89b-42d3-a456-000000000021"})
        self.assertEqual(denied.exception.status, 403)
        with self.assertRaises(self.service.DomainError) as stale:
            self.service.update_preferences(self.engine, self.actor(), {
                **payload, "expectedVersion": 0, "mutationId": "123e4567-e89b-42d3-a456-000000000022"})
        self.assertEqual(stale.exception.status, 409)
        for invalid in (
            {**payload, "intervalSeconds": 301, "mutationId": "123e4567-e89b-42d3-a456-000000000023"},
            {**payload, "playbackOrder": [], "mutationId": "123e4567-e89b-42d3-a456-000000000024"},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(self.service.DomainError) as rejected:
                self.service.update_preferences(self.engine, self.actor(), invalid)
            self.assertEqual(rejected.exception.status, 422)

    def test_archived_photos_are_not_listed_or_downloadable(self):
        photo = self.create(12)[1]
        status, _, _ = self.service.write(self.engine, self.actor(), "photo.archive", photo["id"],
            self.mutation(13, expectedVersion=photo["version"]))
        self.assertEqual(status, 204)
        self.assertEqual(self.service.load(self.engine, self.actor())["photos"], [])
        with self.assertRaises(self.service.DomainError) as archived:
            self.service.read_file(self.engine, self.actor(), photo["id"], self.files, thumbnail=False)
        self.assertEqual(archived.exception.status, 404)


if __name__ == "__main__":
    unittest.main()
