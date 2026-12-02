"""Assistant proposals can be edited safely before their single confirmation."""
import json
import tempfile
import unittest
import uuid
from pathlib import Path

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
