"""Recipe tags, search, and member-specific favorites."""
import tempfile
import unittest
from pathlib import Path

from app import database, meals


class RecipeLibraryTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="household-six-recipes-")
        self.path = Path(self.temp.name) / "household.sqlite3"
        database.migrate(self.path)
        self.engine = database.engine(self.path)
        with self.engine.begin() as con:
            con.exec_driver_sql("INSERT INTO households(id,name) VALUES('home','Home'),('other','Other')")
            con.exec_driver_sql("""INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                VALUES('owner','home','owner','unused','Owner','owner'),
                      ('child','home','child','unused','Child','child'),
                      ('sibling','home','sibling','unused','Sibling','child'),
                      ('display','home','display','unused','Display','display'),
                      ('foreign','other','foreign','unused','Foreign','owner')""")

    def tearDown(self):
        database.engine.cache_clear()
        self.temp.cleanup()

    def actor(self, member="owner"):
        with self.engine.connect() as con:
            return dict(con.exec_driver_sql(
                "SELECT id,household_id,role FROM users WHERE id=?", (member,),
            ).mappings().one())

    @staticmethod
    def mutation(suffix, **fields):
        return {"mutationId": f"123e4567-e89b-42d3-a456-{suffix:012d}", **fields}

    def create_recipe(self, suffix=1, **fields):
        return meals.write(self.engine, self.actor(), "recipe.create", None, self.mutation(
            suffix, title="Lemon lentil soup", details="Weeknight family favorite.", servings=4,
            instructions="Simmer lentils with lemon.",
            ingredients=[{"name": "Red lentils", "quantity": "2", "unit": "cups", "category": "Pantry"}],
            **fields))[1]

    def test_tags_are_normalized_searchable_and_scoped_to_the_household(self):
        recipe = self.create_recipe(1, tags=["Weeknight", "quick", "WEEKnight"])

        self.assertEqual(recipe["tags"], ["quick", "weeknight"])
        self.assertEqual(meals.recipes(self.engine, self.actor(), q="lentil")["recipes"][0]["id"], recipe["id"])
        self.assertEqual(meals.recipes(self.engine, self.actor("child"), tag="quick")["recipes"][0]["id"],
                         recipe["id"])
        self.assertEqual(meals.recipes(self.engine, self.actor("foreign"))["recipes"], [])
        self.assertEqual(meals.recipes(self.engine, self.actor(), q="chocolate")["recipes"], [])

    def test_favorites_are_per_member_versioned_idempotent_and_household_scoped(self):
        recipe = self.create_recipe(2, tags=["soup"])
        child = self.actor("child")
        favorite = self.mutation(3, favorite=True, expectedVersion=1)

        status, saved, entity = meals.write(self.engine, child, "recipe.favorite", recipe["id"], favorite)
        replay = meals.write(self.engine, child, "recipe.favorite", recipe["id"], favorite)

        self.assertEqual((status, saved["favorite"], saved["favoriteVersion"], entity),
                         (200, True, 2, recipe["id"]))
        self.assertEqual(replay[1], saved)
        self.assertTrue(meals.recipes(self.engine, child)["recipes"][0]["favorite"])
        self.assertFalse(meals.recipes(self.engine, self.actor("sibling"))["recipes"][0]["favorite"])
        self.assertFalse(meals.recipes(self.engine, self.actor())["recipes"][0]["favorite"])

        with self.assertRaises(meals.DomainError) as stale:
            meals.write(self.engine, child, "recipe.favorite", recipe["id"],
                        self.mutation(4, favorite=False, expectedVersion=1))
        self.assertEqual(stale.exception.status, 409)

        _, removed, _ = meals.write(self.engine, child, "recipe.favorite", recipe["id"],
                                    self.mutation(5, favorite=False, expectedVersion=2))
        self.assertEqual((removed["favorite"], removed["favoriteVersion"]), (False, 3))
        with self.assertRaises(meals.DomainError) as foreign:
            meals.write(self.engine, self.actor("foreign"), "recipe.favorite", recipe["id"],
                        self.mutation(6, favorite=True, expectedVersion=1))
        self.assertEqual(foreign.exception.status, 404)

    def test_tags_are_validated_and_replaced_when_the_recipe_is_edited(self):
        recipe = self.create_recipe(7, tags=["quick", "soup"])
        updated = meals.write(self.engine, self.actor(), "recipe.update", recipe["id"], self.mutation(
            8, expectedVersion=1, title=recipe["title"], details=recipe["details"], servings=4,
            instructions=recipe["instructions"], ingredients=recipe["ingredients"], tags=["freezer"]))[1]
        self.assertEqual(updated["tags"], ["freezer"])

        for suffix, tags in ((9, "quick"), (10, [" "]), (11, ["x" * 33]),
                             (12, [f"tag-{index}" for index in range(21)])):
            with self.subTest(tags=tags), self.assertRaises(meals.DomainError) as invalid:
                self.create_recipe(suffix, tags=tags)
            self.assertEqual(invalid.exception.status, 422)

    def test_children_can_only_favorite_and_display_cannot_change_a_favorite(self):
        recipe = self.create_recipe(13)
        with self.assertRaises(meals.DomainError) as edit_denied:
            meals.write(self.engine, self.actor("child"), "recipe.update", recipe["id"], self.mutation(
                14, expectedVersion=1, title="Changed", servings=4, instructions="", ingredients=[
                    {"name": "Rice", "quantity": "1"}], tags=[]))
        self.assertEqual(edit_denied.exception.status, 403)
        with self.assertRaises(meals.DomainError) as display_denied:
            meals.write(self.engine, self.actor("display"), "recipe.favorite", recipe["id"],
                        self.mutation(15, favorite=True, expectedVersion=1))
        self.assertEqual(display_denied.exception.status, 403)


if __name__ == "__main__":
    unittest.main()
