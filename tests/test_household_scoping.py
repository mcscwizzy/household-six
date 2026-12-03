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
# owner; and an opaque document storage-key collision check.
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
}

# Local SQL variables/builders are not fully resolved yet. Keep every helper call
# using one explicit so a new dynamic query path cannot bypass the static inventory.
REVIEWED_DYNAMIC_QUERY_CALL_SITES = {
    ("app/allowance.py", "load", "ENTRIES + ('' if adult else ' AND a.member_id=:actor') + ' ORDER BY a.created_at DESC,a.rowid DESC LIMIT 75'"),
    ("app/allowance.py", "load", "WALLETS + ('' if adult else ' AND u.id=:actor') + ' GROUP BY u.id ORDER BY u.display_name,u.id'"),
    ("app/announcements.py", "load", "NOTES + condition + ' ORDER BY pinned DESC,i.created_at DESC,i.id'"),
    ("app/calendar_service.py", "load", "EVENTS_SQL + condition"),
    ("app/chores.py", "load_dates", "HISTORY + history_filter + \" ORDER BY c.status<>'pending',c.submitted_at DESC,c.id LIMIT 150\""),
    ("app/inventory.py", "load", "'SELECT m.id,m.direction,m.amount,m.unit,m.created_at,i.title\\n            FROM stock_movements m JOIN items i ON i.id=m.item_id AND i.household_id=m.household_id\\n            LEFT JOIN inventory_stock s ON s.id=m.item_id AND s.household_id=m.household_id\\n            WHERE m.household_id=:h' + condition + ' ORDER BY m.created_at DESC,m.id DESC LIMIT 50'"),
    ("app/inventory.py", "load", "ITEMS + condition + ' ORDER BY i.title,i.id'"),
    ("app/meals.py", "current_entity", "sql + ' AND i.id=:id'"),
    ("app/photos.py", "load", "'SELECT DISTINCT album FROM photos WHERE household_id=:household AND archived_at IS NULL AND ' + _visible_query(user) + ' ORDER BY album COLLATE NOCASE LIMIT 100'"),
    ("app/property_care.py", "_history_page", "query"),
    ("app/rewards.py", "load", "REQUEST_SQL + filter_clause + \" ORDER BY r.status<>'pending',r.requested_at DESC,r.id LIMIT 200\""),
    ("app/server.py", "read", "'SELECT id,display_name,role,color,avatar_key,managed_profile,disabled_at FROM users WHERE household_id=?' + disabled_clause + ' ORDER BY created_at'"),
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
    tenant_tables = household_tables()

    table_reference = re.compile(r"\b(?:FROM|JOIN|UPDATE)\s+[\"`]?([A-Za-z_]\w*)", re.IGNORECASE)
    unscoped = set()
    for source in sorted((ROOT / "app").rglob("*.py")):
        if "db_migrations" in source.parts:
            continue
        tree = ast.parse(source.read_text(encoding="utf-8"))
        constants = module_sql_constants(tree, source)
        parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
        scope_nodes_cache = {}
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
            sql = sql_for_call(tree, call, query_node, constants, parents, scope_nodes_cache)
            if not re.match(r"\s*(?:SELECT|UPDATE|DELETE)\b", sql, re.IGNORECASE):
                continue
            referenced_tables = {match.group(1).lower() for match in table_reference.finditer(sql)}
            if referenced_tables & tenant_tables and not has_household_predicate(sql):
                normalized = " ".join(sql.split())
                unscoped.add((str(source.relative_to(ROOT)), normalized))
    return unscoped


def household_tables():
    with tempfile.TemporaryDirectory(prefix="household-six-scope-audit-") as directory:
        database_path = Path(directory) / "schema.sqlite3"
        migrate(database_path)
        with sqlite3.connect(database_path) as connection:
            return {
                table.lower()
                for (table,) in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
                if "household_id" in {column[1] for column in connection.execute(f'PRAGMA table_info("{table}")')}
            }


def literal_tenant_inserts_missing_household_column():
    tenant_tables = household_tables()
    missing = set()
    observed = 0
    for source in sorted((ROOT / "app").rglob("*.py")):
        if "db_migrations" in source.parts or source.name in {"database.py", "mutations.py"}:
            continue
        tree = ast.parse(source.read_text(encoding="utf-8"))
        constants = module_sql_constants(tree, source)
        parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
        scope_nodes_cache = {}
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
            sql = sql_for_call(tree, call, query_node, constants, parents, scope_nodes_cache)
            target = re.match(r"\s*INSERT(?:\s+OR\s+\w+)?\s+INTO\s+[\"`]?([A-Za-z_]\w*)",
                              sql, re.IGNORECASE)
            if not target or target.group(1).lower() not in tenant_tables:
                continue
            observed += 1
            if not insert_has_household_column(sql):
                missing.add((str(source.relative_to(ROOT)), call.lineno, target.group(1), " ".join(sql.split())))
    return observed, missing


def unresolved_dynamic_query_call_sites():
    unresolved = set()
    for source in sorted((ROOT / "app").rglob("*.py")):
        if "db_migrations" in source.parts or source.name in {"database.py", "mutations.py"}:
            continue
        tree = ast.parse(source.read_text(encoding="utf-8"))
        constants = module_sql_constants(tree, source)
        parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
        scope_nodes_cache = {}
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
            if sql_for_call(tree, call, query_node, constants, parents, scope_nodes_cache):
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


def sql_value(node, values, functions=None, depth=0):
    functions = functions or {}
    if depth > 8:
        return None
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.Name):
        return values.get(node.id)
    if isinstance(node, ast.Attribute):
        return values.get(ast.unparse(node))
    if isinstance(node, ast.JoinedStr):
        parts = []
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                parts.append(value.value)
            elif isinstance(value, ast.FormattedValue):
                formatted = sql_value(value.value, values, functions, depth + 1)
                if isinstance(formatted, str):
                    parts.append(formatted)
                else:
                    return None
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = sql_value(node.left, values, functions, depth + 1)
        right = sql_value(node.right, values, functions, depth + 1)
        return left + right if isinstance(left, str) and isinstance(right, str) else None
    if isinstance(node, (ast.List, ast.Tuple)):
        return [sql_value(item, values, functions, depth + 1) for item in node.elts]
    if isinstance(node, ast.Dict):
        return {sql_value(key, values, functions, depth + 1): sql_value(value, values, functions, depth + 1)
                for key, value in zip(node.keys, node.values)}
    if isinstance(node, ast.Subscript):
        collection = sql_value(node.value, values, functions, depth + 1)
        key = sql_value(node.slice, values, functions, depth + 1)
        if isinstance(collection, dict):
            if key in collection:
                return collection[key]
            candidates = [value for value in collection.values() if isinstance(value, str)]
            return "\n".join(candidates) if candidates else None
        return None
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "join":
        separator = sql_value(node.func.value, values, functions, depth + 1)
        joined = sql_value(node.args[0], values, functions, depth + 1) if node.args else None
        if isinstance(separator, str) and isinstance(joined, list):
            return separator.join(value for value in joined if isinstance(value, str))
    if isinstance(node, ast.Call):
        name = node.func.id if isinstance(node.func, ast.Name) else None
        function = functions.get(name)
        if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if len(function.body) != 1 or not isinstance(function.body[0], ast.Return):
                return None
            local_values = dict(values)
            positional = function.args.args
            for parameter, argument in zip(positional, node.args):
                local_values[parameter.arg] = sql_value(argument, values, functions, depth + 1)
            for keyword in node.keywords:
                if keyword.arg:
                    local_values[keyword.arg] = sql_value(keyword.value, values, functions, depth + 1)
            return sql_value(function.body[0].value, local_values, functions, depth + 1)
    return None


