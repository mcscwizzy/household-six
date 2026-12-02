"""Pantry-aware recipe grocery generation tests."""
from datetime import date
import tempfile
import unittest
import uuid
from pathlib import Path

from app import database, inventory, meals


class GroceryGenerationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="household-six-groceries-")
        self.path = Path(self.temp.name) / "household.sqlite3"
        database.migrate(self.path)
        self.engine = database.engine(self.path)
        with self.engine.begin() as con:
            con.exec_driver_sql("INSERT INTO households(id,name) VALUES('home','Home')")
            con.exec_driver_sql("""INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                VALUES('owner','home','owner','unused','Owner','owner')""")
        self.owner = {"id": "owner", "household_id": "home", "role": "owner", "timezone": "America/Chicago"}
        self.day = date.today().isoformat()

    def tearDown(self):
        database.engine.cache_clear()
        self.temp.cleanup()

    def create_recipe(self, name="Rolled oats", quantity="2", unit="cup", servings=2):
        _, recipe, _ = meals.write(self.engine, self.owner, "recipe.create", None, {
            "mutationId": str(uuid.uuid4()), "title": "Oatmeal", "details": "", "servings": servings,
            "instructions": "Cook.",
            "ingredients": [{"name": name, "quantity": quantity, "unit": unit, "category": "Pantry"}],
        })
        return recipe

    def plan_meal(self, recipe, servings=4):
        return meals.write(self.engine, self.owner, "meal.create", None, {
            "mutationId": str(uuid.uuid4()), "date": self.day, "slot": "breakfast",
            "recipeId": recipe["id"], "servings": servings,
        })[1]

    def add_stock(self, name, quantity, unit, *, location="pantry", expires_on=""):
        return inventory.write(self.engine, self.owner, "inventory.create", None, {
            "mutationId": str(uuid.uuid4()), "title": name, "location": location,
            "quantity": quantity, "unit": unit, "threshold": "0", "expiresOn": expires_on,
        })[1]

    def sync(self):
        return meals.write(self.engine, self.owner, "meal.groceries", None, {
            "mutationId": str(uuid.uuid4()), "date": self.day, "listId": "default",
        })[1]

    def generated_groceries(self):
        with self.engine.connect() as con:
            return [dict(item) for item in con.exec_driver_sql(
                "SELECT id,title,quantity,deleted_at FROM items WHERE household_id='home' AND kind='shopping'"
            ).mappings()]

    def test_sync_subtracts_unexpired_stock_across_food_locations(self):
        recipe = self.create_recipe()
        self.plan_meal(recipe, servings=4)
        self.add_stock("rolled OATS", "1.25", "CUP", location="pantry")
        self.add_stock("Rolled oats", "0.25", "cup", location="freezer")

        self.assertEqual(self.sync(), {"created": 1, "updated": 0, "removed": 0})
        self.assertEqual(self.generated_groceries()[0]["quantity"], "2.5 cup")

    def test_sync_ignores_expired_stock_and_stock_with_a_different_unit(self):
        recipe = self.create_recipe()
        self.plan_meal(recipe, servings=2)
        self.add_stock("Rolled oats", "1", "cup", expires_on="2000-01-01")
        self.add_stock("Rolled oats", "100", "g")

        self.assertEqual(self.sync(), {"created": 1, "updated": 0, "removed": 0})
        self.assertEqual(self.generated_groceries()[0]["quantity"], "2 cup")

    def test_more_stock_removes_an_uncompleted_generated_grocery_item(self):
        recipe = self.create_recipe()
        self.plan_meal(recipe, servings=2)
        self.sync()
        self.add_stock("Rolled oats", "3", "cup")

        self.assertEqual(self.sync(), {"created": 0, "updated": 0, "removed": 1})
        self.assertTrue(self.generated_groceries()[0]["deleted_at"])

    def test_unmeasured_recipe_ingredients_generate_groceries_without_inventing_amounts(self):
        recipe = self.create_recipe(name="Fresh basil", quantity="", unit="")
        self.plan_meal(recipe)

        self.assertEqual(self.sync(), {"created": 1, "updated": 0, "removed": 0})
        self.assertEqual(self.generated_groceries()[0]["quantity"], "")


if __name__ == "__main__":
    unittest.main()
