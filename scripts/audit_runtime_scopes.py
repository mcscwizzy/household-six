"""Execute the regression tests mapped to broad tenant queries and trace SQL."""
from __future__ import annotations

from collections import defaultdict
from contextlib import contextmanager
import importlib.util
import inspect
import os
from pathlib import Path
import re
import sys
import unittest

from sqlalchemy import event
from sqlalchemy.engine import Engine


ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def normalize_sql(sql: str) -> str:
    """Normalize driver placeholders and whitespace while preserving SQL shape."""
    normalized = re.sub(r"(?<!:):[A-Za-z_][A-Za-z0-9_]*", "?", str(sql))
    normalized = re.sub(r"\?(\d+)", "?", normalized)
    normalized = " ".join(normalized.split()).casefold()
    normalized = re.sub(r"\s*(<=|>=|<>|!=|=|<|>)\s*", r"\1", normalized)
    return normalized


def statement_matches(expected: str, executed: str) -> bool:
    """Return whether an executed statement has the complete reviewed SQL shape."""
    return normalize_sql(expected) == normalize_sql(executed)


@contextmanager
def trace_legacy_connections(record_statement):
    """Trace DB-API SQL before binding values, without exposing fixture data."""
    from app import database

    original = database.LegacyConnection

    class TracedLegacyConnection(original):
        def execute(self, sql, parameters=()):
            record_statement(sql)
            return self.driver.execute(sql, parameters)

    database.LegacyConnection = TracedLegacyConnection
    try:
        yield
    finally:
        database.LegacyConnection = original


def _load_reviewed_map():
    module_path = TESTS / "test_household_scoping.py"
    spec = importlib.util.spec_from_file_location("_runtime_scope_household_scoping", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("Could not load the reviewed query map.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.REVIEWED_QUERY_RUNTIME_REGRESSIONS


def _flatten(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _flatten(item)
        else:
            yield item


class _TrackingResult(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.current_key = None

    def startTest(self, test):
        self.current_key = (test._audit_file, test._testMethodName)
        print(f"Tracing {test._audit_file}::{test._testMethodName}", flush=True)
        super().startTest(test)

    def stopTest(self, test):
        super().stopTest(test)
        self.current_key = None


def run_audit() -> int:
    if os.environ.get("HOUSEHOLD_SIX_LIVE") != "1":
        print("Set HOUSEHOLD_SIX_LIVE=1 to run the execution audit.", file=sys.stderr)
        return 2
    if os.environ.get("HOUSEHOLD_SIX_MCP_LIVE") != "1":
        print("Set HOUSEHOLD_SIX_MCP_LIVE=1 to include scoped MCP query regressions.", file=sys.stderr)
        return 2
    try:
        import mcp  # noqa: F401 - ensure optional MCP tests are runnable, not silently skipped
    except ImportError:
        print("Install requirements-optional.lock to run scoped MCP query regressions.", file=sys.stderr)
        return 2

    reviewed = _load_reviewed_map()
    wanted = {test_id for refs in reviewed.values() for test_id in refs}
    loader = unittest.TestLoader()
    discovered = loader.discover(str(TESTS), pattern="test_*.py")
    cases_by_key = {}
    for case in _flatten(discovered):
        if not isinstance(case, unittest.TestCase):
            continue
        source = Path(inspect.getfile(type(case))).resolve().relative_to(ROOT).as_posix()
        key = (source, case._testMethodName)
        if key in wanted:
            case._audit_file = source
            cases_by_key[key] = case
    missing_tests = sorted(wanted - set(cases_by_key))
    if missing_tests:
        print("Mapped tests were not discovered:", file=sys.stderr)
        for test_id in missing_tests:
            print(f"  {test_id[0]}::{test_id[1]}", file=sys.stderr)
        return 1

    by_class = defaultdict(list)
    for key in sorted(wanted):
        case = cases_by_key[key]
        by_class[type(case)].append(case)
    suite = unittest.TestSuite(
        unittest.TestSuite(by_class[test_class]) for test_class in sorted(
            by_class, key=lambda cls: (cls.__module__, cls.__qualname__)
        )
    )

    result = _TrackingResult()
    observed_by_test = defaultdict(set)

    def record_statement(statement):
        key = result.current_key
        if key is not None:
            observed_by_test[key].add(normalize_sql(statement))

    def capture_statement(connection, cursor, statement, parameters, context, executemany):
        record_statement(statement)

    event.listen(Engine, "before_cursor_execute", capture_statement)
    try:
        with trace_legacy_connections(record_statement):
            suite.run(result)
    finally:
        event.remove(Engine, "before_cursor_execute", capture_statement)

    skipped = {test.id(): reason for test, reason in result.skipped}
    failures = [(test.id(), detail) for test, detail in result.failures + result.errors]
    if skipped:
        failures.extend((test_id, f"mapped runtime regression skipped: {reason}")
                        for test_id, reason in skipped.items())

    observed_queries = set()
    missing_queries = []
    for (source, sql), refs in reviewed.items():
        matched = any(
            normalize_sql(sql) in observed_by_test.get(test_id, set())
            for test_id in refs
        )
        if matched:
            observed_queries.add((source, sql))
        else:
            missing_queries.append((source, sql, refs))

    print(f"Executed {result.testsRun} mapped regression tests; {len(reviewed)} broad SQL statements reviewed.")
    print(f"Observed reviewed statements: {len(observed_queries)}/{len(reviewed)}.")
    if failures:
        print(f"Mapped regression failures or skips: {len(failures)}.", file=sys.stderr)
        for test_id, detail in failures:
            first_line = detail.splitlines()[0] if detail else "failed"
            print(f"  {test_id}: {first_line}", file=sys.stderr)
    if missing_queries:
        print(f"Reviewed statements not observed in their mapped tests: {len(missing_queries)}.", file=sys.stderr)
        for source, sql, refs in missing_queries:
            print(f"  {source}: {sql[:120]} (anchors: {', '.join(f'{path}::{name}' for path, name in refs)})",
                  file=sys.stderr)
    return 1 if failures or missing_queries else 0


if __name__ == "__main__":
    raise SystemExit(run_audit())
