"""Six answers household questions with scoped domain data, not model-written facts."""
import json
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from app import assistant, calendar_service, chores, database, inventory, meals, property_care


class AssistantQuestionTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="household-six-question-")
        self.path = Path(self.temp.name) / "household.sqlite3"
        database.migrate(self.path)
        self.engine = database.engine(self.path)
        with self.engine.begin() as con:
            con.exec_driver_sql("INSERT INTO households(id,name,timezone) VALUES('home','Home','America/Chicago'),('other','Other','America/Chicago')")
            con.exec_driver_sql("""INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                VALUES('owner','home','owner','unused','Owner','owner'),
                      ('foreign','other','foreign','unused','Foreign','owner')""")
        self.owner = self.actor("owner")
        self.foreign = self.actor("foreign")
        self._seed_inventory()
        self._seed_maintenance()
        self._seed_vehicles()
        self._seed_schedule()

    def tearDown(self):
        database.engine.cache_clear()
        self.temp.cleanup()

    def actor(self, member):
        with self.engine.connect() as con:
            return dict(con.exec_driver_sql("""SELECT u.id,u.household_id,u.role,h.timezone
                FROM users u JOIN households h ON h.id=u.household_id WHERE u.id=?""", (member,)).mappings().one())

    @staticmethod
    def mutation():
        return {"mutationId": str(uuid.uuid4())}

    def _seed_inventory(self):
        inventory.write(self.engine, self.owner, "inventory.create", None, {
            **self.mutation(), "title": "Chicken breast", "location": "freezer", "quantity": "3",
            "unit": "lb", "threshold": "1", "expiresOn": "2035-03-12",
        })
        inventory.write(self.engine, self.owner, "inventory.create", None, {
            **self.mutation(), "title": "Rice", "location": "pantry", "quantity": "2",
            "unit": "bags", "threshold": "0",
        })
        inventory.write(self.engine, self.foreign, "inventory.create", None, {
            **self.mutation(), "title": "Chicken breast", "location": "freezer", "quantity": "99",
            "unit": "lb", "threshold": "0",
        })

    def _seed_maintenance(self):
        for user, title, due in ((self.owner, "Water filter", "2035-03-10"),
                                 (self.owner, "HVAC filter", "2035-03-20"),
                                 (self.foreign, "Water filter", "2035-03-01")):
            property_care.write(self.engine, user, "maintenance.create", None, {
                **self.mutation(), "title": title, "assetTitle": title, "category": "water" if "Water" in title else "hvac",
                "dueOn": due, "frequency": "quarterly", "intervalCount": 1,
            })

    def _seed_vehicles(self):
        for user, make, model, nickname, service, performed in (
            (self.owner, "Ford", "Transit", "Family Van", "Oil change", "2035-02-28"),
            (self.owner, "Toyota", "Prius", "Blue Prius", "Tire rotation", "2035-02-25"),
            (self.foreign, "Ford", "Transit", "Family Van", "Oil change", "2035-02-01"),
        ):
            vehicle = property_care.write(self.engine, user, "vehicle.create", None, {
                **self.mutation(), "make": make, "model": model, "year": 2022,
                "fuel": "gasoline", "nickname": nickname, "odometer": 25000,
            })[1]
            property_care.write(self.engine, user, "vehicle.service.create", None, {
                **self.mutation(), "vehicleId": vehicle["id"], "serviceType": service,
                "performedOn": performed, "odometer": 25000, "costCents": 0,
            })

    def _seed_schedule(self):
        day = "2035-03-08"
        calendar_service.write(self.engine, self.owner, "calendar.create", None, {
            **self.mutation(), "title": "Science fair", "start": f"{day}T18:00", "end": f"{day}T19:00",
            "timezone": "America/Chicago",
        })
        chores.write(self.engine, self.owner, "chore.create", None, {
            **self.mutation(), "title": "Pack project bag", "start": day, "repeat": "once", "routine": "anytime",
        })
        meals.write(self.engine, self.owner, "meal.create", None, {
            **self.mutation(), "title": "Taco night", "date": day, "slot": "dinner", "servings": 4,
        })

    def test_clear_inventory_maintenance_vehicle_and_schedule_questions_route_without_model(self):
        questions = (
            ("How much chicken is in the freezer?", "inventory"),
            ("When is the water filter maintenance due?", "maintenance"),
            ("When was the Family Van's last oil change?", "vehicles"),
            ("Give me a schedule summary this week.", "schedule"),
        )
        for text, expected in questions:
            with self.subTest(text=text):
                self.assertEqual(assistant.deterministic_question(text, self.owner)["topic"], expected)

    def test_inventory_question_filters_item_and_freezer_before_limit_and_never_leaks_other_household(self):
        answer = assistant.question_answer(
            self.engine, self.owner, "inventory", "How much chicken is in the freezer?")

        self.assertEqual(answer["topic"], "inventory")
        self.assertEqual(answer["lines"], ["Chicken breast · 3 lb · freezer · expires 2035-03-12"])

    def test_inventory_question_with_no_matching_item_returns_no_entries(self):
        answer = assistant.question_answer(
            self.engine, self.owner, "inventory", "How much salmon is in the freezer?")

        self.assertEqual(answer["lines"], [])

    def test_maintenance_question_filters_requested_schedule_and_household(self):
        answer = assistant.question_answer(
            self.engine, self.owner, "maintenance", "When is the water filter due?")

        self.assertEqual(answer["lines"], ["2035-03-10 · Water filter · every 3 months"])

    def test_vehicle_question_filters_vehicle_and_service_before_limit(self):
        answer = assistant.question_answer(
            self.engine, self.owner, "vehicles", "When was the Family Van's last oil change?")

        self.assertEqual(answer["lines"], ["Family Van · Oil change · performed 2035-02-28"])

    def test_schedule_question_for_explicit_date_includes_events_chores_and_meals(self):
        answer = assistant.question_answer(
            self.engine, self.owner, "schedule", "What is our schedule on 2035-03-08?")

        self.assertEqual(answer["date"], "2035-03-08")
        self.assertEqual(answer["lines"], [
            "2035-03-08 · Pack project bag", "2035-03-08 18:00 · Science fair", "2035-03-08 dinner · Taco night",
        ])

    def test_tomorrow_query_uses_household_local_date_for_events_chores_and_meals(self):
        today = datetime.now(ZoneInfo(self.owner["timezone"])).date()
        tomorrow = (today + timedelta(days=1)).isoformat()
        # The date in the query and all domain records are interpreted in the home's timezone.
        calendar_service.write(self.engine, self.owner, "calendar.create", None, {
            **self.mutation(), "title": "Tomorrow appointment", "start": f"{tomorrow}T09:00",
            "end": f"{tomorrow}T09:30", "timezone": self.owner["timezone"],
        })
        chores.write(self.engine, self.owner, "chore.create", None, {
            **self.mutation(), "title": "Tomorrow chore", "start": tomorrow, "repeat": "once", "routine": "anytime",
        })
        meals.write(self.engine, self.owner, "meal.create", None, {
            **self.mutation(), "title": "Tomorrow meal", "date": tomorrow, "slot": "dinner", "servings": 4,
        })

        answer = assistant.question_answer(self.engine, self.owner, "schedule", "What is our schedule tomorrow?")

        self.assertEqual(answer["date"], tomorrow)
        self.assertEqual(len(answer["lines"]), 3)
        self.assertTrue(any("Tomorrow appointment" in line for line in answer["lines"]))
        self.assertTrue(any("Tomorrow chore" in line for line in answer["lines"]))
        self.assertTrue(any("Tomorrow meal" in line for line in answer["lines"]))

    def test_this_week_schedule_summary_uses_household_monday_through_sunday(self):
        today = datetime.now(ZoneInfo(self.owner["timezone"])).date()
        monday = today - timedelta(days=today.weekday())

        answer = assistant.question_answer(self.engine, self.owner, "schedule", "Give me a schedule summary this week.")

        self.assertEqual(answer["date"], monday.isoformat())
        self.assertEqual(answer["endDate"], (monday + timedelta(days=6)).isoformat())

    def test_run_once_answers_clear_household_questions_without_calling_local_model(self):
        class ForbiddenModel:
            def generate(self, *_args, **_kwargs):
                raise AssertionError("clear household questions use domain queries without inference")

        with self.engine.begin() as con:
            con.exec_driver_sql("""INSERT INTO assistant_jobs
                (id,household_id,actor_id,kind,state,payload,expires_at)
                VALUES('question-job','home','owner','question','queued',?,datetime('now','+1 day'))""",
                (json.dumps({"text": "How much chicken is in the freezer?", "source_text": "", "image": None}),))

        self.assertTrue(assistant.run_once(self.engine, ForbiddenModel()))
        job = assistant.list_jobs(self.engine, self.owner)["jobs"][0]
        self.assertEqual(job["state"], "result")
        self.assertEqual(job["result"]["processingMode"], "deterministic")
        self.assertEqual(job["result"]["lines"], ["Chicken breast · 3 lb · freezer · expires 2035-03-12"])

    def test_global_worker_rejects_mismatched_job_scope_and_keeps_valid_household_context(self):
        class ForbiddenModel:
            def generate(self, *_args, **_kwargs):
                raise AssertionError("clear household questions use domain queries without inference")

        payload = json.dumps({"text": "How much chicken is in the freezer?", "source_text": "", "image": None})
        with self.engine.begin() as con:
            con.exec_driver_sql("""INSERT INTO assistant_jobs
                (id,household_id,actor_id,kind,state,payload,expires_at)
                VALUES('00-mismatched','home','foreign','question','queued',?,datetime('now','+1 day'))""", (payload,))
            con.exec_driver_sql("""INSERT INTO assistant_jobs
                (id,household_id,actor_id,kind,state,payload,expires_at)
                VALUES('home-question','home','owner','question','queued',?,datetime('now','+1 day'))""", (payload,))
            con.exec_driver_sql("""INSERT INTO assistant_jobs
                (id,household_id,actor_id,kind,state,payload,expires_at)
                VALUES('other-question','other','foreign','question','queued',?,datetime('now','+1 day'))""", (payload,))

        expected = {
            self.owner["household_id"]: assistant.question_answer(
                self.engine, self.owner, "inventory", "How much chicken is in the freezer?")["lines"],
            self.foreign["household_id"]: assistant.question_answer(
                self.engine, self.foreign, "inventory", "How much chicken is in the freezer?")["lines"],
        }
        self.assertNotEqual(expected["home"], expected["other"])

        self.assertTrue(assistant.run_once(self.engine, ForbiddenModel()))
        self.assertTrue(assistant.run_once(self.engine, ForbiddenModel()))
        self.assertFalse(assistant.run_once(self.engine, ForbiddenModel()))

        home_jobs = assistant.list_jobs(self.engine, self.owner)["jobs"]
        foreign_jobs = assistant.list_jobs(self.engine, self.foreign)["jobs"]
        self.assertEqual([job["id"] for job in home_jobs], ["home-question"])
        self.assertEqual([job["id"] for job in foreign_jobs], ["other-question"])
        self.assertEqual(home_jobs[0]["result"]["lines"], expected["home"])
        self.assertEqual(foreign_jobs[0]["result"]["lines"], expected["other"])
        with self.engine.connect() as con:
            mismatched = con.exec_driver_sql("""SELECT state,result FROM assistant_jobs
                WHERE id='00-mismatched' AND household_id='home' AND actor_id='foreign'""").one()
        self.assertEqual(tuple(mismatched), ("queued", None))
        self.assertNotIn("99 lb", json.dumps(home_jobs))

    def test_global_queue_limit_counts_household_jobs_without_returning_them(self):
        with self.engine.begin() as con:
            for index in range(8):
                household, actor = ("home", "owner") if index % 2 == 0 else ("other", "foreign")
                con.exec_driver_sql("""INSERT INTO assistant_jobs
                    (id,household_id,actor_id,kind,state,payload,expires_at)
                    VALUES(?,?,?,'question','queued','{}',datetime('now','+1 day'))""",
                    (f"queued-{index}", household, actor))

            with self.assertRaises(assistant.DomainError) as rejected:
                assistant.admit(con, "home", active=True)

        self.assertEqual(rejected.exception.status, 429)
        self.assertEqual(str(rejected.exception), "The local assistant queue is full. Try again later.")
        self.assertEqual({job["id"] for job in assistant.list_jobs(self.engine, self.owner)["jobs"]},
                         {"queued-0", "queued-2", "queued-4", "queued-6"})

    def test_global_expiration_and_recovery_keep_household_jobs_independent(self):
        with self.engine.begin() as con:
            con.exec_driver_sql("""INSERT INTO assistant_jobs
                (id,household_id,actor_id,kind,state,payload,expires_at)
                VALUES('home-expired','home','owner','question','result','home-expired',datetime('now','-1 day'))""")
            con.exec_driver_sql("""INSERT INTO assistant_jobs
                (id,household_id,actor_id,kind,state,payload,expires_at)
                VALUES('other-expired','other','foreign','question','result','other-expired',datetime('now','-1 day'))""")
            con.exec_driver_sql("""INSERT INTO assistant_jobs
                (id,household_id,actor_id,kind,state,payload,attempts,expires_at)
                VALUES('home-running','home','owner','question','running','home-payload',0,datetime('now','+1 day'))""")
            con.exec_driver_sql("""INSERT INTO assistant_jobs
                (id,household_id,actor_id,kind,state,payload,attempts,expires_at)
                VALUES('other-running','other','foreign','question','running','other-payload',2,datetime('now','+1 day'))""")
            con.exec_driver_sql("""INSERT INTO assistant_jobs
                (id,household_id,actor_id,kind,state,payload,expires_at)
                VALUES('other-result','other','foreign','question','result','kept',datetime('now','+1 day'))""")

        assistant.recover(self.engine)

        with self.engine.connect() as con:
            rows = con.exec_driver_sql("""SELECT id,household_id,state,version,payload FROM assistant_jobs
                ORDER BY id""").mappings().all()
        self.assertEqual([dict(row) for row in rows], [
            {"id": "home-running", "household_id": "home", "state": "queued", "version": 2,
             "payload": "home-payload"},
            {"id": "other-result", "household_id": "other", "state": "result", "version": 1,
             "payload": "kept"},
            {"id": "other-running", "household_id": "other", "state": "failed", "version": 2,
             "payload": None},
        ])

    def test_listed_image_job_exposes_only_image_presence_not_attachment_payload(self):
        image_payload = {"text": "Create events from this schedule.", "source_text": "March 9, 2027 | Science Fair",
                         "image": "private-attachment-data"}
        text_payload = {"text": "Create an event on 2027-03-09.", "source_text": "", "image": None}
        with self.engine.begin() as con:
            con.exec_driver_sql("""INSERT INTO assistant_jobs
                (id,household_id,actor_id,kind,state,payload,expires_at)
                VALUES('image-job','home','owner','calendar','proposal',?,datetime('now','+1 day'))""",
                (json.dumps(image_payload),))
            con.exec_driver_sql("""INSERT INTO assistant_jobs
                (id,household_id,actor_id,kind,state,payload,expires_at)
                VALUES('text-job','home','owner','calendar','proposal',?,datetime('now','+1 day'))""",
                (json.dumps(text_payload),))

        jobs = assistant.list_jobs(self.engine, self.owner)["jobs"]
        by_id = {job["id"]: job for job in jobs}
        self.assertIs(by_id["image-job"]["hasImage"], True)
        self.assertIs(by_id["text-job"]["hasImage"], False)
        self.assertNotIn("payload", by_id["image-job"])
        self.assertNotIn("private-attachment-data", json.dumps(jobs))
        self.assertNotIn("Science Fair", json.dumps(jobs))


if __name__ == "__main__":
    unittest.main()
