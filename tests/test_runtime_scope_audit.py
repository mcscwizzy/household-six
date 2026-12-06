"""Unit tests for the broad-query SQL execution audit helpers."""
from pathlib import Path
import tempfile
import unittest

from app import database
from scripts.audit_runtime_scopes import normalize_sql, statement_matches, trace_legacy_connections


class RuntimeScopeAuditHelpersTest(unittest.TestCase):
    def test_normalize_sql_matches_named_and_driver_placeholders(self):
        expected = "SELECT id FROM sessions WHERE user_id=:member AND household_id=:household"
        executed = " select  id\nFROM sessions WHERE user_id = ? AND household_id = ? "
        self.assertEqual(normalize_sql(expected), normalize_sql(executed))

    def test_statement_match_requires_the_full_household_predicate(self):
        expected = "SELECT id FROM sessions WHERE user_id=:member AND household_id=:household"
        self.assertTrue(statement_matches(expected, "SELECT id FROM sessions WHERE user_id=? AND household_id=?"))
        self.assertFalse(statement_matches(expected, "SELECT id FROM sessions WHERE user_id=?"))

    def test_legacy_connection_trace_records_sql_without_bound_values(self):
        captured = []
        with tempfile.TemporaryDirectory(prefix="household-six-query-trace-") as temp:
            path = Path(temp) / "trace.sqlite3"
            with trace_legacy_connections(captured.append):
                with database.LegacyConnection(path) as connection:
                    connection.execute("SELECT ? AS value", ("private fixture",)).fetchone()
        self.assertEqual(captured, ["SELECT ? AS value"])


if __name__ == "__main__":
    unittest.main()
