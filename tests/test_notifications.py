"""Durable local reminders, per-member notification state and bounded recovery."""
import importlib
import tempfile
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app import database


class NotificationSchedulerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.notifications = importlib.import_module("app.notifications")
        cls.inventory = importlib.import_module("app.inventory")
        cls.announcements = importlib.import_module("app.announcements")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="household-six-notifications-")
        self.path = Path(self.temp.name) / "household.sqlite3"
        database.migrate(self.path)
        self.engine = database.engine(self.path)
        with self.engine.begin() as con:
            con.exec_driver_sql("INSERT INTO households(id,name,timezone) VALUES('home','Home','UTC'),('other','Other','UTC')")
            con.exec_driver_sql("""INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                VALUES('owner','home','owner','unused','Owner','owner'),
                      ('adult','home','adult','unused','Adult','adult'),
                      ('child','home','child','unused','Child','child'),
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

    def test_recurring_reminder_advances_to_first_valid_minute_across_dst_gap(self):
        due = datetime.fromisoformat("2027-03-13T08:30:00+00:00")
        now = datetime.fromisoformat("2027-03-14T07:00:00+00:00")

        next_due = self.notifications._advance_occurrence(due, now, "daily", 1, "America/Chicago")

        self.assertEqual(next_due, datetime(2027, 3, 14, 8, 0, tzinfo=timezone.utc))

    def inventory_actor(self, member="owner"):
        with database.LegacyConnection(self.path) as con:
            return con.execute("""SELECT u.id,u.household_id,u.role,h.timezone
                FROM users u JOIN households h ON h.id=u.household_id WHERE u.id=?""", (member,)).fetchone()

    def inventory_write(self, actor, operation, target, fields):
        return self.inventory.write(self.engine, actor, operation, target, {
            **fields, "mutationId": str(uuid.uuid4()),
        })

    def test_announcement_notifications_follow_audience_and_archive_cancels_pending_job(self):
        actor = self.inventory_actor("owner")

        def publish(fields):
            return self.announcements.write(self.engine, actor, "announcement.create", None, {
                "mutationId": str(uuid.uuid4()), "title": "Private family notice",
                "details": "Sensitive text is not copied to notification previews.",
                "pinned": False, "expiresOn": "", **fields,
            })

        _, targeted, _ = publish({"memberIds": ["child"]})
        with self.engine.connect() as con:
            targeted_job = con.exec_driver_sql("""SELECT id,due_at,member_ids FROM scheduled_reminders
                WHERE household_id='home' AND source_key=?""", (f"announcement:{targeted['id']}",)).mappings().one()
        self.assertEqual(targeted_job["member_ids"], '["child"]')
        self.notifications.process_due(self.engine, now=targeted_job["due_at"])
        with self.engine.connect() as con:
            targeted_notifications = con.exec_driver_sql("""SELECT user_id,title,body FROM notifications
                WHERE household_id='home' AND reminder_id=?""", (targeted_job["id"],)).mappings().all()
        self.assertEqual({item["user_id"] for item in targeted_notifications}, {"child"})
        self.assertEqual(len(targeted_notifications), 1)
        self.assertNotIn("Sensitive text", targeted_notifications[0]["title"] + targeted_notifications[0]["body"])

        _, family_wide, _ = publish({"memberIds": []})
        with self.engine.connect() as con:
            family_job = con.exec_driver_sql("""SELECT id,due_at,member_ids FROM scheduled_reminders
                WHERE household_id='home' AND source_key=?""", (f"announcement:{family_wide['id']}",)).mappings().one()
        self.assertEqual(family_job["member_ids"], '["adult","child","owner"]')
        self.notifications.process_due(self.engine, now=family_job["due_at"])
        with self.engine.connect() as con:
            family_notifications = con.exec_driver_sql("SELECT user_id FROM notifications WHERE reminder_id=?",
                                                       (family_job["id"],)).all()
        self.assertEqual({item[0] for item in family_notifications}, {"owner", "adult", "child"})

        _, pending, _ = publish({"memberIds": ["adult"]})
        self.announcements.write(self.engine, actor, "announcement.archive", pending["id"], {
            "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
        })
        with self.engine.connect() as con:
            self.assertEqual(con.exec_driver_sql("SELECT state FROM scheduled_reminders WHERE source_key=?",
                                                 (f"announcement:{pending['id']}",)).scalar_one(), "cancelled")

    def test_announcement_target_and_read_rows_stay_in_the_authenticated_household(self):
        owner = self.inventory_actor("owner")
        child = self.inventory_actor("child")
        foreign = self.inventory_actor("foreign")
        status, note, _ = self.announcements.write(self.engine, owner, "announcement.create", None, {
            "mutationId": str(uuid.uuid4()), "title": "Scoped audience", "details": "Owner household only.",
            "pinned": False, "expiresOn": "", "memberIds": [child["id"]],
        })
        self.assertEqual(status, 201)
        self.assertEqual([item["id"] for item in self.announcements.load(self.engine, owner)["items"]], [note["id"]])
        self.assertEqual(self.announcements.load(self.engine, foreign)["items"], [])
        with self.engine.connect() as con:
            target_scope = con.exec_driver_sql(
                "SELECT household_id FROM announcement_targets WHERE announcement_id=?", (note["id"],)
            ).all()
        self.assertEqual(target_scope, [(owner["household_id"],)])

        with self.assertRaises(self.announcements.DomainError):
            self.announcements.write(self.engine, foreign, "announcement.ack", note["id"], {
                "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
            })
        status, _, _ = self.announcements.write(self.engine, child, "announcement.ack", note["id"], {
            "mutationId": str(uuid.uuid4()), "expectedVersion": 1,
        })
        self.assertEqual(status, 200)
        with self.engine.connect() as con:
            read_scope = con.exec_driver_sql(
                "SELECT household_id FROM announcement_reads WHERE announcement_id=? AND member_id=?",
                (note["id"], child["id"]),
            ).all()
        self.assertEqual(read_scope, [(owner["household_id"],)])

    def test_inventory_expiration_uses_household_local_time_and_archive_cancels_job(self):
        with self.engine.begin() as con:
            con.exec_driver_sql("UPDATE households SET timezone='America/Chicago' WHERE id='home'")
        actor = self.inventory_actor()
        status, item, _ = self.inventory_write(actor, "inventory.create", None, {
            "title": "Milk", "location": "refrigerator", "quantity": "1", "unit": "carton",
            "threshold": "0", "expiresOn": "2027-04-30",
        })
        self.assertEqual(status, 201)
        with self.engine.connect() as con:
            reminder = con.exec_driver_sql("""SELECT id,due_at,state FROM scheduled_reminders
                WHERE household_id='home' AND category='inventory.expiration'""").mappings().one_or_none()
        self.assertIsNotNone(reminder, "inventory expiry should create a persistent reminder job")
        self.assertEqual(reminder["due_at"], "2027-04-30T14:00:00+00:00")
        self.inventory_write(actor, "inventory.archive", item["id"], {"expectedVersion": item["version"]})
        with self.engine.connect() as con:
            state = con.exec_driver_sql("SELECT state FROM scheduled_reminders WHERE id=?", (reminder["id"],)).scalar_one()
        self.assertEqual(state, "cancelled")

    def test_low_stock_transition_schedules_alert_for_active_non_display_members(self):
        actor = self.inventory_actor()
        _, item, _ = self.inventory_write(actor, "inventory.create", None, {
            "title": "Rice", "location": "pantry", "quantity": "2", "unit": "bags",
            "threshold": "1", "expiresOn": "",
        })
        self.assertFalse(self.notifications.load(self.engine, actor)["reminders"])
        _, low_item, _ = self.inventory_write(actor, "inventory.stock", item["id"], {
            "direction": "use", "amount": "1", "expectedVersion": item["version"],
        })
        self.assertTrue(low_item["low"])
        with self.engine.connect() as con:
            reminder = con.exec_driver_sql("""SELECT id,due_at,member_ids FROM scheduled_reminders
                WHERE household_id='home' AND category='inventory.low_stock' AND state='active'""").mappings().one_or_none()
        self.assertIsNotNone(reminder, "crossing the stock threshold should create a persistent alert")
        processed = self.notifications.process_due(self.engine, now=reminder["due_at"])
        self.assertEqual(processed["notificationsCreated"], 3)
        with self.engine.connect() as con:
            recipients = {row[0] for row in con.exec_driver_sql(
                "SELECT user_id FROM notifications WHERE reminder_id=?", (reminder["id"],)).all()}
        self.assertEqual(recipients, {"owner", "adult", "child"})

    def test_restock_cancels_low_stock_job_and_later_threshold_crossing_reactivates_it(self):
        actor = self.inventory_actor()
        _, item, _ = self.inventory_write(actor, "inventory.create", None, {
            "title": "Beans", "location": "pantry", "quantity": "2", "unit": "cans",
            "threshold": "1", "expiresOn": "",
        })
        _, low_item, _ = self.inventory_write(actor, "inventory.stock", item["id"], {
            "direction": "use", "amount": "1", "expectedVersion": item["version"],
        })
        with self.engine.connect() as con:
            reminder = con.exec_driver_sql("""SELECT id,state,version FROM scheduled_reminders
                WHERE household_id='home' AND category='inventory.low_stock'""").mappings().one()
        self.notifications.cancel_reminder(self.engine, actor, reminder["id"], {
            "mutationId": str(uuid.uuid4()), "expectedVersion": reminder["version"],
        })
        _, renamed_item, _ = self.inventory_write(actor, "inventory.update", item["id"], {
            "title": "Black beans", "location": "pantry", "quantity": "1", "unit": "cans",
            "threshold": "1", "expiresOn": "", "expectedVersion": low_item["version"],
        })
        with self.engine.connect() as con:
            self.assertEqual(con.exec_driver_sql("SELECT state FROM scheduled_reminders WHERE id=?",
                                                 (reminder["id"],)).scalar_one(), "cancelled")
        self.inventory_write(actor, "inventory.stock", item["id"], {
            "direction": "restock", "amount": "1", "expectedVersion": renamed_item["version"],
        })
        with self.engine.connect() as con:
            self.assertEqual(con.exec_driver_sql("SELECT state FROM scheduled_reminders WHERE id=?",
                                                 (reminder["id"],)).scalar_one(), "cancelled")
        _, stocked_item, _ = self.inventory_write(actor, "inventory.stock", item["id"], {
            "direction": "use", "amount": "1", "expectedVersion": renamed_item["version"] + 1,
        })
        self.assertTrue(stocked_item["low"])
        with self.engine.connect() as con:
            state = con.exec_driver_sql("SELECT state FROM scheduled_reminders WHERE id=?",
                                        (reminder["id"],)).scalar_one()
        self.assertEqual(state, "active")

    def test_inventory_low_alert_is_recovered_after_database_engine_restart(self):
        actor = self.inventory_actor()
        _, item, _ = self.inventory_write(actor, "inventory.create", None, {
            "title": "Oats", "location": "pantry", "quantity": "0", "unit": "bags",
            "threshold": "1", "expiresOn": "",
        })
        self.assertTrue(item["low"])
        with self.engine.connect() as con:
            due = con.exec_driver_sql("""SELECT due_at FROM scheduled_reminders
                WHERE household_id='home' AND category='inventory.low_stock' AND state='active'""").scalar_one()
        database.engine.cache_clear()
        reopened = database.engine(self.path)
        result = self.notifications.process_due(reopened, now=due)
        self.assertEqual(result["notificationsCreated"], 3)
        self.assertEqual(self.notifications.process_due(reopened, now=due)["processed"], 0)

    def reminder(self, suffix, **fields):
        return {"mutationId": f"123e4567-e89b-42d3-a456-{suffix:012d}", **fields}

    def test_global_due_worker_keeps_malformed_audiences_household_scoped(self):
        due = "2026-11-30T08:00:00+00:00"
        _, home = self.notifications.create_reminder(self.engine, self.actor("owner"), self.reminder(
            50, title="Home reminder", body="", category="routine", dueAt=due,
            memberIds=["owner"], recurrence="once"))
        _, foreign = self.notifications.create_reminder(self.engine, self.actor("foreign"), self.reminder(
            51, title="Foreign reminder", body="", category="routine", dueAt=due,
            memberIds=["foreign"], recurrence="once"))
        with self.engine.begin() as con:
            con.exec_driver_sql("UPDATE scheduled_reminders SET member_ids=? WHERE id=? AND household_id=?",
                                ('["owner","foreign"]', home["id"], "home"))

        result = self.notifications.process_due(self.engine, now="2026-11-30T09:00:00+00:00", limit=10)

        with self.engine.connect() as con:
            rows = con.exec_driver_sql("""SELECT household_id,user_id,reminder_id FROM notifications
                ORDER BY household_id,user_id,reminder_id""").all()
        self.assertEqual((result["processed"], result["notificationsCreated"]), (2, 2))
        self.assertEqual(rows, [("home", "owner", home["id"]), ("other", "foreign", foreign["id"])])
        self.assertEqual([row["title"] for row in self.notifications.load(self.engine, self.actor("owner"))["notifications"]],
                         ["Home reminder"])
        self.assertEqual([row["title"] for row in self.notifications.load(self.engine, self.actor("foreign"))["notifications"]],
                         ["Foreign reminder"])

    def test_due_reminder_recovers_after_restart_and_notification_is_private_and_idempotent(self):
        due = "2026-11-30T08:00:00+00:00"
        created = self.notifications.create_reminder(self.engine, self.actor(), self.reminder(
            1, title="School pickup", body="Meet at the north entrance", category="calendar",
            dueAt=due, memberIds=["owner", "adult"], recurrence="once"))
        replay = self.notifications.create_reminder(self.engine, self.actor(), self.reminder(
            1, title="School pickup", body="Meet at the north entrance", category="calendar",
            dueAt=due, memberIds=["owner", "adult"], recurrence="once"))
        self.assertEqual(created, replay)

        database.engine.cache_clear()
        reopened = database.engine(self.path)
        result = self.notifications.process_due(reopened, now="2026-11-30T09:00:00+00:00", limit=5)
        self.assertEqual(result["processed"], 1)
        self.assertEqual(self.notifications.process_due(
            reopened, now="2026-11-30T09:01:00+00:00", limit=5)["processed"], 0)

        owner_rows = self.notifications.load(reopened, self.actor("owner"))
        adult_rows = self.notifications.load(reopened, self.actor("adult"))
        child_rows = self.notifications.load(reopened, self.actor("child"))
        self.assertEqual(len(owner_rows["notifications"]), 1)
        self.assertEqual(len(adult_rows["notifications"]), 1)
        self.assertEqual(child_rows["notifications"], [])
        notification_id = owner_rows["notifications"][0]["id"]
        self.notifications.mark_read(reopened, self.actor("owner"), notification_id)
        self.assertEqual(self.notifications.load(reopened, self.actor("owner"))["notifications"][0]["readAt"] is not None, True)
        self.assertIsNone(self.notifications.load(reopened, self.actor("adult"))["notifications"][0]["readAt"])

    def test_member_preferences_defer_quiet_hours_and_support_opt_out(self):
        self.notifications.set_preferences(self.engine, self.actor("owner"), {
            "enabled": True, "quietStart": "22:00", "quietEnd": "07:00",
        })
        self.notifications.set_preferences(self.engine, self.actor("child"), {"enabled": False})
        self.notifications.create_reminder(self.engine, self.actor(), self.reminder(
            2, title="Water plants", body="", category="routine", dueAt="2026-11-30T23:00:00+00:00",
            memberIds=["owner", "child"]))
        self.notifications.process_due(self.engine, now="2026-11-30T23:05:00+00:00")
        self.assertEqual(self.notifications.load(self.engine, self.actor("child"))["notifications"], [])
        self.assertEqual(self.notifications.load(self.engine, self.actor("owner"), now="2026-11-30T23:05:00+00:00")["notifications"], [])
        self.assertEqual(self.notifications.load(self.engine, self.actor("owner"), now="2026-12-01T06:59:59+00:00")["notifications"], [])
        delivered = self.notifications.load(self.engine, self.actor("owner"), now="2026-12-01T07:00:00+00:00")["notifications"]
        self.assertEqual(len(delivered), 1)
        self.assertEqual(delivered[0]["availableAt"], "2026-12-01T07:00:00+00:00")

    def test_children_can_only_create_personal_low_risk_reminders(self):
        personal = self.notifications.create_reminder(self.engine, self.actor("child"), self.reminder(
            3, title="Read after dinner", body="", category="habit", dueAt="2026-12-01T18:00:00+00:00"))[1]
        self.assertEqual(personal["memberIds"], ["child"])
        with self.assertRaises(self.notifications.DomainError) as denied:
            self.notifications.create_reminder(self.engine, self.actor("child"), self.reminder(
                4, title="Inventory expiration", body="", category="inventory.expiration",
                dueAt="2026-12-01T18:00:00+00:00"))
        self.assertEqual(denied.exception.status, 403)
        with self.assertRaises(self.notifications.DomainError) as foreign:
            self.notifications.create_reminder(self.engine, self.actor(), self.reminder(
                5, title="Pickup", body="", category="calendar", dueAt="2026-12-01T18:00:00+00:00",
                memberIds=["foreign"]))
        self.assertEqual(foreign.exception.status, 404)

    def test_manual_reminder_update_changes_schedule_and_replays_idempotently(self):
        created = self.notifications.create_reminder(self.engine, self.actor(), self.reminder(
            30, title="Water the herbs", body="Use the side hose", category="routine",
            dueAt="2027-03-05T10:00:00+00:00", memberIds=["owner"]))[1]
        changes = self.reminder(31, expectedVersion=created["version"], title="Water seedlings",
            body="Use the greenhouse can", category="chore", dueAt="2027-03-06T09:30:00+00:00",
            memberIds=["adult", "owner"], recurrence="weekly", interval=2)

        updated = self.notifications.update_reminder(self.engine, self.actor(), created["id"], changes)

        self.assertEqual(updated["id"], created["id"])
        self.assertEqual(updated["title"], "Water seedlings")
        self.assertEqual(updated["body"], "Use the greenhouse can")
        self.assertEqual(updated["category"], "chore")
        self.assertEqual(updated["dueAt"], "2027-03-06T09:30:00+00:00")
        self.assertEqual(updated["recurrence"], "weekly")
        self.assertEqual(updated["interval"], 2)
        self.assertEqual(updated["memberIds"], ["adult", "owner"])
        self.assertTrue(updated["editable"], "manual reminders carry a user-visible editability flag")
        self.assertEqual(updated["version"], created["version"] + 1)
        self.assertEqual(updated["createdBy"], "owner")
        self.assertEqual(self.notifications.update_reminder(
            self.engine, self.actor(), created["id"], changes), updated)

        conflicting_replay = {**changes, "title": "Different content"}
        with self.assertRaises(self.notifications.DomainError) as conflict:
            self.notifications.update_reminder(self.engine, self.actor(), created["id"], conflicting_replay)
        self.assertEqual(conflict.exception.status, 409)

    def test_manual_reminder_update_rejects_stale_version_without_changing_row(self):
        created = self.notifications.create_reminder(self.engine, self.actor(), self.reminder(
            32, title="Put bins out", body="", category="routine",
            dueAt="2027-03-05T10:00:00+00:00", memberIds=["owner"]))[1]
        with self.assertRaises(self.notifications.DomainError) as stale:
            self.notifications.update_reminder(self.engine, self.actor(), created["id"], self.reminder(
                33, expectedVersion=created["version"] + 1, title="Move bins", body="", category="routine",
                dueAt="2027-03-06T10:00:00+00:00", memberIds=["owner"]))
        self.assertEqual(stale.exception.status, 409)
        with self.engine.connect() as con:
            title, version = con.exec_driver_sql(
                "SELECT title,version FROM scheduled_reminders WHERE id=?", (created["id"],)).one()
        self.assertEqual((title, version), ("Put bins out", created["version"]))

    def test_manual_reminder_update_requires_an_explicit_recipient_list(self):
        created = self.notifications.create_reminder(self.engine, self.actor(), self.reminder(
            43, title="Adult pickup", body="", category="calendar",
            dueAt="2027-03-05T10:00:00+00:00", memberIds=["owner"]))[1]
        for suffix, fields in ((44, {}), (45, {"memberIds": None})):
            with self.subTest(fields=fields):
                with self.assertRaises(self.notifications.DomainError) as invalid:
                    self.notifications.update_reminder(self.engine, self.actor(), created["id"], self.reminder(
                        suffix, expectedVersion=created["version"], title="Edited pickup", body="",
                        category="calendar", dueAt="2027-03-06T10:00:00+00:00", **fields))
                self.assertEqual(invalid.exception.status, 422)
        with self.engine.connect() as con:
            title, members, version = con.exec_driver_sql(
                "SELECT title,member_ids,version FROM scheduled_reminders WHERE id=?", (created["id"],)).one()
        self.assertEqual((title, members, version), ("Adult pickup", '["owner"]', created["version"]))

    def test_child_created_reminders_remain_personal_after_adult_edits(self):
        reminder = self.notifications.create_reminder(self.engine, self.actor("child"), self.reminder(
            46, title="Pack my bag", body="", category="routine",
            dueAt="2027-03-05T10:00:00+00:00"))[1]
        with self.assertRaises(self.notifications.DomainError) as retarget:
            self.notifications.update_reminder(self.engine, self.actor(), reminder["id"], self.reminder(
                47, expectedVersion=reminder["version"], title="Adult-only note", body="Private detail",
                category="calendar", dueAt="2027-03-06T10:00:00+00:00", memberIds=["owner"]))
        self.assertEqual(retarget.exception.status, 403)
        parent_edit = self.notifications.update_reminder(self.engine, self.actor(), reminder["id"], self.reminder(
            56, expectedVersion=reminder["version"], title="Pack my bag before bed", body="",
            category="routine", dueAt="2027-03-07T10:00:00+00:00", memberIds=["child"]))
        self.assertEqual(parent_edit["memberIds"], ["child"])
        self.assertEqual(parent_edit["title"], "Pack my bag before bed")

        with self.engine.begin() as con:
            con.exec_driver_sql("UPDATE scheduled_reminders SET member_ids='[\"owner\"]' WHERE id=?",
                                (reminder["id"],))
        self.assertNotIn(reminder["id"], {item["id"] for item in
            self.notifications.load(self.engine, self.actor("child"))["reminders"]})
        with self.assertRaises(self.notifications.DomainError) as reclaim:
            self.notifications.update_reminder(self.engine, self.actor("child"), reminder["id"], self.reminder(
                57, expectedVersion=parent_edit["version"], title="Make it personal again", body="",
                category="routine", dueAt="2027-03-08T10:00:00+00:00", memberIds=["child"]))
        self.assertEqual(reclaim.exception.status, 404)

    def test_manual_reminder_update_replay_survives_delivery_or_cancellation(self):
        for suffix, state in ((48, "complete"), (51, "cancelled")):
            with self.subTest(state=state):
                reminder = self.notifications.create_reminder(self.engine, self.actor(), self.reminder(
                    suffix, title="Call the school", body="", category="routine",
                    dueAt="2027-03-05T10:00:00+00:00", memberIds=["owner"]))[1]
                request = self.reminder(suffix + 1, expectedVersion=reminder["version"],
                    title="Call the office", body="", category="routine",
                    dueAt="2027-03-06T10:00:00+00:00", memberIds=["owner"])
                saved = self.notifications.update_reminder(self.engine, self.actor(), reminder["id"], request)
                with self.engine.begin() as con:
                    con.exec_driver_sql("UPDATE scheduled_reminders SET state=? WHERE id=?", (state, reminder["id"]))
                replay = self.notifications.update_reminder(self.engine, self.actor(), reminder["id"], request)
                self.assertEqual(replay["title"], saved["title"])
                self.assertEqual(replay["state"], state)

    def test_manual_reminder_update_rejects_disabled_and_display_recipients(self):
        created = self.notifications.create_reminder(self.engine, self.actor(), self.reminder(
            53, title="Private pickup", body="", category="calendar",
            dueAt="2027-03-05T10:00:00+00:00", memberIds=["owner"]))[1]
        with self.engine.begin() as con:
            con.exec_driver_sql("UPDATE users SET disabled_at='2026-01-01T00:00:00+00:00' WHERE id='sibling'")
        for suffix, member in ((54, "display"), (55, "sibling")):
            with self.subTest(member=member):
                with self.assertRaises(self.notifications.DomainError) as denied:
                    self.notifications.update_reminder(self.engine, self.actor(), created["id"], self.reminder(
                        suffix, expectedVersion=created["version"], title="Not shared", body="",
                        category="calendar", dueAt="2027-03-06T10:00:00+00:00", memberIds=[member]))
                self.assertEqual(denied.exception.status, 404)
        with self.engine.connect() as con:
            title, members, version = con.exec_driver_sql(
                "SELECT title,member_ids,version FROM scheduled_reminders WHERE id=?", (created["id"],)).one()
        self.assertEqual((title, members, version), ("Private pickup", '["owner"]', created["version"]))

    def test_manual_reminder_update_enforces_personal_adult_and_source_scope(self):
        child_reminder = self.notifications.create_reminder(self.engine, self.actor("child"), self.reminder(
            34, title="Pack my bag", body="", category="routine",
            dueAt="2027-03-05T10:00:00+00:00"))[1]
        child_update = self.notifications.update_reminder(self.engine, self.actor("child"), child_reminder["id"],
            self.reminder(35, expectedVersion=child_reminder["version"], title="Pack my lunch", body="",
                category="routine", dueAt="2027-03-06T10:00:00+00:00", memberIds=["child"]))
        self.assertEqual(child_update["memberIds"], ["child"])

        adult_reminder = self.notifications.create_reminder(self.engine, self.actor("adult"), self.reminder(
            36, title="Take out bins", body="", category="chore",
            dueAt="2027-03-05T10:00:00+00:00", memberIds=["adult"]))[1]
        denied_updates = [
            ("child", adult_reminder["id"], self.reminder(37, expectedVersion=1, title="Changed", body="",
                category="routine", dueAt="2027-03-06T10:00:00+00:00", memberIds=["child"])),
            ("child", child_reminder["id"], self.reminder(38, expectedVersion=child_update["version"], title="Retarget",
                body="", category="habit", dueAt="2027-03-07T10:00:00+00:00", memberIds=["adult"])),
            ("display", adult_reminder["id"], self.reminder(39, expectedVersion=1, title="No edit", body="",
                category="routine", dueAt="2027-03-06T10:00:00+00:00", memberIds=["display"])),
            ("foreign", child_reminder["id"], self.reminder(40, expectedVersion=1, title="Foreign edit", body="",
                category="routine", dueAt="2027-03-06T10:00:00+00:00", memberIds=["foreign"])),
            ("owner", adult_reminder["id"], self.reminder(41, expectedVersion=1, title="Foreign target", body="",
                category="routine", dueAt="2027-03-06T10:00:00+00:00", memberIds=["foreign"])),
        ]
        for member, reminder_id, data in denied_updates:
            with self.subTest(member=member, reminder_id=reminder_id):
                with self.assertRaises(self.notifications.DomainError) as denied:
                    self.notifications.update_reminder(self.engine, self.actor(member), reminder_id, data)
                self.assertIn(denied.exception.status, (403, 404))

        with self.engine.begin() as con:
            self.notifications.sync_source_reminder(con, self.actor(), key="test.generated:calendar",
                category="calendar", signature="event-v1", title="Calendar event", body="",
                due_at="2027-03-05T10:00:00+00:00", recipient_ids=["owner"])
        with self.engine.connect() as con:
            generated = con.exec_driver_sql(
                "SELECT id,version FROM scheduled_reminders WHERE source_key='test.generated:calendar'").mappings().one()
        generated_view = next(item for item in self.notifications.load(self.engine, self.actor())["reminders"]
                              if item["id"] == generated["id"])
        self.assertFalse(generated_view["editable"], "source-linked reminders are not editable from this screen")
        with self.assertRaises(self.notifications.DomainError) as source_linked:
            self.notifications.update_reminder(self.engine, self.actor(), generated["id"], self.reminder(
                42, expectedVersion=generated["version"], title="Changed source", body="", category="calendar",
                dueAt="2027-03-06T10:00:00+00:00", memberIds=["owner"]))
        self.assertEqual(source_linked.exception.status, 409)

    def test_recurring_job_advances_from_due_time_and_deduplicates_occurrences(self):
        self.notifications.create_reminder(self.engine, self.actor(), self.reminder(
            6, title="Refill water filter", body="", category="maintenance",
            dueAt="2026-11-28T09:00:00+00:00", memberIds=["owner"], recurrence="weekly"))
        first = self.notifications.process_due(self.engine, now="2026-11-30T10:00:00+00:00")
        second = self.notifications.process_due(self.engine, now="2026-11-30T10:01:00+00:00")
        self.assertEqual(first["processed"], 1)
        self.assertEqual(second["processed"], 0)
        loaded = self.notifications.load(self.engine, self.actor())
        self.assertEqual(len(loaded["notifications"]), 1)
        self.assertEqual(loaded["reminders"][0]["dueAt"], "2026-12-05T09:00:00+00:00")

    def test_job_batch_is_bounded_and_display_cannot_create_reminders(self):
        for index in range(3):
            self.notifications.create_reminder(self.engine, self.actor(), self.reminder(
                10 + index, title=f"Reminder {index}", body="", category="announcement",
                dueAt="2026-11-30T08:00:00+00:00", memberIds=["owner"]))
        self.assertEqual(self.notifications.process_due(
            self.engine, now="2026-11-30T09:00:00+00:00", limit=2)["processed"], 2)
        with self.assertRaises(self.notifications.DomainError) as denied:
            self.notifications.create_reminder(self.engine, self.actor("display"), self.reminder(
                20, title="No", body="", category="calendar", dueAt="2026-12-01T08:00:00+00:00"))
        self.assertEqual(denied.exception.status, 403)

    def test_delivery_failures_retry_with_a_bound_and_leave_no_partial_notifications(self):
        reminder = self.notifications.create_reminder(self.engine, self.actor(), self.reminder(
            21, title="Test bounded retry", body="", category="calendar",
            dueAt="2026-11-30T08:00:00+00:00", memberIds=["owner"]))[1]
        with self.engine.begin() as con:
            con.exec_driver_sql("UPDATE scheduled_reminders SET member_ids='not-json' WHERE id=?", (reminder["id"],))
        for minutes in range(6):
            now = f"2026-11-30T09:{minutes * 10:02d}:00+00:00"
            self.notifications.process_due(self.engine, now=now, limit=1)
        with self.engine.connect() as con:
            record = con.exec_driver_sql("SELECT state,attempts FROM scheduled_reminders WHERE id=?",
                                         (reminder["id"],)).mappings().one()
            self.assertEqual((record["state"], record["attempts"]), ("dead", 5))
            self.assertEqual(con.exec_driver_sql("SELECT count(*) FROM notifications WHERE reminder_id=?",
                                                 (reminder["id"],)).fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
