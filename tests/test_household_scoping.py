"""Static guard for ID-based reminder and invitation SQL scoping."""
import ast
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]


def sql_calls(path):
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or len(node.args) < 2:
            continue
        function = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", None)
        if function not in {"row", "statement"}:
            continue
        query = node.args[1]
        if isinstance(query, ast.Constant) and isinstance(query.value, str):
            sql = query.value
        elif isinstance(query, ast.JoinedStr):
            sql = "".join(value.value if isinstance(value, ast.Constant) and isinstance(value.value, str)
                          else " " for value in query.values)
        else:
            continue
        yield node, sql


def bound_household_expression(call):
    values = [keyword.value for keyword in call.keywords if keyword.arg == "household"]
    if len(values) != 1:
        return None
    return ast.unparse(values[0]).replace("'", '"')


class HouseholdScopingTest(unittest.TestCase):
    def test_id_based_scheduled_reminder_reads_and_writes_include_household(self):
        statements = [(call, sql) for call, sql in sql_calls("app/notifications.py")
                      if re.search(r"\b(?:SELECT\b.*\bFROM\s+scheduled_reminders|UPDATE\s+scheduled_reminders)\b",
                                   sql, re.IGNORECASE | re.DOTALL)
                      and re.search(r"\bWHERE\s+id\s*=", sql, re.IGNORECASE)]

        self.assertTrue(statements, "expected ID-based scheduled reminder statements")
        for call, sql in statements:
            with self.subTest(sql=sql.splitlines()[0].strip()):
                self.assertRegex(sql, r"WHERE\s+id\s*=\s*:[\w]+\s+AND\s+household_id\s*=\s*:[\w]+")
                self.assertIn(bound_household_expression(call), {
                    "household", 'actor["household_id"]', 'job["household_id"]',
                })

    def test_invitation_consumption_write_includes_household(self):
        statements = [(call, sql) for call, sql in sql_calls("app/accounts.py")
                      if re.search(r"\bUPDATE\s+household_invitations\b", sql, re.IGNORECASE)
                      and re.search(r"\bWHERE\s+id\s*=", sql, re.IGNORECASE)]

        self.assertTrue(statements, "expected invitation consumption update")
        for call, sql in statements:
            with self.subTest(sql=sql.strip()):
                self.assertRegex(sql, r"WHERE\s+id\s*=\s*:[\w]+\s+AND\s+household_id\s*=\s*:[\w]+")
                self.assertIn(bound_household_expression(call), {
                    'actor["household_id"]', 'invitation["household_id"]',
                })


if __name__ == "__main__":
    unittest.main()