def sql_text(node, values=None, functions=None):
    value = sql_value(node, values or {}, functions)
    return value if isinstance(value, str) else ""


def insert_has_household_column(sql):
    insert = re.match(r"\s*INSERT(?:\s+OR\s+\w+)?\s+INTO\s+[\"`]?([A-Za-z_]\w*)[\"`]?\s*\(([^)]*)\)",
                      sql, re.IGNORECASE | re.DOTALL)
    if not insert:
        return False
    columns = {column.strip().strip("\"`").lower() for column in insert.group(2).split(",")}
    return "household_id" in columns


def _top_level_sql_constants(tree):
    constants = {}
    for node in tree.body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        value = sql_value(node.value, constants)
        if not isinstance(value, str) or not value:
            continue
        for target in targets:
            if isinstance(target, ast.Name):
                constants[target.id] = value
    return constants


def module_sql_constants(tree, source_path=None):
    constants = _top_level_sql_constants(tree)
    if source_path is None:
        return constants
    try:
        Path(source_path).resolve().relative_to((ROOT / "app").resolve())
    except ValueError:
        return constants

    # Resolve constants from simple imports within this repository. This is a
    # static AST read: imported Python is never executed by the inventory.
    imports = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "app":
            for imported in node.names:
                local_name = imported.asname or imported.name
                imports[local_name] = (f"app.{imported.name}", local_name)
        elif isinstance(node, ast.Import):
            for imported in node.names:
                if imported.name.startswith("app."):
                    local_name = imported.asname or imported.name.split(".", 1)[0]
                    imports[local_name] = (imported.name, local_name)

    for local_name, (module_name, prefix) in imports.items():
        module_path = ROOT.joinpath(*module_name.split(".")).with_suffix(".py")
        try:
            module_path.resolve().relative_to((ROOT / "app").resolve())
            imported_tree = ast.parse(module_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, SyntaxError):
            continue
        for name, value in _top_level_sql_constants(imported_tree).items():
            constants[f"{prefix}.{name}"] = value
    return constants


