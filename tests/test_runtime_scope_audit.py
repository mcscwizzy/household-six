"""Unit tests for the broad-query SQL execution audit helpers."""
import unittest

from scripts.audit_runtime_scopes import normalize_sql, statement_matches


class RuntimeScopeAuditHelpersTest(unittest.TestCase):
    def test_normalize_sql_matches_named_and_driver_placeholders(self):
        expected = "SELECT id FROM sessions WHERE user_id=:member AND household_id=:household"
        executed = " select  id\nFROM sessions WHERE user_id = ? AND household_id = ? "
        self.assertEqual(normalize_sql(expected), normalize_sql(executed))

    def test_statement_match_requires_the_full_household_predicate(self):
        expected = "SELECT id FROM sessions WHERE user_id=:member AND household_id=:household"
        self.assertTrue(statement_matches(expected, "SELECT id FROM sessions WHERE user_id=? AND household_id=?"))
        self.assertFalse(statement_matches(expected, "SELECT id FROM sessions WHERE user_id=?"))


if __name__ == "__main__":
    unittest.main()
