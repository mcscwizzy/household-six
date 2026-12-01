"""Adult-only emergency contacts and household response records."""
import importlib
import tempfile
import unittest
from pathlib import Path

from app import database


class EmergencyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.service = importlib.import_module("app.emergency")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="household-six-emergency-")
        self.path = Path(self.temp.name) / "household.sqlite3"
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

    def test_only_adults_can_read_or_change_emergency_information(self):
        for member in ("child", "display"):
            with self.subTest(member=member), self.assertRaises(self.service.DomainError) as denied:
                self.service.load(self.engine, self.actor(member))
            self.assertEqual(denied.exception.status, 403)
            with self.assertRaises(self.service.DomainError) as denied:
                self.service.write(self.engine, self.actor(member), "emergency.create", None,
                    self.mutation(1, category="medical", title="Allergy", details="Member-provided details."))
            self.assertEqual(denied.exception.status, 403)

    def test_household_emergency_records_are_validated_versioned_and_scoped(self):
        contact = self.service.write(self.engine, self.actor(), "emergency.create", None,
            self.mutation(2, category="trusted_contact", title="Neighbor", contactName="Sam Neighbor",
                          phone="555-0100", relationship="Trusted neighbor", details="Call if parents are away."))[1]
        medical = self.service.write(self.engine, self.actor("adult"), "emergency.create", None,
            self.mutation(3, category="medical", title="Allergy information", details="Parent-provided allergy notes."))[1]
        self.assertEqual({record["id"] for record in self.service.load(self.engine, self.actor())["records"]},
                         {contact["id"], medical["id"]})
        self.assertEqual({record["id"] for record in self.service.load(self.engine, self.actor("adult"))["records"]},
                         {contact["id"], medical["id"]})
        with self.assertRaises(self.service.DomainError) as foreign:
            self.service.write(self.engine, self.actor("foreign"), "emergency.update", contact["id"],
                self.mutation(4, expectedVersion=1, category="trusted_contact", title="Changed",
                              contactName="Sam", phone="555-0100"))
        self.assertEqual(foreign.exception.status, 404)

        changed = self.service.write(self.engine, self.actor(), "emergency.update", contact["id"],
            self.mutation(5, expectedVersion=1, category="trusted_contact", title="Neighbor",
                          contactName="Sam Neighbor", phone="555-0101", relationship="Next door",
                          details="Updated contact."))[1]
        self.assertEqual((changed["phone"], changed["version"]), ("555-0101", 2))
        with self.assertRaises(self.service.DomainError) as stale:
            self.service.write(self.engine, self.actor(), "emergency.update", contact["id"],
                self.mutation(6, expectedVersion=1, category="trusted_contact", title="Neighbor",
                              contactName="Sam Neighbor", phone="555-0102"))
        self.assertEqual(stale.exception.status, 409)
        replay = self.service.write(self.engine, self.actor(), "emergency.update", contact["id"],
            self.mutation(5, expectedVersion=1, category="trusted_contact", title="Neighbor",
                          contactName="Sam Neighbor", phone="555-0101", relationship="Next door",
                          details="Updated contact."))[1]
        self.assertEqual(replay, changed)
        status = self.service.write(self.engine, self.actor(), "emergency.archive", contact["id"],
            self.mutation(7, expectedVersion=2))[0]
        self.assertEqual(status, 204)
        self.assertEqual([record["id"] for record in self.service.load(self.engine, self.actor())["records"]], [medical["id"]])

    def test_required_contact_details_and_record_text_are_checked(self):
        invalid = [
            {"category": "trusted_contact", "title": "No phone", "contactName": "Sam"},
            {"category": "procedure", "title": "Blank procedure", "details": "   "},
            {"category": "unknown", "title": "Bad category", "details": "Text"},
        ]
        for offset, fields in enumerate(invalid, 8):
            with self.subTest(fields=fields), self.assertRaises(self.service.DomainError):
                self.service.write(self.engine, self.actor(), "emergency.create", None, self.mutation(offset, **fields))


if __name__ == "__main__":
    unittest.main()
