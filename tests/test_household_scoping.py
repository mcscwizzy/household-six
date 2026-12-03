"""Static guard for ID-based reminder and invitation SQL scoping."""
import ast
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]


def sql_literals(path):
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    return [node.value for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)]


class HouseholdScopingTest(unittest.TestCase):
    def test_id_based_scheduled_reminder_reads_and_writes_include_household(self):
        statements = [sql for sql in sql_literals("app/notifications.py")
                      if re.search(r"\b(?:SELECT\b.*\bFROM\s+scheduled_reminders|UPDATE\s+scheduled_reminders)\b",
                                   sql, re.IGNORECASE | re.DOTALL)
                      and re.search(r"\bWHERE\s+id\s*=", sql, re.IGNORECASE)]

        self.assertTrue(statements, "expected ID-based scheduled reminder statements")
        for sql in statements:
            with self.subTest(sql=sql.splitlines()[0].strip()):
                self.assertRegex(sql, r"WHERE\s+id\s*=\s*:[\w]+\s+AND\s+household_id\s*=\s*:[\w]+")

    def test_invitation_consumption_write_includes_household(self):
        statements = [sql for sql in sql_literals("app/accounts.py")
                      if re.search(r"\bUPDATE\s+household_invitations\b", sql, re.IGNORECASE)
                      and re.search(r"\bWHERE\s+id\s*=", sql, re.IGNORECASE)]

        self.assertTrue(statements, "expected invitation consumption update")
        for sql in statements:
            with self.subTest(sql=sql.strip()):
                self.assertRegex(sql, r"WHERE\s+id\s*=\s*:[\w]+\s+AND\s+household_id\s*=\s*:[\w]+")


if __name__ == "__main__":
    unittest.main()