def sql_for_call(tree, call, query_node, constants=None, parents=None, scope_nodes_cache=None):
    values = dict(constants if constants is not None else module_sql_constants(tree))
    functions = {node.name: node for node in tree.body
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    parents = parents if parents is not None else {
        child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)
    }
    parent = call
    scope = None
    while parent in parents:
        parent = parents[parent]
        if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)):
            scope = parent
            break
    if scope is not None:
        scope_nodes_cache = scope_nodes_cache if scope_nodes_cache is not None else {}
        if scope not in scope_nodes_cache:
            def scoped_nodes(node):
                for child in ast.iter_child_nodes(node):
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                        continue
                    yield child
                    yield from scoped_nodes(child)

            scope_nodes_cache[scope] = sorted(
                scoped_nodes(scope), key=lambda item: (getattr(item, "lineno", 0),
                                                        getattr(item, "col_offset", 0)),
            )
        ordered = scope_nodes_cache[scope]
        for node in ordered:
            if getattr(node, "lineno", call.lineno) >= call.lineno:
                continue
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                value = sql_value(node.value, values, functions)
                for target in targets:
                    if isinstance(target, ast.Name) and value is not None:
                        values[target.id] = value
            elif isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name) and isinstance(node.op, ast.Add):
                current, addition = values.get(node.target.id), sql_value(node.value, values, functions)
                if isinstance(current, str) and isinstance(addition, str):
                    values[node.target.id] = current + addition
            elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
                operation = node.value
                if (isinstance(operation.func, ast.Attribute) and operation.func.attr == "append" and
                        isinstance(operation.func.value, ast.Name)):
                    sequence = values.get(operation.func.value.id)
                    appended = sql_value(operation.args[0], values, functions) if operation.args else None
                    if isinstance(sequence, list):
                        sequence.append(appended)
    return sql_text(query_node, values, functions)


