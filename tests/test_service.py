"""Domain and persistence regression tests using disposable SQLite databases."""
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace


class HouseholdServiceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="household-six-test-")
        os.environ["DATA_DIR"] = cls.temp.name
        from app import server
        cls.service = server
        server.migrate()

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        s = self.service
        self.con = s.connect()
        self.con.execute("PRAGMA foreign_keys=ON")
        self.con.execute("DELETE FROM audit_log")
        self.con.execute("DELETE FROM points_ledger")
        self.con.execute("DELETE FROM items")
        self.con.execute("DELETE FROM sessions")
        self.con.execute("DELETE FROM users")
        self.con.execute("DELETE FROM households")
        self.con.execute("INSERT INTO households(id,name) VALUES('home','Home')")
        self.con.execute("INSERT INTO households(id,name) VALUES('other','Other')")
        self.con.execute("INSERT INTO users(id,household_id,username,password_hash,display_name,role) VALUES('parent','home','parent','unused','Parent','owner')")
        self.con.execute("INSERT INTO users(id,household_id,username,password_hash,display_name,role) VALUES('child','home','child','unused','Child','child')")
        self.con.execute("INSERT INTO users(id,household_id,username,password_hash,display_name,role) VALUES('other-user','other','other','unused','Other','owner')")
        self.con.commit()

    def tearDown(self):
        self.con.close()

    def test_password_hash_is_salted_and_verifiable(self):
        s=self.service
        one=s.pw_hash("correct horse battery staple")
        two=s.pw_hash("correct horse battery staple")
        self.assertNotEqual(one,two)
        self.assertTrue(s.verify_password("correct horse battery staple",one))
        self.assertFalse(s.verify_password("wrong",one))

    def test_csrf_tokens_from_multiple_open_tabs_remain_valid(self):
        s=self.service
        self.con.execute("INSERT INTO sessions(id_hash,user_id,csrf_hash,expires_at) VALUES('session-hash','parent',?,'2999-01-01T00:00:00+00:00')", (s.digest("old"),))
        self.con.execute("INSERT INTO csrf_tokens(session_id_hash,token_hash) VALUES('session-hash',?)", (s.digest("old"),))
        self.con.execute("INSERT INTO csrf_tokens(session_id_hash,token_hash) VALUES('session-hash',?)", (s.digest("new"),))
        self.con.commit()
        self.assertTrue(s.valid_csrf(self.con,"session-hash","old","home"))
        self.assertTrue(s.valid_csrf(self.con,"session-hash","new","home"))
        self.assertFalse(s.valid_csrf(self.con,"session-hash","old","other"))
        s.store_csrf(self.con,"session-hash","foreign-household-token","other")
        count = self.con.execute("SELECT COUNT(*) FROM csrf_tokens WHERE session_id_hash='session-hash'").fetchone()[0]
        self.assertEqual(count, 2)

    def test_foreign_household_cannot_prune_csrf_tokens_for_another_session(self):
        s=self.service
        self.con.execute("INSERT INTO sessions(id_hash,user_id,csrf_hash,expires_at) VALUES('session-hash','parent',?,'2999-01-01T00:00:00+00:00')", (s.digest("tab-0"),))
        for index in range(17):
            self.con.execute("INSERT INTO csrf_tokens(session_id_hash,token_hash) VALUES('session-hash',?)",
                             (s.digest(f"tab-{index}"),))
        self.con.commit()

        s.store_csrf(self.con, "session-hash", "foreign-household-token", "other")

        count = self.con.execute("SELECT COUNT(*) FROM csrf_tokens WHERE session_id_hash='session-hash'").fetchone()[0]
        self.assertEqual(count, 17)

    def test_server_authentication_queries_execute_in_process(self):
        from app import accounts, database

        s = self.service
        original_password = "A disposable parent passphrase"
        self.con.execute("UPDATE users SET password_hash=? WHERE id='parent'", (s.pw_hash(original_password),))
        self.con.commit()

        def context(path, token=None, route_name="write_api"):
            request = SimpleNamespace(
                headers={}, client=SimpleNamespace(host="127.0.0.1"),
                cookies={s.COOKIE: token} if token else {},
                url=SimpleNamespace(path=path), scope={"route": SimpleNamespace(name=route_name)},
                path_params={}, query_params={},
            )
            return s.RequestContext(request)

        login = context("/api/login").login({"username": "parent", "password": original_password})
        self.assertEqual(login.status_code, 200)
        token = login.headers["set-cookie"].split(";", 1)[0].partition("=")[2]
        me = context("/api/me", token).read()
        csrf = json.loads(me.body)["csrf"]

        second_login = context("/api/login").open_session("parent")
        second_token = second_login.headers["set-cookie"].split(";", 1)[0].partition("=")[2]
        changed = context("/api/password", token).write({
            "csrf": csrf, "currentPassword": original_password,
            "newPassword": "A replacement parent passphrase",
        })
        self.assertEqual(changed.status_code, 200)
        with s.connect() as connection:
            remaining = connection.execute("SELECT 1 FROM sessions WHERE id_hash=?",
                                           (s.digest(second_token),)).fetchone()
        self.assertIsNone(remaining)

        actor = {"id": "parent", "household_id": "home", "role": "owner"}
        accounts.set_parent_pin(database.engine(s.DB_PATH), actor, "539182")
        managed = accounts.create_managed_child(database.engine(s.DB_PATH), actor, "Managed child")
        profile_login = context("/api/login").open_session("parent")
        profile_token = profile_login.headers["set-cookie"].split(";", 1)[0].partition("=")[2]
        switched = context("/api/profiles/switch", profile_token, "profiles.switch").write({
            "csrf": json.loads(profile_login.body)["csrf"], "targetId": managed["id"], "pin": "539182",
        })
        self.assertEqual(switched.status_code, 200)
        logged_out = context("/api/logout", profile_token).write({"csrf": json.loads(switched.body)["csrf"]})
        self.assertEqual(logged_out.status_code, 204)

    def test_household_queries_do_not_leak_other_household(self):
        s=self.service
        self.con.execute("INSERT INTO items(id,household_id,kind,title,created_by) VALUES('private','other','task','Private task','other-user')")
        self.con.execute("INSERT INTO items(id,household_id,kind,title,created_by) VALUES('mine','home','task','Home task','parent')")
        self.con.commit()
        self.assertEqual([row["id"] for row in s.list_items(self.con,"home","task")],["mine"])
        self.assertEqual(s.complete_item(self.con,"private","home","parent","owner"),None)

    def test_household_revision_advances_with_data_and_rolls_back_atomically(self):
        before = {row["household_id"]: row["revision"] for row in self.con.execute(
            "SELECT household_id,revision FROM household_revisions")}
        self.con.execute("BEGIN IMMEDIATE")
        self.con.execute("INSERT INTO items(id,household_id,kind,title,created_by) VALUES('rolled-back','home','task','Temporary','parent')")
        during = self.con.execute("SELECT revision FROM household_revisions WHERE household_id='home'").fetchone()[0]
        self.assertGreater(during, before["home"])
        self.con.rollback()
        after_rollback = self.con.execute("SELECT revision FROM household_revisions WHERE household_id='home'").fetchone()[0]
        self.assertEqual(after_rollback, before["home"])

        self.con.execute("INSERT INTO items(id,household_id,kind,title,created_by) VALUES('committed','home','task','Saved','parent')")
        self.con.commit()
        after_commit = self.con.execute("SELECT revision FROM household_revisions WHERE household_id='home'").fetchone()[0]
        other_after = self.con.execute("SELECT revision FROM household_revisions WHERE household_id='other'").fetchone()[0]
        self.assertGreater(after_commit, before["home"])
        self.assertEqual(other_after, before["other"])

    def test_repeated_completion_awards_points_once(self):
        s=self.service
        self.con.execute("INSERT INTO items(id,household_id,kind,title,assigned_to,value,created_by) VALUES('chore','home','task','Feed the cat','child',4,'parent')")
        self.con.commit()
        self.con.execute("BEGIN IMMEDIATE")
        first=s.complete_item(self.con,"chore","home","parent","owner")
        self.con.commit()
        self.con.execute("BEGIN IMMEDIATE")
        second=s.complete_item(self.con,"chore","home","parent","owner")
        self.con.commit()
        total=self.con.execute("SELECT SUM(amount) FROM points_ledger WHERE member_id='child'").fetchone()[0]
        self.assertEqual(first["version"],2)
        self.assertEqual(second["version"],2)
        self.assertEqual(total,4)

    def test_child_cannot_complete_another_members_task(self):
        s=self.service
        self.con.execute("INSERT INTO users(id,household_id,username,password_hash,display_name,role) VALUES('sibling','home','sibling','unused','Sibling','child')")
        self.con.execute("INSERT INTO items(id,household_id,kind,title,assigned_to,created_by) VALUES('sibling-task','home','task','Sibling task','sibling','parent')")
        self.con.commit()
        with self.assertRaises(PermissionError):
            s.complete_item(self.con,"sibling-task","home","child","child")

    def test_calendar_event_is_not_a_completable_task(self):
        s=self.service
        self.con.execute("INSERT INTO items(id,household_id,kind,title,created_by) VALUES('event','home','event','Birthday','parent')")
        self.con.commit()
        with self.assertRaises(PermissionError):
            s.complete_item(self.con,"event","home","parent","owner")

    def test_read_only_display_cannot_complete_item(self):
        s=self.service
        self.con.execute("INSERT INTO items(id,household_id,kind,title,created_by) VALUES('display-task','home','task','Stay read-only','parent')")
        self.con.commit()
        with self.assertRaises(PermissionError):
            s.complete_item(self.con,"display-task","home","other-user","display")

    def test_only_owner_can_create_an_administrator(self):
        s=self.service
        self.assertTrue(s.can_create_member("owner", "admin"))
        self.assertFalse(s.can_create_member("admin", "admin"))
        self.assertFalse(s.can_create_member("adult", "adult"))
        self.assertFalse(s.can_create_member("child", "child"))
        self.assertFalse(s.can_create_member("display", "child"))

    def test_child_and_display_creation_permissions_are_limited(self):
        s=self.service
        self.assertTrue(s.can_create_item("child", "task"))
        self.assertTrue(s.can_create_item("child", "shopping"))
        self.assertFalse(s.can_create_item("child", "reward"))
        self.assertFalse(s.can_create_item("child", "event"))
        self.assertFalse(s.can_create_item("display", "task"))

    def test_write_routes_use_the_explicit_role_permission_matrix(self):
        s=self.service
        self.assertEqual(s.write_permission("chore.complete", "child"), "chore.complete.assigned")
        self.assertEqual(s.write_permission("shopping.item.create", "child"), "shopping.write")
        self.assertEqual(s.write_permission("reward.request", "child"), "reward.request")
        self.assertEqual(s.write_permission("calendar.create", "adult"), "calendar.write")
        self.assertEqual(s.write_permission("maintenance.create", "owner"), "maintenance.manage")
        self.assertEqual(s.write_permission("vehicle.service.create", "adult"), "vehicles.manage")
        self.assertEqual(s.write_permission("budget.expense.create", "adult"), "budget.manage")
        self.assertEqual(s.write_permission("recipe.favorite", "child"), "recipe.favorite.self")
        self.assertFalse(s.permissions.allowed("child", "budget.read"))
        self.assertFalse(s.permissions.allowed("display", "private.document.read"))

    def test_notification_permissions_are_explicit_by_role(self):
        from app.permissions import allowed

        for role in ("owner", "admin", "adult", "child"):
            self.assertTrue(allowed(role, "notifications.read.self"))
            self.assertTrue(allowed(role, "notifications.preferences.self"))
        for role in ("owner", "admin", "adult"):
            self.assertTrue(allowed(role, "reminders.manage"))
        self.assertTrue(allowed("child", "reminder.create.self"))
        for permission in ("reminders.manage", "reminder.create.self", "notifications.read.self",
                           "notifications.preferences.self"):
            self.assertFalse(allowed("display", permission))

    def test_completion_rejects_a_stale_entity_version(self):
        s=self.service
        self.con.execute("INSERT INTO items(id,household_id,kind,title,created_by) VALUES('versioned','home','task','Versioned task','parent')")
        self.con.commit()
        with self.assertRaises(s.ConflictError):
            s.complete_item(self.con,"versioned","home","parent","owner",expected_version=0)

    def test_mutation_receipts_reject_reuse_of_an_operation_id(self):
        self.con.execute("INSERT INTO items(id,household_id,kind,title,created_by) VALUES('receipt-item','home','task','Receipt task','parent')")
        values=("home","operation-1","parent","item.complete","receipt-item",2)
        self.con.execute("INSERT INTO mutation_receipts(household_id,mutation_id,actor_id,operation,entity_id,result_version) VALUES(?,?,?,?,?,?)", values)
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute("INSERT INTO mutation_receipts(household_id,mutation_id,actor_id,operation,entity_id,result_version) VALUES(?,?,?,?,?,?)", values)

    def test_mutation_identifiers_must_be_canonical_uuids(self):
        self.assertTrue(self.service.valid_mutation_id("123e4567-e89b-12d3-a456-426614174000"))
        self.assertFalse(self.service.valid_mutation_id("same-id"))
        self.assertFalse(self.service.valid_mutation_id("123E4567-E89B-12D3-A456-426614174000"))

    def test_expired_or_disabled_sessions_are_rejected(self):
        s=self.service
        self.con.execute("INSERT INTO sessions(id_hash,user_id,csrf_hash,expires_at) VALUES('active-hash','parent','csrf','2999-01-01T00:00:00+00:00')")
        self.con.execute("INSERT INTO sessions(id_hash,user_id,csrf_hash,expires_at) VALUES('expired-hash','parent','csrf','2000-01-01T00:00:00+00:00')")
        self.con.commit()
        self.assertIsNotNone(s.lookup_session(self.con,"active-hash"))
        self.assertIsNone(s.lookup_session(self.con,"expired-hash"))
        self.con.execute("UPDATE users SET disabled_at='2026-11-27T00:00:00+00:00' WHERE id='parent'")
        self.con.commit()
        self.assertIsNone(s.lookup_session(self.con,"active-hash"))

    def test_migrations_are_recorded_and_preserve_alpha_records(self):
        s=self.service
        original_dir, original_path=s.DATA_DIR, s.DB_PATH
        with tempfile.TemporaryDirectory(prefix="hs-alpha-upgrade-") as temp:
            try:
                s.DATA_DIR=Path(temp)/"data"
                s.DATA_DIR.mkdir()
                s.DB_PATH=s.DATA_DIR/"household.sqlite3"
                legacy=s.connect()
                legacy.executescript((Path(__file__).resolve().parents[1]/"migrations/001_initial.sql").read_text())
                legacy.execute("INSERT INTO households(id,name,timezone) VALUES('legacy-home','Old Home','America/Chicago')")
                legacy.execute("INSERT INTO users(id,household_id,username,password_hash,display_name,role) VALUES('legacy-parent','legacy-home','parent','salt.hash','Parent','owner')")
                legacy.execute("INSERT INTO users(id,household_id,username,password_hash,display_name,role) VALUES('legacy-child','legacy-home','child','child-hash','Child','child')")
                legacy.execute("INSERT INTO items(id,household_id,kind,title,assigned_to,value,created_by,created_at) VALUES('legacy-task','legacy-home','task','Keep this task','legacy-child',3,'legacy-parent','2020-01-02 03:04:05')")
                legacy.execute("INSERT INTO points_ledger(id,household_id,member_id,item_id,amount,reason) VALUES('legacy-ledger','legacy-home','legacy-child','legacy-task',3,'task.complete')")
                legacy.commit()
                legacy.close()

                s.migrate()
                upgraded=s.connect()
                self.assertEqual(upgraded.execute("SELECT password_hash FROM users WHERE id='legacy-parent'").fetchone()[0], "salt.hash")
                task=upgraded.execute("SELECT assigned_to,created_at FROM items WHERE id='legacy-task'").fetchone()
                self.assertEqual((task["assigned_to"],task["created_at"]), ("legacy-child", "2020-01-02 03:04:05"))
                ledger=upgraded.execute("SELECT id,amount FROM points_ledger WHERE id='legacy-ledger'").fetchone()
                self.assertEqual((ledger["id"],ledger["amount"]), ("legacy-ledger",3))
                versions={row[0] for row in upgraded.execute("SELECT version FROM schema_migrations")}
                self.assertEqual(versions, set(range(1, 51)))
                self.assertIn("auth_rate_limits", {
                    row[0] for row in upgraded.execute("SELECT name FROM sqlite_master WHERE type='table'")
                })
                self.assertIn("allowance_schedules", {
                    row[0] for row in upgraded.execute("SELECT name FROM sqlite_master WHERE type='table'")
                })
                self.assertIn("dashboard_preferences", {
                    row[0] for row in upgraded.execute("SELECT name FROM sqlite_master WHERE type='table'")
                })
                self.assertIn("mcp_http_rate_limits", {
                    row[0] for row in upgraded.execute("SELECT name FROM sqlite_master WHERE type='table'")
                })
                self.assertIn("calendar_subscriptions", {
                    row[0] for row in upgraded.execute("SELECT name FROM sqlite_master WHERE type='table'")
                })
                self.assertIn("calendar_subscription_events", {
                    row[0] for row in upgraded.execute("SELECT name FROM sqlite_master WHERE type='table'")
                })
                self.assertIn("calendar_occurrence_overrides", {
                    row[0] for row in upgraded.execute("SELECT name FROM sqlite_master WHERE type='table'")
                })
                self.assertIn("wall_display_preferences", {
                    row[0] for row in upgraded.execute("SELECT name FROM sqlite_master WHERE type='table'")
                })
                self.assertIn("photos", {
                    row[0] for row in upgraded.execute("SELECT name FROM sqlite_master WHERE type='table'")
                })
                self.assertIn("household_revisions", {
                    row[0] for row in upgraded.execute("SELECT name FROM sqlite_master WHERE type='table'")
                })
                self.assertGreater(upgraded.execute(
                    "SELECT revision FROM household_revisions WHERE household_id='legacy-home'").fetchone()[0], 0)
                self.assertIn("photo_preferences", {
                    row[0] for row in upgraded.execute("SELECT name FROM sqlite_master WHERE type='table'")
                })
                self.assertIn("morning_reminder_time", {
                    row[1] for row in upgraded.execute("PRAGMA table_info(household_chore_preferences)")
                })
                self.assertIn("interval_days", {row[1] for row in upgraded.execute("PRAGMA table_info(habits)")})
                self.assertIn("barcode", {row[1] for row in upgraded.execute("PRAGMA table_info(inventory_stock)")})
                self.assertIn("source_key", {row[1] for row in upgraded.execute("PRAGMA table_info(scheduled_reminders)")})
                self.assertIn("reminder_time", {row[1] for row in upgraded.execute("PRAGMA table_info(reading_plans)")})
                self.assertIn("disabled_at", {row[1] for row in upgraded.execute("PRAGMA table_info(users)")})
                self.assertIn("avatar_key", {row[1] for row in upgraded.execute("PRAGMA table_info(users)")})
                upgraded.close()
            finally:
                s.DATA_DIR, s.DB_PATH=original_dir, original_path

    def test_event_hub_only_notifies_subscribers_in_that_household(self):
        s=self.service
        mine=s.EVENTS.subscribe("home")
        theirs=s.EVENTS.subscribe("other")
        s.EVENTS.publish("home",{"kind":"task","id":"one","action":"created"})
        self.assertEqual(mine.get_nowait(),'{"kind":"task","id":"one","action":"created"}')
        self.assertTrue(theirs.empty())
        s.EVENTS.unsubscribe("home",mine)
        s.EVENTS.unsubscribe("other",theirs)


if __name__ == "__main__":
    unittest.main()
