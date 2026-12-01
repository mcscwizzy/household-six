"""Server-stored Today preferences are validated and scoped to one member."""
import tempfile
import unittest
import uuid
from pathlib import Path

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
        self.assertEqual(preferences["version"], 0)
        with self.engine.connect() as connection:
            self.assertEqual(connection.exec_driver_sql(
                "SELECT count(*) FROM dashboard_preferences").scalar_one(), 0)

    def test_update_is_versioned_and_member_scoped(self):
        owner = dashboard.update_preferences(self.engine, self.actor(), {
            "visibleSections": ["appointments", "chores", "shopping"], "expectedVersion": 0,
            "mutationId": str(uuid.uuid4()),
        })
        child = dashboard.get_preferences(self.engine, self.actor("child"))
        self.assertEqual(owner, {"visibleSections": ["appointments", "chores", "shopping"], "version": 1})
        self.assertEqual(child["visibleSections"], dashboard.TODAY_SECTIONS)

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

    def test_dashboard_response_includes_only_actor_preferences(self):
        dashboard.update_preferences(self.engine, self.actor("child"), {
            "visibleSections": ["meals"], "expectedVersion": 0, "mutationId": str(uuid.uuid4()),
        })
        result = dashboard.load(self.engine, self.actor("child"))
        self.assertEqual(result["preferences"]["visibleSections"], ["meals"])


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
