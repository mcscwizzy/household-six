"""Private local photo albums and wall-display photo access."""
import importlib
import tempfile
import unittest
from pathlib import Path

from app import database

PNG = (b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\x0dIHDR" + b"\x00\x00\x00\x01\x00\x00\x00\x01"
       + b"\x08\x06\x00\x00\x00\x00\x00\x00\x00" + b"IDAT\x00\x00\x00\x00" + b"IEND\xaeB`\x82")
# Minimal JPEG framing with a 1x1 SOF segment; the service never decodes uploaded pixels.
JPEG = (b"\xff\xd8\xff\xc0\x00\x0b\x08\x00\x01\x00\x01\x03\x01\x11\x00\x02\xff\xd9")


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
