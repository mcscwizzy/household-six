"""Filtered, bounded stock movement history."""
import importlib
import tempfile
import unittest
from pathlib import Path

from app import database


class InventoryHistoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inventory = importlib.import_module("app.inventory")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="household-six-inventory-history-")
        self.path = Path(self.temp.name) / "household.sqlite3"
        database.migrate(self.path)
        self.engine = database.engine(self.path)
        with self.engine.begin() as connection:
            connection.exec_driver_sql("INSERT INTO households(id,name) VALUES('home','Home'),('other','Other')")
            connection.exec_driver_sql("""INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                VALUES('owner','home','owner','unused','Owner','owner'),
                      ('child','home','child','unused','Child','child'),
                      ('foreign','other','foreign','unused','Foreign','owner')""")

    def tearDown(self):
        database.engine.cache_clear()
        self.temp.cleanup()

    def actor(self, member="owner"):
        with self.engine.connect() as connection:
            return dict(connection.exec_driver_sql("""SELECT u.id,u.household_id,u.role,h.timezone
                FROM users u JOIN households h ON h.id=u.household_id WHERE u.id=?""", (member,)).mappings().one())

    @staticmethod
    def mutation(suffix, **fields):
        return {"mutationId": f"123e4567-e89b-42d3-a456-{suffix:012d}", **fields}

    def create_item(self, suffix, title, location):
        return self.inventory.write(self.engine, self.actor(), "inventory.create", None, self.mutation(
            suffix, title=title, location=location, quantity="5", unit="bags", threshold="1",
            expiresOn="", details="", barcode=""))[1]

    def move(self, suffix, item, direction, amount, expected_version):
        self.inventory.write(self.engine, self.actor(), "inventory.stock", item["id"], self.mutation(
            suffix, direction=direction, amount=amount, expectedVersion=expected_version))
        with self.engine.begin() as connection:
            connection.exec_driver_sql("""UPDATE stock_movements SET created_at=?
                WHERE item_id=? AND id=(SELECT id FROM stock_movements WHERE item_id=? ORDER BY created_at DESC,id DESC LIMIT 1)""",
                ("2026-12-02 09:00:00" if suffix == 2 else "2026-12-01 12:00:00", item["id"], item["id"]))

    def test_history_search_filters_and_uses_stable_bounded_pages(self):
        rice = self.create_item(1, "Brown rice", "pantry")
        self.move(2, rice, "use", "1", 1)
        self.move(3, rice, "use", "0.5", 2)
        oats = self.create_item(4, "Rolled oats", "freezer")
        self.move(5, oats, "restock", "2", 1)

        filters = {"date_from": "2026-12-01", "date_to": "2026-12-02", "item": "rice",
                   "location": "pantry", "direction": "use", "limit": 1}
        first = self.inventory.search_history(self.engine, self.actor(), **filters)
        second = self.inventory.search_history(self.engine, self.actor(), **filters, cursor=first["nextCursor"])

        self.assertEqual([(entry["title"], entry["amount"], entry["location"], entry["created_at"][:10])
                          for entry in first["entries"]], [("Brown rice", "1", "pantry", "2026-12-02")])
        self.assertTrue(first["hasMore"])
        self.assertEqual([(entry["title"], entry["amount"], entry["created_at"][:10])
                          for entry in second["entries"]], [("Brown rice", "0.5", "2026-12-01")])
        self.assertFalse(second["hasMore"])
        self.assertIsNone(second["nextCursor"])

    def test_history_search_is_adult_only_and_household_scoped(self):
        rice = self.create_item(10, "Brown rice", "pantry")
        self.move(11, rice, "use", "1", 1)

        self.assertEqual(self.inventory.search_history(self.engine, self.actor("foreign"))["entries"], [])
        with self.assertRaises(self.inventory.DomainError) as denied:
            self.inventory.search_history(self.engine, self.actor("child"))
        self.assertEqual(denied.exception.status, 403)

    def test_history_search_rejects_invalid_filters_and_cursors(self):
        for filters in (
            {"date_from": "2026-02-30"}, {"date_from": "2026-12-03", "date_to": "2026-12-01"},
            {"location": "garage"}, {"direction": "consume"}, {"limit": 101},
            {"cursor": "not-a-date:not-an-id"},
        ):
            with self.subTest(filters=filters), self.assertRaises(self.inventory.DomainError) as error:
                self.inventory.search_history(self.engine, self.actor(), **filters)
            self.assertEqual(error.exception.status, 422)


if __name__ == "__main__":
    unittest.main()
