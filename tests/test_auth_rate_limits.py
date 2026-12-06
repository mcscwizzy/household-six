"""Durable authentication throttling regression tests."""
import importlib
import importlib.util
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import database


class AuthRateLimitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.limits_spec = importlib.util.find_spec("app.auth_limits")

    def setUp(self):
        self.assertIsNotNone(self.limits_spec, "persistent auth rate limits are not implemented")
        self.limits = importlib.import_module("app.auth_limits")
        self.temp = tempfile.TemporaryDirectory(prefix="household-six-auth-limits-")
        self.path = Path(self.temp.name) / "household.sqlite3"
        database.migrate(self.path)

    def tearDown(self):
        database.engine.cache_clear()
        self.temp.cleanup()

    def test_username_block_survives_reopening_database_and_stores_only_hash(self):
        username_key = "user:family-parent"
        self.limits.record_failures(self.path, [(username_key, 8)] * 8)

        database.engine.cache_clear()
        self.assertTrue(self.limits.rate_limited(self.path, username_key))
        with database.engine(self.path).connect() as con:
            rows = con.exec_driver_sql("SELECT bucket_hash, failure_count FROM auth_rate_limits").all()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][1], 8)
        self.assertEqual(len(rows[0][0]), 64)
        self.assertNotEqual(rows[0][0], username_key)

    def test_clearing_successful_username_does_not_clear_address_block(self):
        address_key = "ip:192.0.2.40"
        username_key = "user:family-parent"
        self.limits.record_failures(self.path, [(address_key, 24)] * 24)
        self.limits.record_failures(self.path, [(username_key, 8)] * 8)

        self.limits.clear(self.path, username_key)

        self.assertFalse(self.limits.rate_limited(self.path, username_key))
        self.assertTrue(self.limits.rate_limited(self.path, address_key))

    def test_invitation_bucket_expires_and_starts_a_fresh_window(self):
        code_key = "invitation-code:" + hashlib.sha256(b"unused-invite-code").hexdigest()
        with patch("app.auth_limits.time.time", return_value=1_700_000_000):
            self.limits.record_failures(self.path, [(code_key, 5)] * 5)
            self.assertTrue(self.limits.rate_limited(self.path, code_key))
        with patch("app.auth_limits.time.time", return_value=1_700_000_600):
            self.assertFalse(self.limits.rate_limited(self.path, code_key))
            self.limits.record_failures(self.path, [(code_key, 5)])
            self.assertFalse(self.limits.rate_limited(self.path, code_key))

        with database.engine(self.path).connect() as con:
            row = con.exec_driver_sql("SELECT failure_count FROM auth_rate_limits").one()
        self.assertEqual(row[0], 1)

    def test_full_store_rejects_unseen_key_without_evicting_known_counter(self):
        with patch.object(self.limits, "MAX_BUCKETS", 2):
            self.limits.record_failures(self.path, [("ip:192.0.2.1", 24)])
            self.limits.record_failures(self.path, [("ip:192.0.2.2", 24)])

            self.assertTrue(self.limits.rate_limited(self.path, "user:new-member"))
            self.limits.record_failures(self.path, [("user:new-member", 8)])
            self.assertFalse(self.limits.rate_limited(self.path, "ip:192.0.2.1"))

        with database.engine(self.path).connect() as con:
            count = con.exec_driver_sql("SELECT COUNT(*) FROM auth_rate_limits").scalar_one()
        self.assertEqual(count, 2)

    def test_invalid_threshold_from_one_shot_iterable_is_rejected(self):
        attempts = (("user:family-parent", 0) for _ in range(1))
        with self.assertRaises(ValueError):
            self.limits.record_failures(self.path, attempts)

        with database.engine(self.path).connect() as con:
            count = con.exec_driver_sql("SELECT COUNT(*) FROM auth_rate_limits").scalar_one()
        self.assertEqual(count, 0)
