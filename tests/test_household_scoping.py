"""Static guards for household predicates and literal tenant-query inventory."""
import ast
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest

from app.database import migrate


ROOT = Path(__file__).resolve().parents[1]

# Reviewed exceptions to a literal household predicate: unauthenticated lookups by
# globally unique account/invitation identifiers; single-process scheduler/assistant
# queue admission, recovery and due-job sweeps; session-token lookup joined to its
# owner; and an opaque document storage-key collision check. The photos.load query is
# assembled dynamically; service and live HTTP regressions verify its household scope.
REVIEWED_QUERIES_WITHOUT_EXPLICIT_HOUSEHOLD_FILTER = {
    ("app/accounts.py", "SELECT 1 FROM users WHERE username=:username COLLATE NOCASE"),
    ("app/server.py", "SELECT id,password_hash,disabled_at,managed_profile FROM users WHERE username=? COLLATE NOCASE LIMIT 1"),
    ("app/server.py", "SELECT u.*,h.name household_name,h.timezone FROM users u JOIN households h ON h.id=u.household_id WHERE u.id=?"),
    ("app/server.py", "SELECT s.id_hash,s.device_id,s.csrf_hash,s.parent_user_id,u.id,u.household_id,u.username, u.display_name,u.role,u.color,u.avatar_key,u.managed_profile, h.name household_name,h.timezone FROM sessions s JOIN users u ON u.id=s.user_id JOIN households h ON h.id=u.household_id WHERE s.id_hash=? AND s.expires_at>? AND u.disabled_at IS NULL"),
    ("app/accounts.py", "SELECT id,household_id,created_by,role FROM household_invitations WHERE code_hash=:code AND consumed_at IS NULL AND revoked_at IS NULL AND expires_at>:now"),
    ("app/assistant.py", "DELETE FROM assistant_jobs WHERE expires_at<=CURRENT_TIMESTAMP"),
    ("app/assistant.py", "SELECT COUNT(*) AS count FROM assistant_jobs WHERE state IN ('queued','running')"),
    ("app/assistant.py", "UPDATE assistant_jobs SET state=CASE WHEN attempts<2 THEN 'queued' ELSE 'failed' END, payload=CASE WHEN attempts<2 THEN payload ELSE NULL END,version=version+1 WHERE state='running'"),
    ("app/calendar_subscriptions.py", "SELECT id,household_id FROM calendar_subscriptions WHERE archived_at IS NULL AND next_sync_at<=:now ORDER BY next_sync_at,id LIMIT :limit"),
    ("app/notifications.py", "SELECT r.*,h.timezone household_timezone FROM scheduled_reminders r JOIN households h ON h.id=r.household_id WHERE r.state='active' AND COALESCE(r.retry_at,r.due_at)<=:now ORDER BY COALESCE(r.retry_at,r.due_at),r.id LIMIT :limit"),
    ("app/budget.py", "SELECT b.*,b.created_by actor_id,h.timezone FROM budget_bills b JOIN households h ON h.id=b.household_id WHERE b.active=1 ORDER BY b.household_id,b.id"),
    ("app/devotional.py", "SELECT p.*,h.timezone FROM reading_plans p JOIN households h ON h.id=p.household_id WHERE p.archived_at IS NULL AND p.reminder_time IS NOT NULL ORDER BY p.household_id,p.id"),
    ("app/devotional.py", "SELECT r.source_key,r.household_id,r.created_by,h.timezone FROM scheduled_reminders r JOIN households h ON h.id=r.household_id WHERE r.source_key LIKE 'devotional.plan:%'"),
    ("app/private_mcp.py", "SELECT id,household_id,role FROM users WHERE username=:name COLLATE NOCASE AND disabled_at IS NULL"),
    ("app/documents.py", "SELECT 1 FROM documents WHERE storage_key=:key"),
    # photos.load builds this statement after adding household_id=:household to conditions.
    ("app/photos.py", "SELECT * FROM photos WHERE ORDER BY created_at DESC,id LIMIT 500"),
}

# Local SQL variables/builders are not fully resolved yet. Keep every helper call
# using one explicit so a new dynamic query path cannot bypass the static inventory.
REVIEWED_DYNAMIC_QUERY_CALL_SITES = {
    ("app/budget.py", "_bill", "query"),
    ("app/budget.py", "_goal", "query"),
    ("app/budget.py", "_target", "query"),
    ("app/budget.py", "_income", "query"),
    ("app/budget.py", "_expense", "query"),
    ("app/budget.py", "search_archives", "query_sql"),
    ("app/devotional.py", "_get_prayer", "query"),
    ("app/documents.py", "_visible_record", "query"),
    ("app/documents.py", "_target_exists", "queries[target_type]"),
    ("app/documents.py", "_attachments", "queries[link['type']]"),
    ("app/documents.py", "load", "sql"),
    ("app/emergency.py", "_get", "query"),
    ("app/photos.py", "_record", "query"),
    ("app/property_care.py", "_history_page", "query"),
    ("app/shopping.py", "find_item", "items('id=:id')"),
}


def has_household_predicate(sql):
    parameterized = re.search(
        r"\b(?:WHERE|AND|ON)\b[^;]*?\b(?:[A-Za-z_]\w*\s*\.\s*)?household_id\s*=\s*(?::[A-Za-z_]\w*|\?)",
        sql, re.IGNORECASE | re.DOTALL,
    )
    related_households = re.search(
        r"\b(?:WHERE|AND|ON)\b[^;]*?\b(?:[A-Za-z_]\w*\s*\.\s*)?household_id\s*=\s*[A-Za-z_]\w*\s*\.\s*household_id\b",
        sql, re.IGNORECASE | re.DOTALL,
    )
    household_root = re.search(
        r"\b(?:FROM|JOIN)\s+households\s+([A-Za-z_]\w*)\b.*?\bWHERE\b[^;]*?\b\1\.id\s*=\s*(?::[A-Za-z_]\w*|\?)",
        sql, re.IGNORECASE | re.DOTALL,
    )
    return bool(parameterized or related_households or household_root)


