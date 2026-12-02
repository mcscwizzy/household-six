"""Server-stored Today preferences are validated and scoped to one member."""
import tempfile
import unittest
import uuid
from pathlib import Path
import json

from app import dashboard, database
from app.mutations import DomainError


class DashboardPreferencesTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="household-six-dashboard-preferences-")
        self.path = Path(self.temp.name) / "household.sqlite3"
        database.migrate(self.path)
        self.engine = database.engine(self.path)
        with self.engine.begin() as connection:
            connection.exec_driver_sql("INSERT INTO households(id,name) VALUES('home','Home'),('other','Other')")
            connection.exec_driver_sql("""INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                VALUES('owner','home','owner','unused','Owner','owner'),
                      ('child','home','child','unused','Child','child'),
                      ('other-owner','other','other','unused','Other','owner')""")

    def tearDown(self):
        database.engine.cache_clear()
        self.temp.cleanup()

    def actor(self, member="owner"):
        with self.engine.connect() as connection:
            return dict(connection.exec_driver_sql(
                "SELECT u.id,u.household_id,u.role,h.timezone FROM users u "
                "JOIN households h ON h.id=u.household_id WHERE u.id=?", (member,),
            ).mappings().one())

    def test_defaults_include_every_supported_section_without_preinserting_rows(self):
        preferences = dashboard.get_preferences(self.engine, self.actor())
        self.assertEqual(preferences["visibleSections"], dashboard.TODAY_SECTIONS)
        self.assertEqual(preferences["sectionOrder"], dashboard.TODAY_SECTIONS)
        self.assertEqual(preferences["version"], 0)
        with self.engine.connect() as connection:
            self.assertEqual(connection.exec_driver_sql(
                "SELECT count(*) FROM dashboard_preferences").scalar_one(), 0)

    def test_update_is_versioned_and_member_scoped(self):
        order = ["chores", "appointments", "upcoming", "meals", "overdue", "unscheduled",
                 "maintenance", "vehicles", "shopping", "rewards"]
        owner = dashboard.update_preferences(self.engine, self.actor(), {
            "visibleSections": ["appointments", "chores", "shopping"], "expectedVersion": 0,
            "sectionOrder": order, "mutationId": str(uuid.uuid4()),
        })
        child = dashboard.get_preferences(self.engine, self.actor("child"))
        self.assertEqual(owner, {"visibleSections": ["appointments", "chores", "shopping"],
                                 "sectionOrder": order, "version": 1})
        self.assertEqual(child["visibleSections"], dashboard.TODAY_SECTIONS)
        self.assertEqual(child["sectionOrder"], dashboard.TODAY_SECTIONS)

        with self.assertRaises(DomainError) as conflict:
            dashboard.update_preferences(self.engine, self.actor(), {
                "visibleSections": ["chores"], "expectedVersion": 0, "mutationId": str(uuid.uuid4()),
            })
        self.assertEqual(conflict.exception.status, 409)

    def test_exact_replay_is_idempotent_and_reused_id_with_new_input_conflicts(self):
        request = {"visibleSections": ["chores", "shopping"], "expectedVersion": 0,
                   "mutationId": str(uuid.uuid4())}
        saved = dashboard.update_preferences(self.engine, self.actor(), request)
        replay = dashboard.update_preferences(self.engine, self.actor(), request)
        self.assertEqual(replay, saved)
        with self.assertRaises(DomainError) as reused:
            dashboard.update_preferences(self.engine, self.actor(), {
                **request, "visibleSections": ["meals"],
            })
        self.assertEqual(reused.exception.status, 409)

    def test_unknown_duplicate_and_malformed_sections_are_rejected(self):
        invalid = (
            ["unknown"], ["chores", "chores"], "chores", [None],
        )
        for index, visible in enumerate(invalid):
            with self.subTest(visible=visible), self.assertRaises(DomainError) as rejected:
                dashboard.update_preferences(self.engine, self.actor(), {
                    "visibleSections": visible, "expectedVersion": 0, "mutationId": str(uuid.uuid4()),
                })
            self.assertEqual(rejected.exception.status, 422)

        with self.assertRaises(DomainError) as foreign_target:
            dashboard.update_preferences(self.engine, self.actor(), {
                "visibleSections": ["chores"], "expectedVersion": 0,
                "mutationId": str(uuid.uuid4()), "memberId": "other-owner",
            })
        self.assertEqual(foreign_target.exception.status, 422)

    def test_section_order_must_be_a_complete_permutation(self):
        invalid_orders = (
            ["chores"],
            [*dashboard.TODAY_SECTIONS[:-1], "chores"],
            [*dashboard.TODAY_SECTIONS[:-1], "unknown"],
            "chores",
            [*dashboard.TODAY_SECTIONS[:-1], None],
        )
        for order in invalid_orders:
            with self.subTest(order=order), self.assertRaises(DomainError) as rejected:
                dashboard.update_preferences(self.engine, self.actor(), {
                    "visibleSections": dashboard.TODAY_SECTIONS,
                    "sectionOrder": order,
                    "expectedVersion": 0,
                    "mutationId": str(uuid.uuid4()),
                })
            self.assertEqual(rejected.exception.status, 422)

    def test_visibility_update_from_older_client_preserves_saved_order(self):
        order = ["chores", "appointments", "upcoming", "meals", "overdue", "unscheduled",
                 "maintenance", "vehicles", "shopping", "rewards"]
        dashboard.update_preferences(self.engine, self.actor(), {
            "visibleSections": ["chores"], "sectionOrder": order,
            "expectedVersion": 0, "mutationId": str(uuid.uuid4()),
        })
        saved = dashboard.update_preferences(self.engine, self.actor(), {
            "visibleSections": ["chores", "shopping"],
            "expectedVersion": 1, "mutationId": str(uuid.uuid4()),
        })
        self.assertEqual(saved["sectionOrder"], order)

    def test_preference_change_advances_durable_household_revision(self):
        with self.engine.connect() as connection:
            before = connection.exec_driver_sql(
                "SELECT COALESCE((SELECT revision FROM household_revisions WHERE household_id='home'),0)"
            ).scalar_one()
        dashboard.update_preferences(self.engine, self.actor(), {
            "visibleSections": ["appointments", "chores"],
            "sectionOrder": ["chores", "appointments", "upcoming", "meals", "overdue", "unscheduled",
                             "maintenance", "vehicles", "shopping", "rewards"],
            "expectedVersion": 0,
            "mutationId": str(uuid.uuid4()),
        })
        with self.engine.connect() as connection:
            after = connection.exec_driver_sql(
                "SELECT revision FROM household_revisions WHERE household_id='home'"
            ).scalar_one()
        self.assertEqual(after, before + 1)

    def test_dashboard_response_includes_only_actor_preferences(self):
        dashboard.update_preferences(self.engine, self.actor("child"), {
            "visibleSections": ["meals"], "expectedVersion": 0, "mutationId": str(uuid.uuid4()),
        })
        result = dashboard.load(self.engine, self.actor("child"))
        self.assertEqual(result["preferences"]["visibleSections"], ["meals"])

    def test_order_migration_preserves_existing_visibility_and_version(self):
        from alembic import command, config

        with tempfile.TemporaryDirectory(prefix="household-six-today-order-migration-") as temp:
            path = Path(temp) / "legacy.sqlite3"
            settings = config.Config()
            settings.set_main_option("script_location", str(database.ROOT / "app" / "db_migrations"))
            engine = database.engine(path)
            try:
                with engine.connect() as connection:
                    connection.exec_driver_sql("BEGIN IMMEDIATE")
                    settings.attributes["connection"] = connection
                    command.upgrade(settings, "043_calendar_subscriptions")
                    connection.commit()
                with engine.begin() as connection:
                    connection.exec_driver_sql("INSERT INTO households(id,name) VALUES('home','Home')")
                    connection.exec_driver_sql("""INSERT INTO users
                        (id,household_id,username,password_hash,display_name,role)
                        VALUES('owner','home','owner','unused','Owner','owner')""")
                    connection.exec_driver_sql("""INSERT INTO dashboard_preferences
                        (household_id,member_id,visible_sections,version)
                        VALUES('home','owner','[\"shopping\",\"chores\"]',7)""")
                with engine.connect() as connection:
                    connection.exec_driver_sql("BEGIN IMMEDIATE")
                    settings.attributes["connection"] = connection
                    command.upgrade(settings, "head")
                    connection.commit()
                with engine.connect() as connection:
                    migrated = connection.exec_driver_sql("""SELECT visible_sections,section_order,version
                        FROM dashboard_preferences WHERE household_id='home' AND member_id='owner'""").mappings().one()
                    versions = {row[0] for row in connection.exec_driver_sql(
                        "SELECT version FROM schema_migrations").all()}
                self.assertEqual(json.loads(migrated["visible_sections"]), ["shopping", "chores"])
                self.assertEqual(json.loads(migrated["section_order"]), dashboard.TODAY_SECTIONS)
                self.assertEqual(migrated["version"], 7)
                self.assertIn(44, versions)
            finally:
                database.engine.cache_clear()


    def test_defaults_are_shared_by_household_and_do_not_preinsert_rows(self):
        preferences = dashboard.get_wall_preferences(self.engine, self.actor())
        self.assertEqual(preferences["enabledWidgets"], dashboard.WALL_WIDGETS)
        self.assertTrue(preferences["showClock"])
        self.assertTrue(preferences["showCalendar"])
        self.assertTrue(preferences["screensaverEnabled"])
        self.assertIsNone(preferences["displayStart"])
        self.assertIsNone(preferences["displayEnd"])
        self.assertIsNone(preferences["quietStart"])
        self.assertIsNone(preferences["quietEnd"])
        self.assertEqual(preferences["version"], 0)
        with self.engine.connect() as connection:
            self.assertEqual(connection.exec_driver_sql(
                "SELECT count(*) FROM wall_display_preferences").scalar_one(), 0)

    def test_update_is_household_scoped_versioned_and_idempotent(self):
        request = {
            "enabledWidgets": ["chores", "announcements"], "showClock": False,
            "showCalendar": True, "screensaverEnabled": True,
            "displayStart": "07:00", "displayEnd": "22:30",
            "quietStart": "21:00", "quietEnd": "06:30",
            "expectedVersion": 0, "mutationId": str(uuid.uuid4()),
        }
        saved = dashboard.update_wall_preferences(self.engine, self.actor(), request)
        self.assertEqual(saved["enabledWidgets"], ["chores", "announcements"])
        self.assertEqual(saved["version"], 1)
        self.assertEqual(dashboard.get_wall_preferences(self.engine, self.actor("child")), saved)
        self.assertNotEqual(dashboard.get_wall_preferences(self.engine, self.actor("other-owner")), saved)
        self.assertEqual(dashboard.update_wall_preferences(self.engine, self.actor(), request), saved)
        with self.assertRaises(DomainError) as conflict:
            dashboard.update_wall_preferences(self.engine, self.actor(), {
                **request, "mutationId": str(uuid.uuid4()), "expectedVersion": 0,
            })
        self.assertEqual(conflict.exception.status, 409)

    def test_rejects_unknown_fields_widgets_bad_times_and_unpaired_windows(self):
        base = {
            "enabledWidgets": ["chores"], "showClock": True, "showCalendar": True,
            "screensaverEnabled": True, "displayStart": None, "displayEnd": None,
            "quietStart": None, "quietEnd": None, "expectedVersion": 0,
            "mutationId": str(uuid.uuid4()),
        }
        invalid = (
            {**base, "enabledWidgets": ["budgets"]},
            {**base, "enabledWidgets": ["chores", "chores"]},
            {**base, "showClock": 1},
            {**base, "displayStart": "7:00", "displayEnd": "22:00"},
            {**base, "displayStart": "08:00"},
            {**base, "quietStart": "09:00", "quietEnd": "09:00"},
            {**base, "extra": True},
        )
        for data in invalid:
            with self.subTest(data=data), self.assertRaises(DomainError) as rejected:
                dashboard.update_wall_preferences(self.engine, self.actor(), data)
            self.assertEqual(rejected.exception.status, 422)

    def test_children_cannot_change_household_display_preferences(self):
        with self.assertRaises(DomainError) as denied:
            dashboard.update_wall_preferences(self.engine, self.actor("child"), {
                "enabledWidgets": [], "showClock": True, "showCalendar": True,
                "screensaverEnabled": True, "displayStart": None, "displayEnd": None,
                "quietStart": None, "quietEnd": None, "expectedVersion": 0,
                "mutationId": str(uuid.uuid4()),
            })
        self.assertEqual(denied.exception.status, 403)
