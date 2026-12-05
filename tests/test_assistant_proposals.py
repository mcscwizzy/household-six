"""Assistant proposals can be edited safely before their single confirmation."""
import json
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from app import assistant, calendar_service, database, inventory, meals, property_care
from app.mutations import DomainError, statement


class AssistantProposalEditTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="household-six-proposals-")
        self.path = Path(self.temp.name) / "household.sqlite3"
        database.migrate(self.path)
        self.engine = database.engine(self.path)
        self.owner = {"id": "owner", "household_id": "home", "role": "owner", "timezone": "America/Chicago"}
        self.child = {"id": "child", "household_id": "home", "role": "child", "timezone": "America/Chicago"}
        with self.engine.begin() as connection:
            statement(connection, "INSERT INTO households(id,name) VALUES('home','Home')")
            for user, role in ((self.owner, "owner"), (self.child, "child")):
                statement(connection, """INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                    VALUES(:id,:h,:id,'unused',:id,:role)""", id=user["id"], h=user["household_id"], role=role)
            self.proposal_id = str(uuid.uuid4())
            initial = {"kind": "calendar", "data": {"events": [{
                "title": "School concert", "start": "2035-04-05T18:00", "end": "2035-04-05T19:00",
            }]}, "processingMode": "deterministic"}
            statement(connection, """INSERT INTO assistant_jobs
                (id,household_id,actor_id,kind,state,result,expires_at)
                VALUES(:id,'home','owner','calendar','proposal',:result,datetime('now','+1 day'))""",
                      id=self.proposal_id, result=json.dumps(initial))

    def tearDown(self):
        self.engine.dispose()
        self.temp.cleanup()

    @staticmethod
    def mutation(**fields):
        return {"mutationId": str(uuid.uuid4()), **fields}

    def test_edit_increments_version_and_only_the_edited_version_can_be_applied(self):
        edited_plan = {"kind": "calendar", "data": {"events": [{
            "title": "Updated school concert", "start": "2035-04-06T18:30", "end": "2035-04-06T19:30",
        }]}}

        status, edited, _ = assistant.write(self.engine, self.owner, "six.proposal.update", self.proposal_id,
                                            self.mutation(expectedVersion=1, proposal=edited_plan))

        self.assertEqual((status, edited["state"], edited["version"]), (200, "proposal", 2))
        self.assertEqual(edited["result"]["data"]["events"][0]["title"], "Updated school concert")
        self.assertEqual(calendar_service.load(self.engine, self.owner, "2035-04-05", "2035-04-07")["events"], [])
        with self.assertRaises(DomainError) as stale:
            assistant.write(self.engine, self.owner, "six.decision", self.proposal_id,
                            self.mutation(expectedVersion=1, confirm=True))
        self.assertEqual(stale.exception.status, 409)

        _, saved, _ = assistant.write(self.engine, self.owner, "six.decision", self.proposal_id,
                                      self.mutation(expectedVersion=2, confirm=True))

        events = calendar_service.load(self.engine, self.owner, "2035-04-06", "2035-04-07")["events"]
        self.assertEqual((saved["state"], [event["title"] for event in events]),
                         ("applied", ["Updated school concert"]))

    def test_child_cannot_edit_adult_proposal(self):
        with self.assertRaises(DomainError) as denied:
            assistant.write(self.engine, self.child, "six.proposal.update", self.proposal_id,
                            self.mutation(expectedVersion=1, proposal={"kind": "calendar", "data": {"events": []}}))
        self.assertEqual(denied.exception.status, 403)

    def test_six_enqueue_rejects_untrusted_household_fields_without_creating_a_job(self):
        for field_name in ("householdId", "household_id"):
            with self.subTest(field=field_name):
                data = self.mutation(kind="question", text="How many grocery items?", **{field_name: "foreign-home"})
                with patch.object(assistant, "enabled", return_value=True):
                    with self.assertRaises(DomainError) as rejected:
                        assistant.write(self.engine, self.owner, "six.enqueue", None, data)
                self.assertEqual(rejected.exception.status, 422)
                self.assertEqual(
                    {job["id"] for job in assistant.list_jobs(self.engine, self.owner)["jobs"]},
                    {self.proposal_id},
                )

    def test_invalid_edit_does_not_change_the_pending_version(self):
        invalid = {"kind": "calendar", "data": {"events": [{
            "title": "Bad event", "start": "2035-02-30", "end": "2035-03-01", "allDay": True,
        }]}}
        with self.assertRaises(DomainError):
            assistant.write(self.engine, self.owner, "six.proposal.update", self.proposal_id,
                            self.mutation(expectedVersion=1, proposal=invalid))
        job = assistant.list_jobs(self.engine, self.owner)["jobs"][0]
        self.assertEqual((job["state"], job["version"], job["result"]["data"]["events"][0]["title"]),
                         ("proposal", 1, "School concert"))

    def test_unmeasured_recipe_proposal_can_be_confirmed_and_keeps_blank_amounts(self):
        recipe_id = str(uuid.uuid4())
        result = {"kind": "recipe", "data": {
            "title": "Banana pancakes", "details": "", "servings": 4,
            "instructions": "Combine and cook.",
            "ingredients": [{"name": "Bananas", "quantity": "", "unit": "", "category": ""}],
        }}
        with self.engine.begin() as connection:
            statement(connection, """INSERT INTO assistant_jobs
                (id,household_id,actor_id,kind,state,result,expires_at)
                VALUES(:id,'home','owner','recipe','proposal',:result,datetime('now','+1 day'))""",
                      id=recipe_id, result=json.dumps(result))

        _, saved, _ = assistant.write(self.engine, self.owner, "six.decision", recipe_id,
                                      self.mutation(expectedVersion=1, confirm=True))

        recipes = meals.recipes(self.engine, self.owner)["recipes"]
        self.assertEqual(saved["state"], "applied")
        self.assertEqual(recipes[0]["ingredients"][0]["quantity"], "")

    def test_editing_image_recipe_proposal_preserves_private_image_provenance(self):
        proposal_id = str(uuid.uuid4())
        original = {"kind": "recipe", "data": {
            "title": "Oat bowl", "details": "", "servings": 2, "instructions": "Stir.",
            "ingredients": [{"name": "Oats", "quantity": "1", "unit": "cup", "category": ""}],
        }, "_householdSixImagePresent": True}
        with self.engine.begin() as connection:
            statement(connection, """INSERT INTO assistant_jobs
                (id,household_id,actor_id,kind,state,result,expires_at)
                VALUES(:id,'home','owner','recipe','proposal',:result,datetime('now','+1 day'))""",
                      id=proposal_id, result=json.dumps(original))

        edited = {"kind": "recipe", "data": {**original["data"], "title": "Edited oat bowl"}}
        _, pending, _ = assistant.write(self.engine, self.owner, "six.proposal.update", proposal_id,
                                        self.mutation(expectedVersion=1, proposal=edited))

        self.assertTrue(pending["hasImage"])
        self.assertNotIn("_householdSixImagePresent", json.dumps(pending))
        with self.engine.connect() as connection:
            stored = json.loads(connection.exec_driver_sql(
                "SELECT result FROM assistant_jobs WHERE id=?", (proposal_id,)).scalar_one())
        self.assertTrue(stored["_householdSixImagePresent"])

    def test_recipe_import_parses_labeled_pasted_recipe_card(self):
        source = """Title: Overnight oats
Servings: 2
Ingredients:
- 1 1/2 cups rolled oats
- 1/2 cup milk
- 2 bananas
Instructions:
1. Stir the oats and milk together.
2. Cover overnight, then add the bananas.
"""

        imported = assistant.deterministic_interpret("recipe", source, self.owner)
        data = imported["result"]["data"]

        self.assertEqual(imported["processingMode"], "deterministic")
        self.assertEqual((data["title"], data["servings"]), ("Overnight oats", 2))
        self.assertEqual([(item["quantity"], item["unit"], item["name"]) for item in data["ingredients"]], [
            ("1.5", "cups", "rolled oats"), ("0.5", "cup", "milk"), ("2", "", "bananas"),
        ])
        self.assertEqual(data["instructions"],
                         "Stir the oats and milk together.\nCover overnight, then add the bananas.")
        self.assertEqual(assistant.parse_recipe_import_ingredient("1 ½ cups oats")["quantity"], "1.5")

    def test_recipe_photo_ocr_uses_printed_title_sections_and_card_tags(self):
        source = """FAMILY RECIPE CARD · DINNER · VEGETARIAN
Skillet Chickpeas
Serves 3
Ingredients
• 1 can chickpeas, drained
• 2 tablespoons olive oil
• 1 clove garlic, minced
• 1 cup fresh spinach
• 1/2 teaspoon salt
Instructions
1. Warm the olive oil in a skillet.
2. Add garlic and chickpeas; cook for 5 minutes.
3. Fold in spinach and salt. Cook until wilted,
then serve.
"""

        imported = assistant.deterministic_interpret(
            "recipe", "Extract the recipe from this image.", self.owner,
            image="validated-image", source_text=source)

        self.assertEqual(imported["processingMode"], "deterministic")
        data = imported["result"]["data"]
        self.assertEqual((data["title"], data["servings"], data["tags"]),
                         ("Skillet Chickpeas", 3, ["Dinner", "Vegetarian"]))
        self.assertEqual([item["name"] for item in data["ingredients"]],
                         ["chickpeas, drained", "olive oil", "garlic, minced", "fresh spinach", "salt"])
        self.assertEqual(data["instructions"], "Warm the olive oil in a skillet.\n"
                         "Add garlic and chickpeas; cook for 5 minutes.\n"
                         "Fold in spinach and salt. Cook until wilted,\nthen serve.")
        wrapped_banner = assistant.deterministic_recipe(source.replace(" · VEGETARIAN", "\nVEGETARIAN"))
        self.assertEqual(wrapped_banner["result"]["data"]["title"], "Skillet Chickpeas")

    def test_recipe_card_prep_and_cook_metadata_do_not_replace_unlabeled_title(self):
        source = """FAMILY RECIPE CARD · DINNER
Skillet Chickpeas
Prep Time: 15 minutes
Cook Time: 20 minutes
Serves 3
Ingredients
- 1 can chickpeas
Instructions
- Warm the chickpeas in a skillet.
"""

        imported = assistant.deterministic_recipe(source)

        self.assertEqual(imported["result"]["data"]["title"], "Skillet Chickpeas")

    def test_recipe_card_banner_keeps_hyphens_inside_tag_names(self):
        source = """FAMILY RECIPE CARD · DINNER · LOW-CARB · DAIRY-FREE
Title: Skillet Chickpeas
Serves 3
Ingredients
- 1 can chickpeas
Instructions
- Warm the chickpeas in a skillet.
"""

        imported = assistant.deterministic_recipe(source)

        self.assertEqual(imported["result"]["data"]["tags"], ["Dinner", "Low-Carb", "Dairy-Free"])

    def test_recipe_import_parses_schema_org_jsonld_without_network_access(self):
        source = json.dumps({
            "@context": "https://schema.org", "@type": "Recipe", "name": "Skillet beans",
            "recipeYield": "3 servings", "recipeCategory": ["Dinner"], "keywords": "vegetarian, quick",
            "recipeIngredient": ["1/2 cup black beans", "1 tablespoon olive oil", "1/3 cup stock", "salt to taste"],
            "recipeInstructions": [
                {"@type": "HowToStep", "text": "Warm the oil in a skillet."},
                {"@type": "HowToStep", "text": "Add the beans and heat through."},
            ],
            "image": "https://example.invalid/recipe.jpg",
        })

        imported = assistant.deterministic_interpret("recipe", source, self.owner)
        data = imported["result"]["data"]

        self.assertEqual(imported["processingMode"], "deterministic")
        self.assertEqual((data["title"], data["servings"], data["tags"]),
                         ("Skillet beans", 3, ["Dinner", "vegetarian", "quick"]))
        self.assertEqual(data["ingredients"][:2], [
            {"name": "black beans", "quantity": "0.5", "unit": "cup", "category": ""},
            {"name": "olive oil", "quantity": "1", "unit": "tablespoon", "category": ""},
        ])
        self.assertEqual(data["ingredients"][2]["quantity"], "0.3333")
        self.assertNotIn("image", data)

    def test_recipe_import_refuses_non_recipe_json_and_ambiguous_yields(self):
        self.assertIsNone(assistant.deterministic_recipe(json.dumps({"@type": "Article", "name": "Not a recipe"})))
        self.assertIsNone(assistant.deterministic_recipe("https://example.invalid/recipe"))
        ambiguous = json.dumps({
            "@type": "Recipe", "name": "Bean salad", "recipeYield": "3 to 4 servings",
            "recipeIngredient": ["1 cup beans"], "recipeInstructions": ["Mix."],
        })
        self.assertIsNone(assistant.deterministic_recipe(ambiguous))

    def test_imported_jsonld_recipe_stays_pending_until_edited_version_is_confirmed(self):
        source = json.dumps({"@type": "Recipe", "name": "Bean skillet", "recipeYield": "2",
            "recipeIngredient": ["1 cup beans"], "recipeInstructions": ["Warm the beans."]})
        proposed = assistant.deterministic_interpret("recipe", source, self.owner)["result"]
        proposal_id = str(uuid.uuid4())
        with self.engine.begin() as connection:
            statement(connection, """INSERT INTO assistant_jobs
                (id,household_id,actor_id,kind,state,result,expires_at)
                VALUES(:id,'home','owner','recipe','proposal',:result,datetime('now','+1 day'))""",
                      id=proposal_id, result=json.dumps(proposed))

        self.assertEqual(meals.recipes(self.engine, self.owner)["recipes"], [])
        edited = {"kind": "recipe", "data": {**proposed["data"], "title": "Edited bean skillet", "servings": 4}}
        _, pending, _ = assistant.write(self.engine, self.owner, "six.proposal.update", proposal_id,
                                        self.mutation(expectedVersion=1, proposal=edited))
        self.assertEqual((pending["state"], pending["version"]), ("proposal", 2))
        self.assertEqual(meals.recipes(self.engine, self.owner)["recipes"], [])

        _, applied, _ = assistant.write(self.engine, self.owner, "six.decision", proposal_id,
                                        self.mutation(expectedVersion=2, confirm=True))

        saved = meals.recipes(self.engine, self.owner)["recipes"][0]
        self.assertEqual((applied["state"], saved["title"], saved["servings"]),
                         ("applied", "Edited bean skillet", 4))

    def test_meal_and_inventory_proposals_can_be_edited_before_confirmation(self):
        meal_id, inventory_id = str(uuid.uuid4()), str(uuid.uuid4())
        proposals = {
            meal_id: {"kind": "meal", "data": {"title": "Soup", "date": "2035-04-05", "slot": "dinner",
                                                "recipeId": "", "servings": 2, "details": ""}},
            inventory_id: {"kind": "inventory", "data": {"title": "Rice", "details": "", "location": "pantry",
                                                           "quantity": "2", "unit": "bags", "threshold": "1",
                                                           "expiresOn": "", "barcode": ""}},
        }
        with self.engine.begin() as connection:
            for proposal_id, result in proposals.items():
                statement(connection, """INSERT INTO assistant_jobs
                    (id,household_id,actor_id,kind,state,result,expires_at)
                    VALUES(:id,'home','owner',:kind,'proposal',:result,datetime('now','+1 day'))""",
                          id=proposal_id, kind=result["kind"], result=json.dumps(result))

        updates = {
            meal_id: {"kind": "meal", "data": {**proposals[meal_id]["data"], "title": "Soup night",
                                                  "date": "2035-04-06"}},
            inventory_id: {"kind": "inventory", "data": {**proposals[inventory_id]["data"],
                                                             "title": "Brown rice", "quantity": "3"}},
        }
        for proposal_id, proposal in updates.items():
            _, edited, _ = assistant.write(self.engine, self.owner, "six.proposal.update", proposal_id,
                                           self.mutation(expectedVersion=1, proposal=proposal))
            self.assertEqual((edited["state"], edited["version"]), ("proposal", 2))
            _, saved, _ = assistant.write(self.engine, self.owner, "six.decision", proposal_id,
                                          self.mutation(expectedVersion=2, confirm=True))
            self.assertEqual(saved["state"], "applied")

        self.assertEqual([meal["title"] for meal in meals.plan(self.engine, self.owner, "2035-04-06")["meals"]],
                         ["Soup night"])
        self.assertEqual(inventory.load(self.engine, self.owner, "")["items"][0]["title"], "Brown rice")
        self.assertEqual(inventory.load(self.engine, self.owner, "")["items"][0]["quantity"], "3")

    def test_inventory_proposal_can_be_edited_confirmed_and_replayed_once(self):
        proposed = assistant.deterministic_interpret(
            "inventory", "Add 2 bags of rice to the pantry.", self.owner)["result"]
        proposal_id = str(uuid.uuid4())
        with self.engine.begin() as connection:
            statement(connection, """INSERT INTO assistant_jobs
                (id,household_id,actor_id,kind,state,result,expires_at)
                VALUES(:id,'home','owner','inventory','proposal',:result,datetime('now','+1 day'))""",
                id=proposal_id, result=json.dumps(proposed))

        self.assertEqual(inventory.load(self.engine, self.owner, "")["items"], [])
        edited = {"kind": "inventory", "data": {**proposed["data"], "quantity": "3", "unit": "bags"}}
        _, pending, _ = assistant.write(self.engine, self.owner, "six.proposal.update", proposal_id,
                                        self.mutation(expectedVersion=1, proposal=edited))
        self.assertEqual((pending["state"], pending["version"], pending["result"]["data"]["quantity"]),
                         ("proposal", 2, "3"))

        confirmation = self.mutation(expectedVersion=2, confirm=True)
        _, applied, _ = assistant.write(self.engine, self.owner, "six.decision", proposal_id, confirmation)
        _, replay, _ = assistant.write(self.engine, self.owner, "six.decision", proposal_id, confirmation)

        self.assertEqual((applied["state"], replay["state"]), ("applied", "applied"))
        self.assertEqual([(item["title"], item["quantity"], item["location"]) for item in
                          inventory.load(self.engine, self.owner, "")["items"]], [("rice", "3", "pantry")])

    def test_maintenance_proposal_can_be_edited_confirmed_and_replayed_once(self):
        proposed = assistant.deterministic_interpret(
            "maintenance", "Schedule a maintenance reminder: Replace HVAC filter due 2035-03-10 every 3 months.",
            self.owner)["result"]
        proposal_id = str(uuid.uuid4())
        with self.engine.begin() as connection:
            statement(connection, """INSERT INTO assistant_jobs
                (id,household_id,actor_id,kind,state,result,expires_at)
                VALUES(:id,'home','owner','maintenance','proposal',:result,datetime('now','+1 day'))""",
                id=proposal_id, result=json.dumps(proposed))

        self.assertEqual(property_care.load(self.engine, self.owner)["schedules"], [])
        edited_data = {**proposed["data"], "title": "Change upstairs HVAC filter", "dueOn": "2035-03-11"}
        edited = {"kind": "maintenance", "data": edited_data}
        _, pending, _ = assistant.write(self.engine, self.owner, "six.proposal.update", proposal_id,
                                        self.mutation(expectedVersion=1, proposal=edited))
        self.assertEqual((pending["state"], pending["version"], pending["result"]["data"]["dueOn"]),
                         ("proposal", 2, "2035-03-11"))

        confirmation = self.mutation(expectedVersion=2, confirm=True)
        _, applied, _ = assistant.write(self.engine, self.owner, "six.decision", proposal_id, confirmation)
        _, replay, _ = assistant.write(self.engine, self.owner, "six.decision", proposal_id, confirmation)

        self.assertEqual((applied["state"], replay["state"]), ("applied", "applied"))
        schedules = property_care.load(self.engine, self.owner)["schedules"]
        self.assertEqual([(item["title"], item["dueOn"], item["frequency"], item["intervalCount"])
                          for item in schedules], [("Change upstairs HVAC filter", "2035-03-11", "monthly", 3)])
        with self.engine.connect() as connection:
            reminder = connection.exec_driver_sql("""SELECT title,state FROM scheduled_reminders
                WHERE household_id='home' AND source_key=?""", (f"maintenance:{schedules[0]['id']}",)).mappings().one()
        self.assertEqual((reminder["title"], reminder["state"]),
                         ("Home maintenance due: Change upstairs HVAC filter", "active"))


if __name__ == "__main__":
    unittest.main()