def literal_unscoped_tenant_queries():
    with tempfile.TemporaryDirectory(prefix="household-six-scope-audit-") as directory:
        database_path = Path(directory) / "schema.sqlite3"
        migrate(database_path)
        with sqlite3.connect(database_path) as connection:
            tenant_tables = set()
            for (table,) in connection.execute("SELECT name FROM sqlite_master WHERE type='table'"):
                columns = {column[1] for column in connection.execute(f'PRAGMA table_info("{table}")')}
                if "household_id" in columns:
                    tenant_tables.add(table.lower())

    table_reference = re.compile(r"\b(?:FROM|JOIN|UPDATE)\s+[\"`]?([A-Za-z_]\w*)", re.IGNORECASE)
    unscoped = set()
    for source in sorted((ROOT / "app").rglob("*.py")):
        if "db_migrations" in source.parts:
            continue
        tree = ast.parse(source.read_text(encoding="utf-8"))
        constants = module_sql_constants(tree)
        for call in ast.walk(tree):
            if not isinstance(call, ast.Call):
                continue
            function = call.func.id if isinstance(call.func, ast.Name) else getattr(call.func, "attr", None)
            if function in {"row", "statement"} and len(call.args) >= 2:
                query_node = call.args[1]
            elif function in {"execute", "exec_driver_sql"} and call.args:
                query_node = call.args[0]
            else:
                continue
            sql = sql_text(query_node, constants)
            if not re.match(r"\s*(?:SELECT|UPDATE|DELETE)\b", sql, re.IGNORECASE):
                continue
            referenced_tables = {match.group(1).lower() for match in table_reference.finditer(sql)}
            if referenced_tables & tenant_tables and not has_household_predicate(sql):
                normalized = " ".join(sql.split())
                unscoped.add((str(source.relative_to(ROOT)), normalized))
    return unscoped


def unresolved_dynamic_query_call_sites():
    unresolved = set()
    for source in sorted((ROOT / "app").rglob("*.py")):
        if "db_migrations" in source.parts or source.name in {"database.py", "mutations.py"}:
            continue
        tree = ast.parse(source.read_text(encoding="utf-8"))
        constants = module_sql_constants(tree)
        parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
        for call in ast.walk(tree):
            if not isinstance(call, ast.Call):
                continue
            function = call.func.id if isinstance(call.func, ast.Name) else getattr(call.func, "attr", None)
            if function in {"row", "statement"} and len(call.args) >= 2:
                query_node = call.args[1]
            elif function in {"execute", "exec_driver_sql"} and call.args:
                query_node = call.args[0]
            else:
                continue
            if sql_text(query_node, constants):
                continue
            parent = call
            scope = "module"
            while parent in parents:
                parent = parents[parent]
                if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    scope = parent.name
                    break
            unresolved.add((str(source.relative_to(ROOT)), scope, ast.unparse(query_node)))
    return unresolved


def sql_text(node, constants=None):
    constants = constants or {}
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return constants.get(node.id, "")
    if isinstance(node, ast.JoinedStr):
        return "".join(value.value if isinstance(value, ast.Constant) and isinstance(value.value, str)
                       else " " for value in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return sql_text(node.left, constants) + sql_text(node.right, constants)
    return ""


def module_sql_constants(tree):
    constants = {}
    for node in tree.body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        value = sql_text(node.value, constants)
        if not value:
            continue
        for target in targets:
            if isinstance(target, ast.Name):
                constants[target.id] = value
    return constants


def sql_calls(path):
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    constants = module_sql_constants(tree)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or len(node.args) < 2:
            continue
        function = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", None)
        if function not in {"row", "statement"}:
            continue
        query = node.args[1]
        sql = sql_text(query, constants)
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
    def test_literal_query_inventory_has_only_reviewed_scope_exceptions(self):
        actual = literal_unscoped_tenant_queries()
        self.assertEqual(actual, REVIEWED_QUERIES_WITHOUT_EXPLICIT_HOUSEHOLD_FILTER)

    def test_household_predicate_detector_rejects_unscoped_sql(self):
        self.assertTrue(has_household_predicate(
            "SELECT * FROM chores c WHERE c.household_id=:household AND c.id=:id"
        ))
        self.assertTrue(has_household_predicate(
            "SELECT c.id FROM chores c JOIN users u ON u.id=c.created_by AND u.household_id=:household"
        ))
        self.assertFalse(has_household_predicate("SELECT * FROM chores WHERE id=:id"))

    def test_named_calendar_sql_constant_is_visible_to_the_query_guard(self):
        statements = [(call, sql) for call, sql in sql_calls("app/calendar_service.py")
                      if isinstance(call.args[1], ast.Name) and call.args[1].id == "EVENTS_SQL"]

        self.assertEqual(len(statements), 1)
        self.assertTrue(has_household_predicate(statements[0][1]), statements[0][1])

    def test_dynamic_query_builders_are_an_explicit_review_inventory(self):
        self.assertEqual(unresolved_dynamic_query_call_sites(), REVIEWED_DYNAMIC_QUERY_CALL_SITES)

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
