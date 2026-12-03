"""Static guard for ID-based reminder and invitation SQL scoping."""
import ast
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]


def sql_text(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(value.value if isinstance(value, ast.Constant) and isinstance(value.value, str)
                       else " " for value in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return sql_text(node.left) + sql_text(node.right)
    return ""


def sql_calls(path):
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or len(node.args) < 2:
            continue
        function = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", None)
        if function not in {"row", "statement"}:
            continue
        query = node.args[1]
        sql = sql_text(query)
        if not sql:
            continue
        yield node, sql


def bound_household_expression(call):
    values = [keyword.value for keyword in call.keywords if keyword.arg == "household"]
    if len(values) != 1:
        return None
    return ast.unparse(values[0]).replace("'", '"')


def _where_column_bindings(sql, column):
    where = re.search(r"\bWHERE\b(.*)", sql, re.IGNORECASE | re.DOTALL)
    if not where:
        return []
    bindings = []
    for condition in re.split(r"\bAND\b", where.group(1), flags=re.IGNORECASE):
        match = re.fullmatch(
            rf"\s*(?:(?P<alias>[A-Za-z_]\w*)\s*\.\s*)?{column}\s*=\s*:[A-Za-z_]\w*\s*",
            condition,
            re.IGNORECASE,
        )
        if match:
            bindings.append(match.group("alias"))
    return bindings


def _has_household_scoped_id(sql):
    id_aliases = _where_column_bindings(sql, "id")
    household_aliases = _where_column_bindings(sql, "household_id")
    return any(id_alias == household_alias
               for id_alias in id_aliases for household_alias in household_aliases)


def _session_query_is_household_scoped(sql):
    expression = re.compile(
        r"\bEXISTS\s*\(\s*SELECT\s+1\s+FROM\s+users\s+u\s+WHERE\s+"
        r"u\.id\s*=\s*sessions\.user_id\s+AND\s+u\.household_id\s*=\s*:[\w]+",
        re.IGNORECASE | re.DOTALL,
    )
    joined = re.compile(
        r"\bJOIN\s+users\s+u\s+ON\s+u\.id\s*=\s*s\.user_id\b.*?"
        r"\bu\.household_id\s*=\s*:[\w]+",
        re.IGNORECASE | re.DOTALL,
    )
    return bool(expression.search(sql) or joined.search(sql))


class HouseholdScopingTest(unittest.TestCase):
    def test_guard_recognizes_qualified_id_and_household_predicates(self):
        self.assertTrue(_has_household_scoped_id(
            "UPDATE scheduled_reminders r SET state='cancelled' "
            "WHERE r.id=:id AND r.household_id=:household AND r.state='active'"
        ))
        self.assertFalse(_has_household_scoped_id(
            "UPDATE scheduled_reminders r SET state='cancelled' "
            "WHERE r.id=:id AND household_id=:household"
        ))

    def test_id_based_scheduled_reminder_reads_and_writes_include_household(self):
        statements = [(call, sql) for call, sql in sql_calls("app/notifications.py")
                      if re.search(r"\b(?:SELECT\b.*\bFROM\s+scheduled_reminders|UPDATE\s+scheduled_reminders)\b",
                                   sql, re.IGNORECASE | re.DOTALL)
                      and _where_column_bindings(sql, "id")]

        self.assertTrue(statements, "expected ID-based scheduled reminder statements")
        for call, sql in statements:
            with self.subTest(sql=sql.splitlines()[0].strip()):
                self.assertTrue(_has_household_scoped_id(sql), sql)
                self.assertIn(bound_household_expression(call), {
                    "household", 'actor["household_id"]', 'job["household_id"]',
                })

    def test_invitation_consumption_write_includes_household(self):
        statements = [(call, sql) for call, sql in sql_calls("app/accounts.py")
                      if re.search(r"\bUPDATE\s+household_invitations\b", sql, re.IGNORECASE)
                      and _where_column_bindings(sql, "id")]

        self.assertTrue(statements, "expected invitation consumption update")
        for call, sql in statements:
            with self.subTest(sql=sql.strip()):
                self.assertTrue(_has_household_scoped_id(sql), sql)
                self.assertIn(bound_household_expression(call), {
                    'actor["household_id"]', 'invitation["household_id"]',
                })

    def test_allowance_run_lookup_uses_schedule_household(self):
        statements = [(call, sql) for call, sql in sql_calls("app/allowance.py")
                      if re.search(r"\bSELECT\b.*\bFROM\s+allowance_schedule_runs\b", sql,
                                   re.IGNORECASE | re.DOTALL)]

        self.assertTrue(statements, "expected allowance schedule run lookup")
        for call, sql in statements:
            with self.subTest(sql=sql.strip()):
                self.assertRegex(sql, r"\bhousehold_id\s*=\s*:[A-Za-z_]\w*")
                self.assertEqual(bound_household_expression(call), 'schedule["household_id"]')

    def test_calendar_subscription_record_lookup_requires_household(self):
        statements = [(call, sql) for call, sql in sql_calls("app/calendar_subscriptions.py")
                      if re.search(r"\bSELECT\b.*\bFROM\s+calendar_subscriptions\b", sql,
                                   re.IGNORECASE | re.DOTALL)
                      and "calendar_name" in sql
                      and re.search(r"\bs\.id\s*=", sql, re.IGNORECASE)]

        self.assertTrue(statements, "expected subscription record lookup")
        for call, sql in statements:
            with self.subTest(sql=sql.strip()):
                self.assertTrue(_has_household_scoped_id(sql), sql)
                self.assertEqual(bound_household_expression(call), "household")

    def test_member_session_reads_and_deletes_are_household_scoped(self):
        statements = [(call, sql) for call, sql in sql_calls("app/accounts.py")
                      if re.search(r"\b(?:SELECT\b.*\bFROM\s+sessions\b|DELETE\s+FROM\s+sessions\b|UPDATE\s+sessions\b)",
                                   sql, re.IGNORECASE | re.DOTALL)]

        self.assertEqual(len(statements), 8, "expected the scoped session-management reads, updates and deletes")
        for call, sql in statements:
            with self.subTest(sql=sql.strip()):
                self.assertTrue(_session_query_is_household_scoped(sql), sql)
                self.assertEqual(bound_household_expression(call), 'actor["household_id"]')


if __name__ == "__main__":
    unittest.main()
