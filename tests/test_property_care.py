"""Scoped maintenance and vehicle service records."""
import importlib
import tempfile
import unittest
from pathlib import Path

from app import database


class PropertyCareTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.care = importlib.import_module("app.property_care")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="household-six-property-care-")
        self.path = Path(self.temp.name) / "household.sqlite3"
        database.migrate(self.path)
        self.engine = database.engine(self.path)
        with self.engine.begin() as con:
            con.exec_driver_sql("INSERT INTO households(id,name) VALUES('home','Home'),('other','Other')")
            con.exec_driver_sql("""INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                VALUES('owner','home','owner','unused','Owner','owner'),
                      ('child','home','child','unused','Child','child'),
                      ('foreign','other','foreign','unused','Foreign','owner')""")

    def tearDown(self):
        database.engine.cache_clear()
        self.temp.cleanup()

    def actor(self, member="owner"):
        with self.engine.connect() as con:
            return dict(con.exec_driver_sql("""SELECT u.id,u.household_id,u.role,h.timezone
                FROM users u JOIN households h ON h.id=u.household_id WHERE u.id=?""", (member,)).mappings().one())

    def mutation(self, suffix, **fields):
        return {"mutationId": f"123e4567-e89b-42d3-a456-{suffix:012d}", **fields}

    def test_templates_are_inert_until_adult_creates_a_schedule(self):
        templates = self.care.maintenance_templates()
        self.assertTrue({"HVAC filter", "Smoke detector", "Lawn maintenance", "Gutters",
                         "Water filter", "Generator", "Septic system"}.issubset(
                             {template["title"] for template in templates}))
        self.assertEqual(self.care.load(self.engine, self.actor())["schedules"], [])
        with self.assertRaises(self.care.DomainError) as denied:
            self.care.write(self.engine, self.actor("child"), "maintenance.create", None,
                            self.mutation(1, title="Filter", category="hvac", dueOn="2026-12-01"))
        self.assertEqual(denied.exception.status, 403)

    def test_maintenance_proposal_validation_and_application_share_domain_rules(self):
        proposed = {"title": "Replace HVAC filter", "category": "hvac", "assetTitle": "Upstairs HVAC",
                    "location": "Hall closet", "instructions": "Use a 16x25x1 filter", "assetNotes": "",
                    "frequency": "monthly", "intervalCount": 3, "dueOn": "2035-03-10",
                    "season": "", "assignedTo": "child", "estimatedCostCents": 2400}
        with self.engine.begin() as con:
            validated = self.care.validate_maintenance_proposal(con, self.actor(), {**proposed, "csrf": "session-token"})

        self.assertEqual(validated, proposed)
        self.assertEqual(self.care.load(self.engine, self.actor())["schedules"], [],
                         "validation must not create an active schedule")
        with self.engine.begin() as con:
            schedule_id, version = self.care.apply_maintenance_proposal(con, self.actor(), validated)

        saved = self.care.load(self.engine, self.actor())["schedules"][0]
        self.assertEqual((saved["id"], saved["version"], saved["dueOn"], saved["assignedTo"]),
                         (schedule_id, version, "2035-03-10", "child"))
        with self.engine.connect() as con:
            reminder = con.exec_driver_sql("""SELECT title,state FROM scheduled_reminders
                WHERE household_id='home' AND source_key=?""", (f"maintenance:{schedule_id}",)).mappings().one()
        self.assertEqual((reminder["title"], reminder["state"]), ("Home maintenance due: Replace HVAC filter", "active"))

    def test_maintenance_proposal_validation_rejects_invalid_date_and_foreign_assignee(self):
        base = {"title": "Inspect boiler", "category": "hvac", "assetTitle": "Boiler",
                "frequency": "once", "intervalCount": 1, "dueOn": "2035-03-10", "season": ""}
        with self.engine.begin() as con:
            con.exec_driver_sql("""INSERT INTO users(id,household_id,username,password_hash,display_name,role,disabled_at)
                VALUES('disabled','home','disabled','unused','Disabled','child',CURRENT_TIMESTAMP)""")
        for changes in ({"dueOn": "2035-02-30"}, {"assignedTo": "foreign"}, {"assignedTo": "disabled"},
                        {"frequency": "every-so-often"}):
            with self.subTest(changes=changes):
                with self.engine.begin() as con:
                    with self.assertRaises(self.care.DomainError):
                        self.care.validate_maintenance_proposal(con, self.actor(), {**base, **changes})
        self.assertEqual(self.care.load(self.engine, self.actor())["schedules"], [])

    def test_maintenance_schedule_completion_keeps_scoped_history(self):
        created = self.care.write(self.engine, self.actor(), "maintenance.create", None,
            self.mutation(2, title="HVAC filter", category="hvac", dueOn="2026-12-01",
                          frequency="monthly", intervalCount=3, assignedTo="child", estimatedCostCents=0,
                          instructions="Use 16x25x1", notes="Upstairs return"))
        schedule_id = created[1]["id"]
        self.assertEqual(created[1]["dueOn"], "2026-12-01")
        completed = self.care.write(self.engine, self.actor(), "maintenance.complete", schedule_id,
            self.mutation(3, expectedVersion=1, performedOn="2026-12-01", costCents=2400,
                          notes="Changed filter"))
        self.assertEqual(completed[1]["dueOn"], "2027-03-01")
        self.assertEqual(self.care.load(self.engine, self.actor())["history"][0]["costCents"], 2400)
        self.assertEqual(self.care.load(self.engine, self.actor("child"))["schedules"][0]["assignedTo"], "child")
        with self.assertRaises(self.care.DomainError) as foreign:
            self.care.write(self.engine, self.actor("foreign"), "maintenance.complete", schedule_id,
                            self.mutation(4, expectedVersion=2, performedOn="2027-03-01", costCents=0))
        self.assertEqual(foreign.exception.status, 404)

    def test_vehicle_service_records_validate_and_advance_odometer_schedules(self):
        vehicle = self.care.write(self.engine, self.actor(), "vehicle.create", None,
            self.mutation(5, make="Toyota", model="Prius", year=2022, fuel="hybrid",
                          odometer=28000, nickname="Blue car"))[1]
        service = self.care.write(self.engine, self.actor(), "vehicle.service.create", None,
            self.mutation(6, vehicleId=vehicle["id"], serviceType="Tire rotation",
                          performedOn="2026-11-27", odometer=28000, dueOdometer=33000,
                          intervalMiles=5000, costCents=7500, notes="Rotate and inspect"))[1]
        self.assertEqual(service["dueOdometer"], 33000)
        self.assertEqual(self.care.load(self.engine, self.actor())["vehicles"][0]["odometer"], 28000)
        with self.assertRaises(self.care.DomainError):
            self.care.write(self.engine, self.actor(), "vehicle.service.create", None,
                self.mutation(7, vehicleId=vehicle["id"], serviceType="Battery", performedOn="2026-11-26",
                              odometer=27000, costCents=0))
        current = self.care.load(self.engine, self.actor())["vehicles"][0]
        self.care.write(self.engine, self.actor(), "vehicle.update", vehicle["id"],
            self.mutation(20, expectedVersion=current["version"], make="Toyota", model="Prius", year=2022,
                          fuel="hybrid", odometer=33000, nickname="Blue car"))
        with self.engine.connect() as con:
            reminder = con.exec_driver_sql("""SELECT title,state FROM scheduled_reminders
                WHERE household_id='home' AND source_key=?""",
                (f"vehicle.service.mileage:{service['id']}",)).mappings().one()
        self.assertEqual(reminder["title"], "Mileage service due: Blue car: Tire rotation")
        self.assertEqual(reminder["state"], "active")

    def test_battery_inspection_uses_user_selected_date_interval_and_adult_reminder(self):
        with self.engine.begin() as con:
            con.exec_driver_sql("UPDATE households SET timezone='America/Chicago' WHERE id='home'")
        vehicle = self.care.write(self.engine, self.actor(), "vehicle.create", None,
            self.mutation(18, make="Toyota", model="Corolla", year=2016, fuel="gasoline",
                          odometer=70000, nickname="Family sedan"))[1]
        service = self.care.write(self.engine, self.actor(), "vehicle.service.create", None,
            self.mutation(19, vehicleId=vehicle["id"], serviceType="Battery inspection",
                          performedOn="2026-12-02", odometer=70000, intervalMonths=12,
                          costCents=2495, notes="Tested by local shop"))[1]

        self.assertEqual(service["dueOn"], "2027-12-02")
        self.assertEqual((service["intervalMonths"], service["costCents"]), (12, 2495))
        with self.engine.connect() as con:
            reminder = con.exec_driver_sql("""SELECT title,due_at,member_ids,state FROM scheduled_reminders
                WHERE household_id='home' AND source_key=?""",
                (f"vehicle.service.date:{service['id']}",)).mappings().one()
        self.assertEqual(reminder["title"], "Service due: Family sedan: Battery inspection")
        self.assertEqual(reminder["due_at"], "2027-12-02T15:00:00+00:00")
        self.assertEqual(reminder["member_ids"], '["owner"]')
        self.assertEqual(reminder["state"], "active")

    def test_one_time_completion_is_durable_and_idempotent_after_schedule_closes(self):
        schedule = self.care.write(self.engine, self.actor(), "maintenance.create", None,
            self.mutation(8, title="Replace smoke alarm battery", category="safety", dueOn="2026-12-01",
                          frequency="once"))[1]
        request = self.mutation(9, expectedVersion=1, performedOn="2026-12-01", costCents=1200)
        first = self.care.write(self.engine, self.actor(), "maintenance.complete", schedule["id"], request)
        replay = self.care.write(self.engine, self.actor(), "maintenance.complete", schedule["id"], request)
        self.assertEqual(first[1], replay[1])
        self.assertFalse(first[1]["active"])
        self.assertEqual(self.care.load(self.engine, self.actor())["schedules"], [])

    def test_maintenance_reminder_tracks_due_date_completion_and_archive(self):
        with self.engine.begin() as con:
            con.exec_driver_sql("UPDATE households SET timezone='America/Chicago' WHERE id='home'")
        schedule = self.care.write(self.engine, self.actor(), "maintenance.create", None,
            self.mutation(10, title="HVAC filter", category="hvac", dueOn="2026-12-15",
                          frequency="monthly", intervalCount=1, assignedTo="child"))[1]
        with self.engine.connect() as con:
            reminder = con.exec_driver_sql("""SELECT id,due_at,member_ids FROM scheduled_reminders
                WHERE household_id='home' AND category='maintenance'""").mappings().one()
        self.assertEqual(reminder["due_at"], "2026-12-15T15:00:00+00:00")
        self.assertEqual(reminder["member_ids"], '["owner"]', "property reminders stay within adult access")

        self.care.write(self.engine, self.actor(), "maintenance.complete", schedule["id"],
            self.mutation(11, expectedVersion=1, performedOn="2026-12-01", costCents=0))
        with self.engine.connect() as con:
            advanced = con.exec_driver_sql("SELECT due_at,state FROM scheduled_reminders WHERE id=?",
                                           (reminder["id"],)).mappings().one()
        self.assertEqual(advanced["due_at"], "2027-01-01T15:00:00+00:00")
        self.assertEqual(advanced["state"], "active")

        self.care.write(self.engine, self.actor(), "maintenance.archive", schedule["id"],
                        self.mutation(12, expectedVersion=2))
        with self.engine.connect() as con:
            state = con.exec_driver_sql("SELECT state FROM scheduled_reminders WHERE id=?",
                                        (reminder["id"],)).scalar_one()
        self.assertEqual(state, "cancelled")

    def test_vehicle_registration_date_and_mileage_sources_follow_latest_service(self):
        with self.engine.begin() as con:
            con.exec_driver_sql("UPDATE households SET timezone='America/Chicago' WHERE id='home'")
        vehicle = self.care.write(self.engine, self.actor(), "vehicle.create", None,
            self.mutation(13, make="Toyota", model="Prius", year=2022, fuel="hybrid",
                          odometer=28000, nickname="Blue car", registrationDue="2027-04-30"))[1]
        first_service = self.care.write(self.engine, self.actor(), "vehicle.service.create", None,
            self.mutation(14, vehicleId=vehicle["id"], serviceType="Oil change", performedOn="2026-12-01",
                          odometer=28000, dueOn="2027-05-10", dueOdometer=33000))[1]
        service_reminder_key = f"vehicle.service.date:{first_service['id']}"
        with self.engine.connect() as con:
            registration = con.exec_driver_sql("""SELECT id,due_at FROM scheduled_reminders
                WHERE household_id='home' AND source_key=?""", (f"vehicle.registration:{vehicle['id']}",)).mappings().one()
            date_reminder = con.exec_driver_sql("""SELECT id,due_at FROM scheduled_reminders
                WHERE household_id='home' AND source_key=?""", (service_reminder_key,)).mappings().one()
            mileage_before = con.exec_driver_sql("""SELECT 1 FROM scheduled_reminders
                WHERE household_id='home' AND source_key=?""",
                (f"vehicle.service.mileage:{first_service['id']}",)).fetchone()
        self.assertEqual(registration["due_at"], "2027-04-30T14:00:00+00:00")
        self.assertEqual(date_reminder["due_at"], "2027-05-10T14:00:00+00:00")
        self.assertIsNone(mileage_before, "mileage alert waits until the recorded odometer reaches its target")

        current_vehicle = self.care.load(self.engine, self.actor())["vehicles"][0]
        updated = self.care.write(self.engine, self.actor(), "vehicle.update", vehicle["id"],
            self.mutation(15, expectedVersion=current_vehicle["version"], make="Toyota", model="Prius",
                          year=2022, fuel="hybrid", odometer=33000, nickname="Blue car",
                          registrationDue="2027-04-30"))[1]
        self.assertEqual(updated["odometer"], 33000)
        with self.engine.connect() as con:
            mileage = con.exec_driver_sql("""SELECT id,state FROM scheduled_reminders
                WHERE household_id='home' AND source_key=?""",
                (f"vehicle.service.mileage:{first_service['id']}",)).mappings().one()
        self.assertEqual(mileage["state"], "active")

        second_service = self.care.write(self.engine, self.actor(), "vehicle.service.create", None,
            self.mutation(16, vehicleId=vehicle["id"], serviceType="Oil change", performedOn="2027-01-01",
                          odometer=33000, dueOn="2027-09-01", dueOdometer=38000))[1]
        with self.engine.connect() as con:
            self.assertEqual(con.exec_driver_sql("SELECT state FROM scheduled_reminders WHERE id=?",
                                                 (date_reminder["id"],)).scalar_one(), "cancelled")
            self.assertEqual(con.exec_driver_sql("SELECT state FROM scheduled_reminders WHERE id=?",
                                                 (mileage["id"],)).scalar_one(), "cancelled")
            self.assertEqual(con.exec_driver_sql("SELECT state FROM scheduled_reminders WHERE id=?",
                                                 (registration["id"],)).scalar_one(), "active")
            next_service = con.exec_driver_sql("""SELECT state,due_at FROM scheduled_reminders
                WHERE household_id='home' AND source_key=?""",
                (f"vehicle.service.date:{second_service['id']}",)).mappings().one()
        self.assertEqual(next_service["state"], "active")
        self.assertEqual(next_service["due_at"], "2027-09-01T14:00:00+00:00")

        latest_vehicle = self.care.load(self.engine, self.actor())["vehicles"][0]
        self.care.write(self.engine, self.actor(), "vehicle.archive", vehicle["id"],
                        self.mutation(17, expectedVersion=latest_vehicle["version"]))
        with self.engine.connect() as con:
            active = con.exec_driver_sql("""SELECT count(*) FROM scheduled_reminders
                WHERE household_id='home' AND state='active' AND source_key LIKE ?""",
                (f"vehicle.%:{vehicle['id']}%",)).scalar_one()
        self.assertEqual(active, 0)


if __name__ == "__main__":
    unittest.main()