def sql_calls(path):
    source_path = ROOT / path
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    constants = module_sql_constants(tree, source_path)
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    scope_nodes_cache = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or len(node.args) < 2:
            continue
        function = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", None)
        if function not in {"row", "statement"}:
            continue
        query = node.args[1]
        sql = sql_for_call(tree, node, query, constants, parents, scope_nodes_cache)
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

    def test_tenant_table_inserts_include_the_household_column(self):
        observed, missing = literal_tenant_inserts_missing_household_column()
        self.assertGreater(observed, 0)
        self.assertEqual(missing, set())

    def test_household_predicate_detector_rejects_unscoped_sql(self):
        self.assertTrue(has_household_predicate(
            "SELECT * FROM chores c WHERE c.household_id=:household AND c.id=:id"
        ))
        self.assertTrue(has_household_predicate(
            "SELECT c.id FROM chores c JOIN users u ON u.id=c.created_by AND u.household_id=:household"
        ))
        self.assertFalse(has_household_predicate("SELECT * FROM chores WHERE id=:id"))

    def test_insert_column_detector_requires_household_id(self):
        self.assertTrue(insert_has_household_column(
            "INSERT INTO chores(id,household_id,title) VALUES(:id,:h,:title)"
        ))
        self.assertFalse(insert_has_household_column(
            "INSERT INTO chores(id,title) VALUES(:id,:title)"
        ))

    def test_named_calendar_sql_constant_is_visible_to_the_query_guard(self):
        statements = [(call, sql) for call, sql in sql_calls("app/calendar_service.py")
                      if isinstance(call.args[1], ast.Name) and call.args[1].id == "EVENTS_SQL"]

        self.assertEqual(len(statements), 1)
        self.assertTrue(has_household_predicate(statements[0][1]), statements[0][1])

    def test_imported_calendar_sql_constant_is_visible_to_the_query_guard(self):
        tree = ast.parse((ROOT / "app/calendar_subscriptions.py").read_text(encoding="utf-8"))
        function = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                        and node.name == "_current_source_event")
        statements = [(call, sql) for call, sql in sql_calls("app/calendar_subscriptions.py")
                      if function.lineno < call.lineno <= function.end_lineno]

        self.assertEqual(len(statements), 1)
        self.assertTrue(has_household_predicate(statements[0][1]), statements[0][1])

    def test_query_helper_sql_is_visible_to_the_household_guard(self):
        source = "app/shopping.py"
        tree = ast.parse((ROOT / source).read_text(encoding="utf-8"))
        parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
        scope_nodes_cache = {}
        constants = module_sql_constants(tree, ROOT / source)
        calls = [call for call in ast.walk(tree) if isinstance(call, ast.Call) and
                 isinstance(call.func, ast.Name) and call.func.id == "row" and
                 len(call.args) >= 2 and isinstance(call.args[1], ast.Call) and
                 isinstance(call.args[1].func, ast.Name) and call.args[1].func.id == "items"]

        self.assertEqual(len(calls), 1)
        sql = sql_for_call(tree, calls[0], calls[0].args[1], constants, parents, scope_nodes_cache)
        self.assertTrue(has_household_predicate(sql), sql)
        self.assertIn("id=:id", sql)

    def test_query_helper_with_conditional_returns_stays_unresolved(self):
        tree = ast.parse('''
def query(unsafe):
    if unsafe:
        return "SELECT * FROM items WHERE id=:id"
    return "SELECT * FROM items WHERE household_id=:h AND id=:id"
def load(connection, household):
    return row(connection, query(True), h=household)
''')
        parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
        scope_nodes_cache = {}
        call = next(node for node in ast.walk(tree) if isinstance(node, ast.Call) and
                    isinstance(node.func, ast.Name) and node.func.id == "row")

        sql = sql_for_call(tree, call, call.args[1], {}, parents, scope_nodes_cache)

        self.assertEqual(sql, "")

    def test_qualified_query_call_does_not_resolve_to_local_function(self):
        tree = ast.parse('''
def query():
    return "SELECT * FROM items WHERE household_id=:h"
def load(connection):
    return row(connection, provider.query(), h="home")
''')
        parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
        scope_nodes_cache = {}
        call = next(node for node in ast.walk(tree) if isinstance(node, ast.Call) and
                    isinstance(node.func, ast.Name) and node.func.id == "row")

        sql = sql_for_call(tree, call, call.args[1], {}, parents, scope_nodes_cache)

        self.assertEqual(sql, "")

    def test_query_with_unknown_f_string_fragment_stays_unresolved(self):
        expression = ast.parse('f"SELECT * FROM items WHERE {fragment}"', mode="eval").body

        self.assertEqual(sql_text(expression, {}), "")

    def test_local_query_variable_is_resolved_with_its_household_predicate(self):
        tree = ast.parse((ROOT / "app/budget.py").read_text(encoding="utf-8"))
        bill_function = next(node for node in tree.body
                             if isinstance(node, ast.FunctionDef) and node.name == "_bill")
        statements = [(call, sql) for call, sql in sql_calls("app/budget.py")
                      if bill_function.lineno < call.lineno < bill_function.end_lineno
                      and isinstance(call.args[1], ast.Name) and call.args[1].id == "query"]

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
