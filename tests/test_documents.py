"""Local authenticated document storage, visibility and attachment controls."""
import importlib
from io import BytesIO
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from sqlalchemy.exc import IntegrityError

from app import database
from pdf_fixtures import valid_pdf, valid_xref_stream_pdf

def image_bytes(format_name):
    image = BytesIO()
    mode = "RGB" if format_name == "JPEG" else "RGBA"
    Image.new(mode, (1, 1), (35, 90, 60) if mode == "RGB" else (35, 90, 60, 255)).save(
        image, format=format_name)
    return image.getvalue()


PNG = image_bytes("PNG")
PDF = valid_pdf()


class DocumentsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.service = importlib.import_module("app.documents")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="household-six-documents-")
        self.path = Path(self.temp.name) / "household.sqlite3"
        self.files = Path(self.temp.name) / "private-documents"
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
            con.exec_driver_sql("INSERT INTO items(id,household_id,kind,title,created_by) VALUES('event','home','event','School meeting','owner')")
            con.exec_driver_sql("""INSERT INTO calendar_events(item_id,household_id,starts_at,ends_at,all_day,calendar_id)
                VALUES('event','home','2026-12-01','2026-12-01',1,
                    (SELECT id FROM calendars WHERE household_id='home' AND is_default=1))""")
            con.exec_driver_sql("""INSERT INTO vehicles(id,household_id,make,model,year,fuel)
                VALUES('car','home','Toyota','Prius',2022,'hybrid')""")

    def tearDown(self):
        database.engine.cache_clear()
        self.temp.cleanup()

    def actor(self, member="owner"):
        with self.engine.connect() as con:
            return dict(con.exec_driver_sql("SELECT id,household_id,role FROM users WHERE id=?", (member,)).mappings().one())

    def mutation(self, suffix, **fields):
        return {"mutationId": f"123e4567-e89b-42d3-a456-{suffix:012d}", **fields}

    def create(self, suffix, *, scope="household", category="other", target_type="", target_id=""):
        fields = self.mutation(suffix, title="School letter", description="Bring the signed form.",
            category=category, accessScope=scope, originalName="../../school-letter.png",
            contentType="image/png", fileSize=len(PNG),
            **({"targetType": target_type, "targetId": target_id} if target_type else {}))
        return self.service.write(self.engine, self.actor(), "document.create", None, fields,
            file_bytes=PNG, file_root=self.files)

    def test_household_documents_are_visible_only_within_access_scope(self):
        family = self.create(1)[1]
        adult = self.create(2, scope="adults", category="medical")[1]
        self.assertEqual(len(self.service.load(self.engine, self.actor())["documents"]), 2)
        child_docs = self.service.load(self.engine, self.actor("child"))["documents"]
        self.assertEqual([doc["id"] for doc in child_docs], [family["id"]])
        with self.assertRaises(self.service.DomainError) as private:
            self.service.read_file(self.engine, self.actor("child"), adult["id"], self.files, preview=True)
        self.assertEqual(private.exception.status, 404)
        with self.assertRaises(self.service.DomainError) as foreign:
            self.service.read_file(self.engine, self.actor("foreign"), family["id"], self.files, preview=False)
        self.assertEqual(foreign.exception.status, 404)
        with self.assertRaises(self.service.DomainError) as display:
            self.service.load(self.engine, self.actor("display"))
        self.assertEqual(display.exception.status, 403)

    def test_upload_content_checks_generated_storage_and_safe_image_preview(self):
        document = self.create(3)[1]
        self.assertEqual(document["originalName"], "school-letter.png")
        preview = self.service.read_file(self.engine, self.actor(), document["id"], self.files, preview=True)
        self.assertEqual((preview["content"], preview["contentType"]), (PNG, "image/png"))
        stored = list(self.files.iterdir())
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0].parent.resolve(), self.files.resolve())
        self.assertTrue(stored[0].name.endswith(".png"))
        self.assertNotIn("school-letter", stored[0].name)
        self.assertEqual(stored[0].stat().st_mode & 0o777, 0o600)

        invalid = self.mutation(4, title="Not an SVG", description="", category="other", accessScope="household",
            originalName="active.svg", contentType="image/svg+xml", fileSize=30)
        with self.assertRaises(self.service.DomainError):
            self.service.write(self.engine, self.actor(), "document.create", None, invalid,
                file_bytes=b"<svg xmlns='http://www.w3.org/2000/svg'></svg>", file_root=self.files)
        mismatched = self.mutation(5, title="Bad signature", description="", category="other", accessScope="household",
            originalName="bad.png", contentType="image/png", fileSize=8)
        with self.assertRaises(self.service.DomainError):
            self.service.write(self.engine, self.actor(), "document.create", None, mismatched,
                file_bytes=b"not image", file_root=self.files)

    def test_image_upload_rejects_invalid_encoded_content_with_matching_headers(self):
        malformed_png = bytearray(PNG)
        malformed_png[PNG.index(b"IDAT") + 4] ^= 0xff
        malformed = (
            ("image/png", "invalid.png", bytes(malformed_png)),
            ("image/jpeg", "invalid.jpg", b"\xff\xd8\xff\x01\x00\x00\xff\xd9"),
            ("image/webp", "invalid.webp", b"RIFF\x08\x00\x00\x00WEBPVP8 \x00\x00\x00\x00"),
        )
        for index, (content_type, filename, content) in enumerate(malformed, 20):
            with self.subTest(content_type=content_type):
                fields = self.mutation(index, title="Malformed image", description="", category="other",
                    accessScope="household", originalName=filename, contentType=content_type,
                    fileSize=len(content))
                with self.assertRaises(self.service.DomainError) as rejected:
                    self.service.write(self.engine, self.actor(), "document.create", None, fields,
                        file_bytes=content, file_root=self.files)
                self.assertEqual(rejected.exception.status, 422)

    def test_image_upload_enforces_edge_and_animated_frame_limits(self):
        oversized = BytesIO()
        Image.new("RGB", (10_001, 1), (35, 90, 60)).save(oversized, format="PNG")
        frames = [Image.new("RGB", (2, 2), (index, 20, 30)) for index in range(101)]
        animated = BytesIO()
        frames[0].save(animated, format="WEBP", save_all=True, append_images=frames[1:],
            duration=100, loop=0, lossless=True)
        cases = (("image/png", "oversized.png", oversized.getvalue()),
                 ("image/webp", "too-many-frames.webp", animated.getvalue()))
        for index, (content_type, filename, content) in enumerate(cases, 30):
            with self.subTest(filename=filename):
                fields = self.mutation(index, title="Oversized image", description="", category="other",
                    accessScope="household", originalName=filename, contentType=content_type,
                    fileSize=len(content))
                with self.assertRaises(self.service.DomainError) as rejected:
                    self.service.write(self.engine, self.actor(), "document.create", None, fields,
                        file_bytes=content, file_root=self.files)
                self.assertEqual(rejected.exception.status, 422)

    def test_valid_static_png_jpeg_and_webp_uploads_are_decoded(self):
        for index, (format_name, content_type, extension) in enumerate((
                ("PNG", "image/png", ".png"), ("JPEG", "image/jpeg", ".jpg"),
                ("WEBP", "image/webp", ".webp")), 23):
            with self.subTest(format=format_name):
                content = image_bytes(format_name)
                fields = self.mutation(index, title="Valid image", description="", category="other",
                    accessScope="household", originalName=f"valid{extension}", contentType=content_type,
                    fileSize=len(content))
                status, document, _ = self.service.write(self.engine, self.actor(), "document.create", None,
                    fields, file_bytes=content, file_root=self.files)
                self.assertEqual(status, 201)
                preview = self.service.read_file(self.engine, self.actor(), document["id"], self.files,
                    preview=True)
                self.assertEqual(preview["contentType"], content_type)

    def test_pdf_is_available_to_authorized_members_as_a_preview(self):
        fields = self.mutation(14, title="School record", description="", category="school",
            accessScope="household", originalName="school-record.pdf", contentType="application/pdf",
            fileSize=len(PDF))
        _, document, _ = self.service.write(self.engine, self.actor(), "document.create", None, fields,
            file_bytes=PDF, file_root=self.files)
        preview = self.service.read_file(self.engine, self.actor("child"), document["id"], self.files, preview=True)
        self.assertEqual((preview["content"], preview["contentType"]), (PDF, "application/pdf"))

    def test_pdf_upload_rejects_invalid_cross_reference_before_storage(self):
        malformed = PDF.replace(b"startxref\n", b"startxref\n999999\n")
        fields = self.mutation(15, title="Malformed PDF", description="", category="school",
            accessScope="household", originalName="malformed.pdf", contentType="application/pdf",
            fileSize=len(malformed))

        with self.assertRaises(self.service.DomainError) as rejected:
            self.service.write(self.engine, self.actor(), "document.create", None, fields,
                file_bytes=malformed, file_root=self.files)

        self.assertEqual(rejected.exception.status, 422)
        self.assertEqual(self.files.exists(), False)
        with self.engine.connect() as connection:
            self.assertEqual(connection.exec_driver_sql("SELECT COUNT(*) FROM documents").scalar_one(), 0)

    def test_pdf_upload_accepts_a_valid_cross_reference_stream(self):
        content = valid_xref_stream_pdf()
        fields = self.mutation(16, title="Xref stream record", description="", category="school",
            accessScope="household", originalName="xref-stream.pdf", contentType="application/pdf",
            fileSize=len(content))

        status, document, _ = self.service.write(self.engine, self.actor(), "document.create", None, fields,
            file_bytes=content, file_root=self.files)

        self.assertEqual(status, 201)
        preview = self.service.read_file(self.engine, self.actor("child"), document["id"], self.files,
            preview=True)
        self.assertEqual(preview["content"], content)

    def test_pdf_validation_fails_closed_when_parser_is_missing_or_unusable(self):
        failures = (
            ("missing parser", patch("app.documents.shutil.which", return_value=None)),
            ("timeout", patch("app.documents.run_limited_parser",
                side_effect=subprocess.TimeoutExpired(["pdfinfo"], 12))),
            ("parser error", patch("app.documents.run_limited_parser",
                side_effect=subprocess.CalledProcessError(1, ["pdfinfo"]))),
        )
        for label, mocked in failures:
            with self.subTest(failure=label), mocked:
                with self.assertRaises(self.service.DomainError) as rejected:
                    self.service._validate_pdf(PDF)
                self.assertEqual(rejected.exception.status, 422)
                self.assertEqual(rejected.exception.public_message,
                    "The selected file type does not match its content.")

    def test_pdf_validation_rejects_oversized_parser_output_and_diagnostics(self):
        def oversized(*, stdout, **_kwargs):
            stdout.write(b"x" * 65_537)

        def diagnostic(*, stderr, **_kwargs):
            stderr.write(b"Syntax Warning: damaged cross-reference")

        for label, fake in (("oversized output", oversized), ("parser diagnostic", diagnostic)):
            with self.subTest(failure=label), patch("app.documents.run_limited_parser", side_effect=fake):
                with self.assertRaises(self.service.DomainError) as rejected:
                    self.service._validate_pdf(PDF)
                self.assertEqual(rejected.exception.status, 422)

    def test_upload_replay_is_bound_to_the_uploaded_file_bytes(self):
        fields = self.mutation(10, title="Bound upload", description="", category="other",
            accessScope="household", originalName="bound.png", contentType="image/png", fileSize=len(PNG))
        status, first, _ = self.service.write(self.engine, self.actor(), "document.create", None, fields,
            file_bytes=PNG, file_root=self.files)
        self.assertEqual(status, 201)
        replay = self.service.write(self.engine, self.actor(), "document.create", None, fields,
            file_bytes=PNG, file_root=self.files)
        self.assertEqual(replay[1]["id"], first["id"])
        changed = bytearray(PNG)
        changed[30] ^= 1
        with self.assertRaises(self.service.DomainError) as conflict:
            self.service.write(self.engine, self.actor(), "document.create", None, fields,
                file_bytes=bytes(changed), file_root=self.files)
        self.assertEqual(conflict.exception.status, 409)

    def test_storage_keys_are_unique_across_households_sharing_the_file_root(self):
        document = self.create(11)[1]
        with self.assertRaises(IntegrityError), self.engine.begin() as connection:
            connection.exec_driver_sql("""INSERT INTO documents(id,household_id,title,description,category,access_scope,
                original_name,storage_key,content_type,size_bytes,sha256,created_by)
                SELECT 'foreign-document','other',title,description,category,access_scope,original_name,storage_key,
                    content_type,size_bytes,sha256,'foreign' FROM documents WHERE id=?""", (document["id"],))

    def test_malformed_unhashable_filters_and_metadata_return_validation_errors(self):
        with self.assertRaises(self.service.DomainError) as filter_error:
            self.service.load(self.engine, self.actor(), category=[])
        self.assertEqual(filter_error.exception.status, 422)
        invalid_category = self.mutation(12, title="Bad category", description="", category=[],
            accessScope="household", originalName="bad.png", contentType="image/png", fileSize=len(PNG))
        with self.assertRaises(self.service.DomainError) as category_error:
            self.service.write(self.engine, self.actor(), "document.create", None, invalid_category,
                file_bytes=PNG, file_root=self.files)
        self.assertEqual(category_error.exception.status, 422)
        invalid_target = self.mutation(13, title="Bad link", description="", category="other",
            accessScope="household", originalName="bad-link.png", contentType="image/png", fileSize=len(PNG),
            targetType=[], targetId="event")
        with self.assertRaises(self.service.DomainError) as target_error:
            self.service.write(self.engine, self.actor(), "document.create", None, invalid_target,
                file_bytes=PNG, file_root=self.files)
        self.assertEqual(target_error.exception.status, 422)

    def test_documents_attach_only_to_owned_household_records_and_search_metadata(self):
        attached = self.create(6, target_type="event", target_id="event")[1]
        self.assertEqual(attached["attachments"], [{"type": "event", "targetId": "event", "targetTitle": "School meeting"}])
        targets = self.service.targets(self.engine, self.actor())
        self.assertTrue(any(target["id"] == "event" and target["type"] == "event" for target in targets))
        self.assertTrue(any(target["id"] == "car" and target["type"] == "vehicle" for target in targets))
        found = self.service.load(self.engine, self.actor(), query="school-letter")
        self.assertEqual([doc["id"] for doc in found["documents"]], [attached["id"]])
        with self.assertRaises(self.service.DomainError) as foreign:
            self.service.write(self.engine, self.actor(), "document.create", None,
                self.mutation(7, title="Cross-household", description="", category="other", accessScope="household",
                    originalName="other.png", contentType="image/png", fileSize=len(PNG),
                    targetType="event", targetId="foreign-event"), file_bytes=PNG, file_root=self.files)
        self.assertEqual(foreign.exception.status, 404)

    def test_adult_manage_and_medical_access_are_enforced(self):
        for member in ("child", "display"):
            with self.subTest(member=member), self.assertRaises(self.service.DomainError) as denied:
                self.service.write(self.engine, self.actor(member), "document.create", None,
                    self.mutation(8, title="Not allowed", description="", category="other", accessScope="household",
                        originalName="file.png", contentType="image/png", fileSize=len(PNG)),
                    file_bytes=PNG, file_root=self.files)
            self.assertEqual(denied.exception.status, 403)
        invalid_medical_scope = self.mutation(9, title="Medical", description="Medical note", category="medical",
            accessScope="household", originalName="medical.png", contentType="image/png", fileSize=len(PNG))
        with self.assertRaises(self.service.DomainError):
            self.service.write(self.engine, self.actor(), "document.create", None, invalid_medical_scope,
                file_bytes=PNG, file_root=self.files)


if __name__ == "__main__":
    unittest.main()
