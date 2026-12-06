"""Static guards for household predicates and literal tenant-query inventory."""
import ast
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest

from app.database import migrate


ROOT = Path(__file__).resolve().parents[1]

# Reviewed exceptions to a direct predicate on the query's root alias: globally
# unique account/invitation/token lookups; owner-scoped session and CSRF operations
# bound through users.household_id; single-process household-wide scheduler,
# assistant, and CalDAV outbox sweeps; household-equality joins in private MCP and
# allowance queries; per-branch scoped archived-budget unions; and an opaque
# document storage-key collision check. The static guard intentionally does not
# infer authorization through joins or EXISTS.
REVIEWED_QUERIES_WITHOUT_EXPLICIT_HOUSEHOLD_FILTER = {
    ("app/accounts.py", "SELECT 1 FROM users WHERE username=:username COLLATE NOCASE"),
    ("app/server.py", "SELECT id,password_hash,disabled_at,managed_profile FROM users WHERE username=? COLLATE NOCASE LIMIT 1"),
    ("app/server.py", "SELECT u.*,h.name household_name,h.timezone FROM users u JOIN households h ON h.id=u.household_id WHERE u.id=?"),
    ("app/server.py", "SELECT s.id_hash,s.device_id,s.csrf_hash,s.parent_user_id,u.id,u.household_id,u.username, u.display_name,u.role,u.color,u.avatar_key,u.managed_profile, h.name household_name,h.timezone FROM sessions s JOIN users u ON u.id=s.user_id JOIN households h ON h.id=u.household_id WHERE s.id_hash=? AND s.expires_at>? AND u.disabled_at IS NULL"),
    ("app/accounts.py", "SELECT id,household_id,created_by,role FROM household_invitations WHERE code_hash=:code AND consumed_at IS NULL AND revoked_at IS NULL AND expires_at>:now"),
    ("app/assistant.py", "DELETE FROM assistant_jobs WHERE expires_at<=CURRENT_TIMESTAMP"),
    ("app/assistant.py", "SELECT COUNT(*) AS count FROM assistant_jobs WHERE state IN ('queued','running')"),
    ("app/assistant.py", "UPDATE assistant_jobs SET state=CASE WHEN attempts<2 THEN 'queued' ELSE 'failed' END, payload=CASE WHEN attempts<2 THEN payload ELSE NULL END,version=version+1 WHERE state='running'"),
    ("app/calendar_subscriptions.py", "SELECT id,household_id FROM calendar_subscriptions WHERE archived_at IS NULL AND next_sync_at<=:now AND ((:allow_ics=1 AND source_type='ics') OR (:allow_caldav=1 AND source_type='caldav') OR (:allow_google=1 AND source_type='google') OR (:allow_microsoft=1 AND source_type='microsoft')) ORDER BY next_sync_at,id LIMIT :limit"),
    ("app/calendar_subscriptions.py", "SELECT j.*,s.source_url,s.credentials_ciphertext FROM calendar_outbound_jobs j JOIN calendar_subscriptions s ON s.id=j.subscription_id AND s.household_id=j.household_id JOIN items i ON i.id=j.event_id AND i.household_id=j.household_id AND i.kind='event' JOIN calendar_events e ON e.item_id=i.id AND e.household_id=i.household_id WHERE j.status IN ('pending','retrying') AND j.next_attempt_at<=:now AND s.source_type='caldav' AND s.sync_mode='bidirectional' AND s.archived_at IS NULL AND COALESCE(NULLIF(e.ics_uid,''),e.item_id || '@household-six.local')=j.external_uid ORDER BY j.next_attempt_at,j.id LIMIT :limit"),
    ("app/notifications.py", "SELECT r.*,h.timezone household_timezone FROM scheduled_reminders r JOIN households h ON h.id=r.household_id WHERE r.state='active' AND COALESCE(r.retry_at,r.due_at)<=:now ORDER BY COALESCE(r.retry_at,r.due_at),r.id LIMIT :limit"),
    ("app/budget.py", "SELECT b.*,b.created_by actor_id,h.timezone FROM budget_bills b JOIN households h ON h.id=b.household_id WHERE b.active=1 ORDER BY b.household_id,b.id"),
    ("app/devotional.py", "SELECT p.*,h.timezone FROM reading_plans p JOIN households h ON h.id=p.household_id WHERE p.archived_at IS NULL AND p.reminder_time IS NOT NULL ORDER BY p.household_id,p.id"),
    ("app/devotional.py", "SELECT r.source_key,r.household_id,r.created_by,h.timezone FROM scheduled_reminders r JOIN households h ON h.id=r.household_id WHERE r.source_key LIKE 'devotional.plan:%'"),
    ("app/private_mcp.py", "SELECT id,household_id,role FROM users WHERE username=:name COLLATE NOCASE AND disabled_at IS NULL"),
    ("app/documents.py", "SELECT 1 FROM documents WHERE storage_key=:key"),
    ("app/server.py", "SELECT 1 FROM sessions s JOIN users u ON u.id=s.user_id LEFT JOIN csrf_tokens c ON c.session_id_hash=s.id_hash AND c.token_hash=? WHERE s.id_hash=? AND u.household_id=? AND (s.csrf_hash=? OR c.token_hash IS NOT NULL)"),
    ("app/server.py", "UPDATE sessions SET csrf_hash=? WHERE id_hash=? AND EXISTS (SELECT 1 FROM users u WHERE u.id=sessions.user_id AND u.household_id=?)"),
    ("app/server.py", "UPDATE sessions SET csrf_hash=? WHERE id_hash=? AND user_id=? AND EXISTS (SELECT 1 FROM users u WHERE u.id=sessions.user_id AND u.household_id=?)"),
    ("app/server.py", "DELETE FROM sessions WHERE user_id=? AND id_hash<> ? AND EXISTS (SELECT 1 FROM users u WHERE u.id=sessions.user_id AND u.household_id=?)"),
    ("app/server.py", "DELETE FROM sessions WHERE id_hash=? AND user_id=? AND EXISTS (SELECT 1 FROM users u WHERE u.id=sessions.user_id AND u.household_id=?)"),
    ("app/server.py", "DELETE FROM csrf_tokens WHERE session_id_hash=? AND token_hash NOT IN (SELECT token_hash FROM csrf_tokens WHERE session_id_hash=? ORDER BY created_at DESC,token_hash DESC LIMIT 16) AND EXISTS (SELECT 1 FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.id_hash=? AND u.household_id=?)"),
    ("app/server.py", "DELETE FROM csrf_tokens WHERE session_id_hash=? AND EXISTS (SELECT 1 FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.id_hash=csrf_tokens.session_id_hash AND u.household_id=?)"),
    ("app/accounts.py", "SELECT u.id,u.role,s.parent_user_id,s.device_id FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.device_id=:session AND u.household_id=:household"),
    ("app/accounts.py", "SELECT device_id,created_at,expires_at,device_name FROM sessions WHERE (user_id=:member OR parent_user_id=:member) AND device_id IS NOT NULL AND expires_at>:now AND EXISTS (SELECT 1 FROM users u WHERE u.id=sessions.user_id AND u.household_id=:household) ORDER BY created_at DESC,device_id"),
    ("app/accounts.py", "DELETE FROM sessions WHERE (user_id=:id OR parent_user_id=:id) AND EXISTS (SELECT 1 FROM users u WHERE u.id=sessions.user_id AND u.household_id=:household)"),
    ("app/accounts.py", "DELETE FROM sessions WHERE device_id=:session AND EXISTS (SELECT 1 FROM users u WHERE u.id=sessions.user_id AND u.household_id=:household)"),
    ("app/accounts.py", "UPDATE sessions SET user_id=:target,parent_user_id=:parent WHERE id_hash=:session AND EXISTS (SELECT 1 FROM users u WHERE u.id=sessions.user_id AND u.household_id=:household)"),
    ("app/accounts.py", "UPDATE sessions SET user_id=:parent,parent_user_id=NULL WHERE id_hash=:session AND EXISTS (SELECT 1 FROM users u WHERE u.id=sessions.user_id AND u.household_id=:household)"),
    ("app/accounts.py", "SELECT s.user_id,s.parent_user_id,u.household_id,u.role,u.managed_profile FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.id_hash=:session AND u.household_id=:household AND u.disabled_at IS NULL"),
    ("app/private_mcp.py", "SELECT u.id,u.household_id,u.role FROM users u JOIN mcp_grants g ON g.actor_id=u.id AND g.household_id=u.household_id WHERE g.id=:id AND u.username=:name COLLATE NOCASE"),
    ("app/private_mcp.py", "SELECT u.id,u.role,u.household_id,h.timezone,g.scopes,g.id AS grant_id FROM mcp_grants g JOIN users u ON u.id=g.actor_id AND u.household_id=g.household_id JOIN households h ON h.id=g.household_id WHERE g.token_hash=:hash AND g.revoked_at IS NULL AND g.expires_at>CURRENT_TIMESTAMP AND u.disabled_at IS NULL"),
    ("app/assistant.py", "SELECT j.id,j.household_id,j.actor_id,j.kind,j.payload,u.role,u.disabled_at,h.timezone FROM assistant_jobs j JOIN users u ON j.actor_id=u.id AND j.household_id=u.household_id JOIN households h ON h.id=j.household_id WHERE j.state='queued' AND j.expires_at>CURRENT_TIMESTAMP ORDER BY j.created_at,j.id LIMIT 1"),
    ("app/allowance.py", "SELECT s.*,u.disabled_at,h.timezone FROM allowance_schedules s JOIN households h ON h.id=s.household_id JOIN users u ON u.id=s.member_id AND u.household_id=s.household_id WHERE s.state='active' AND s.next_due<=:max_day ORDER BY s.next_due,s.id LIMIT :scan_limit"),
    ("app/budget.py", "SELECT archived.kind,archived.id,archived.date,archived.month,archived.label, archived.category,archived.amountCents,archived.version FROM ( SELECT 'income' kind,id,month || '-01' date,month,source label,'' category, amount_cents amountCents,version FROM budget_income WHERE household_id=:h AND active=0 UNION ALL SELECT 'expense' kind,id,expense_on date,substr(expense_on,1,7) month,description label,category, amount_cents amountCents,version FROM budget_expenses WHERE household_id=:h AND active=0 ) archived WHERE (:kind='all' OR archived.kind=:kind) AND (:start_date IS NULL OR archived.date>=:start_date) AND (:end_date IS NULL OR archived.date<:end_date) AND (:query='' OR instr(lower(archived.label),lower(:query))>0 OR instr(lower(archived.category),lower(:query))>0) AND (archived.date<:cursor_date OR (archived.date=:cursor_date AND (archived.kind>:cursor_kind OR (archived.kind=:cursor_kind AND archived.id<:cursor_id)))) ORDER BY archived.date DESC,archived.kind ASC,archived.id DESC LIMIT :limit"),
}

# This traceability map verifies named tests exist; it does not prove each
# SQL call site runs in every mapped test or complete the runtime isolation audit.
def _reviewed_query_regression_refs(source, fragment, *test_ids):
    """Bind one intentionally broad SQL statement to behavior tests by name."""
    matches = {query for path, query in REVIEWED_QUERIES_WITHOUT_EXPLICIT_HOUSEHOLD_FILTER
               if path == source and fragment in query}
    if len(matches) != 1:
        raise AssertionError(f"expected one reviewed SQL query for {source}: {fragment}")
    return (source, next(iter(matches))), tuple(test_ids)


_REVIEWED_QUERY_REGRESSION_ROWS = (
    _reviewed_query_regression_refs("app/accounts.py", "SELECT 1 FROM users WHERE username=",
        ("tests/test_accounts.py", "test_local_invitation_is_single_use_and_cannot_grant_admin"),
        ("tests/test_runtime.py", "test_invitation_claim_and_parent_pin_managed_profile_switch")),
    _reviewed_query_regression_refs("app/server.py", "SELECT id,password_hash,disabled_at,managed_profile FROM users",
        ("tests/test_service.py", "test_server_authentication_queries_execute_in_process")),
    _reviewed_query_regression_refs("app/server.py", "SELECT u.*,h.name household_name",
        ("tests/test_service.py", "test_server_authentication_queries_execute_in_process")),
    _reviewed_query_regression_refs("app/server.py", "SELECT s.id_hash,s.device_id,s.csrf_hash",
        ("tests/test_service.py", "test_server_authentication_queries_execute_in_process")),
    _reviewed_query_regression_refs("app/accounts.py", "SELECT id,household_id,created_by,role FROM household_invitations",
        ("tests/test_accounts.py", "test_local_invitation_is_single_use_and_cannot_grant_admin"),
        ("tests/test_runtime.py", "test_invitation_claim_and_parent_pin_managed_profile_switch")),
    _reviewed_query_regression_refs("app/assistant.py", "DELETE FROM assistant_jobs WHERE expires_at<=",
        ("tests/test_assistant_questions.py", "test_global_expiration_and_recovery_keep_household_jobs_independent")),
    _reviewed_query_regression_refs("app/assistant.py", "SELECT COUNT(*) AS count FROM assistant_jobs",
        ("tests/test_assistant_questions.py", "test_global_queue_limit_counts_household_jobs_without_returning_them")),
    _reviewed_query_regression_refs("app/assistant.py", "UPDATE assistant_jobs SET state=CASE WHEN attempts<2",
        ("tests/test_assistant_questions.py", "test_global_expiration_and_recovery_keep_household_jobs_independent")),
    _reviewed_query_regression_refs("app/calendar_subscriptions.py", "SELECT id,household_id FROM calendar_subscriptions",
        ("tests/test_calendar_subscriptions.py", "test_global_due_feed_worker_keeps_imported_events_in_each_household"),
        ("tests/test_calendar_subscriptions.py", "test_sync_rejects_foreign_household_before_fetch")),
    _reviewed_query_regression_refs("app/calendar_subscriptions.py", "SELECT j.*,s.source_url,s.credentials_ciphertext",
        ("tests/test_calendar_reminders.py", "test_outbound_worker_skips_job_linked_to_another_household_event"),
        ("tests/test_calendar_reminders.py", "test_bidirectional_caldav_worker_persists_success_etag_and_conflicts")),
    _reviewed_query_regression_refs("app/notifications.py", "SELECT r.*,h.timezone household_timezone",
        ("tests/test_notifications.py", "test_global_due_worker_keeps_malformed_audiences_household_scoped"),
        ("tests/test_notifications.py", "test_due_reminder_recovers_after_restart_and_notification_is_private_and_idempotent")),
    _reviewed_query_regression_refs("app/budget.py", "SELECT b.*,b.created_by actor_id,h.timezone",
        ("tests/test_budget.py", "test_global_bill_reconciliation_keeps_due_alerts_in_their_households"),
        ("tests/test_budget.py", "test_bill_reminder_delivery_is_adult_only_and_generated_category_is_not_user_creatable")),
    _reviewed_query_regression_refs("app/devotional.py", "SELECT p.*,h.timezone FROM reading_plans",
        ("tests/test_devotional.py", "test_global_startup_reconciliation_keeps_plan_jobs_and_recipients_household_scoped"),),
    _reviewed_query_regression_refs("app/devotional.py", "SELECT r.source_key,r.household_id",
        ("tests/test_devotional.py", "test_global_startup_reconciliation_keeps_plan_jobs_and_recipients_household_scoped"),),
    _reviewed_query_regression_refs("app/private_mcp.py", "SELECT id,household_id,role FROM users WHERE username=",
        ("tests/test_private_mcp.py", "test_calendar_proposal_is_pending_and_requires_explicit_confirmation"),
        ("tests/test_mcp_http.py", "test_http_tool_checks_scope_against_each_request_bearer")),
    _reviewed_query_regression_refs("app/documents.py", "SELECT 1 FROM documents WHERE storage_key=",
        ("tests/test_documents.py", "test_storage_keys_are_unique_across_households_sharing_the_file_root"),),
    _reviewed_query_regression_refs("app/server.py", "SELECT 1 FROM sessions s JOIN users u ON u.id=s.user_id LEFT JOIN csrf_tokens",
        ("tests/test_service.py", "test_csrf_tokens_from_multiple_open_tabs_remain_valid")),
    _reviewed_query_regression_refs("app/server.py", "UPDATE sessions SET csrf_hash=? WHERE id_hash=? AND EXISTS",
        ("tests/test_service.py", "test_server_authentication_queries_execute_in_process"),),
    _reviewed_query_regression_refs("app/server.py", "UPDATE sessions SET csrf_hash=? WHERE id_hash=? AND user_id=?",
        ("tests/test_service.py", "test_server_authentication_queries_execute_in_process")),
    _reviewed_query_regression_refs("app/server.py", "DELETE FROM sessions WHERE user_id=? AND id_hash<>",
        ("tests/test_service.py", "test_server_authentication_queries_execute_in_process")),
    _reviewed_query_regression_refs("app/server.py", "DELETE FROM sessions WHERE id_hash=? AND user_id=?",
        ("tests/test_service.py", "test_server_authentication_queries_execute_in_process")),
    _reviewed_query_regression_refs("app/server.py", "DELETE FROM csrf_tokens WHERE session_id_hash=? AND token_hash NOT IN",
        ("tests/test_service.py", "test_foreign_household_cannot_prune_csrf_tokens_for_another_session"),),
    _reviewed_query_regression_refs("app/server.py", "DELETE FROM csrf_tokens WHERE session_id_hash=? AND EXISTS",
        ("tests/test_service.py", "test_server_authentication_queries_execute_in_process"),),
    _reviewed_query_regression_refs("app/accounts.py", "SELECT u.id,u.role,s.parent_user_id,s.device_id",
        ("tests/test_accounts.py", "test_session_list_and_revocation_are_household_scoped"),
        ("tests/test_runtime.py", "test_invitation_claim_and_parent_pin_managed_profile_switch")),
    _reviewed_query_regression_refs("app/accounts.py", "SELECT device_id,created_at,expires_at,device_name",
        ("tests/test_accounts.py", "test_session_list_and_revocation_are_household_scoped"),
        ("tests/test_runtime.py", "test_household_session_listing_requires_account_management_scope")),
    _reviewed_query_regression_refs("app/accounts.py", "DELETE FROM sessions WHERE (user_id=:id OR parent_user_id=:id)",
        ("tests/test_accounts.py", "test_parent_sessions_are_listed_revoked_and_removed_with_parent_account"),
        ("tests/test_accounts.py", "test_disable_revokes_sessions_and_reactivation_does_not_restore_them")),
    _reviewed_query_regression_refs("app/accounts.py", "DELETE FROM sessions WHERE device_id=:session",
        ("tests/test_accounts.py", "test_session_list_and_revocation_are_household_scoped"),),
    _reviewed_query_regression_refs("app/accounts.py", "UPDATE sessions SET user_id=:target",
        ("tests/test_accounts.py", "test_managed_child_requires_parent_pin_and_switches_only_its_session"),),
    _reviewed_query_regression_refs("app/accounts.py", "UPDATE sessions SET user_id=:parent",
        ("tests/test_accounts.py", "test_managed_child_requires_parent_pin_and_switches_only_its_session"),),
    _reviewed_query_regression_refs("app/accounts.py", "SELECT s.user_id,s.parent_user_id,u.household_id",
        ("tests/test_accounts.py", "test_managed_child_requires_parent_pin_and_switches_only_its_session"),
        ("tests/test_accounts.py", "test_parent_pin_attempt_limit_is_durable_and_applies_across_sessions")),
    _reviewed_query_regression_refs("app/private_mcp.py", "SELECT u.id,u.household_id,u.role FROM users u JOIN mcp_grants",
        ("tests/test_private_mcp.py", "test_scoped_reads_and_proposal_confirmation"),
        ("tests/test_mcp_http.py", "test_revoked_token_is_rejected_on_subsequent_http_request")),
    _reviewed_query_regression_refs("app/private_mcp.py", "SELECT u.id,u.role,u.household_id,h.timezone,g.scopes",
        ("tests/test_mcp_http.py", "test_http_tool_checks_scope_against_each_request_bearer"),
        ("tests/test_mcp_http.py", "test_revoked_token_is_rejected_on_subsequent_http_request")),
    _reviewed_query_regression_refs("app/assistant.py", "SELECT j.id,j.household_id,j.actor_id,j.kind,j.payload",
        ("tests/test_assistant_questions.py", "test_global_worker_rejects_mismatched_job_scope_and_keeps_valid_household_context"),
        ("tests/test_assistant_questions.py", "test_global_queue_limit_counts_household_jobs_without_returning_them")),
    _reviewed_query_regression_refs("app/allowance.py", "SELECT s.*,u.disabled_at,h.timezone FROM allowance_schedules",
        ("tests/test_allowance_schedules.py", "test_global_worker_skips_schedule_with_member_from_another_household"),
        ("tests/test_runtime.py", "test_scheduled_allowance_http_authorization_and_household_scope")),
    _reviewed_query_regression_refs("app/budget.py", "SELECT archived.kind,archived.id,archived.date",
        ("tests/test_budget.py", "test_archive_search_filters_household_records_and_pages_stably"),
        ("tests/test_budget.py", "test_budget_restore_stays_adult_only_and_household_scoped")),
)
REVIEWED_QUERY_RUNTIME_REGRESSIONS = dict(_REVIEWED_QUERY_REGRESSION_ROWS)

# Local SQL variables/builders are not fully resolved yet. Keep every helper call
# using one explicit so a new dynamic query path cannot bypass the static inventory.
REVIEWED_DYNAMIC_QUERY_CALL_SITES = set()


def _mask_sql_literals(sql):
    """Remove literal/comment contents so they cannot masquerade as predicates."""
    pattern = re.compile(r"'(?:''|[^'])*'|--[^\r\n]*|/\*.*?\*/", re.DOTALL)
    return pattern.sub(lambda match: " " * len(match.group(0)), sql)


def _top_level_boolean_parts(expression, operator):
    """Split a SQL boolean expression at one precedence level."""
    parts = []
    depth = 0
    start = 0
    index = 0
    while index < len(expression):
        char = expression[index]
        if char == "(":
            depth += 1
            index += 1
            continue
        if char == ")":
            depth = max(0, depth - 1)
            index += 1
            continue
        match = re.match(r"[A-Za-z_]+", expression[index:])
        if match:
            word = match.group(0)
            end = index + len(word)
            if depth == 0 and word.upper() == operator:
                parts.append(expression[start:index].strip())
                start = end
            index = end
            continue
        index += 1
    if parts:
        parts.append(expression[start:].strip())
    return parts


def _strip_outer_parentheses(expression):
    expression = expression.strip()
    while expression.startswith("(") and expression.endswith(")"):
        depth = 0
        closes_at_end = True
        for index, char in enumerate(expression):
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0 and index != len(expression) - 1:
                    closes_at_end = False
                    break
        if not closes_at_end or depth != 0:
            break
        expression = expression[1:-1].strip()
    return expression


def _where_expression(sql):
    masked = _mask_sql_literals(sql)
    depth = 0
    where_start = None
    for match in re.finditer(r"\(|\)|\bWHERE\b", masked, re.IGNORECASE):
        token = match.group(0)
        if token == "(":
            depth += 1
        elif token == ")":
            depth = max(0, depth - 1)
        elif depth == 0:
            where_start = match.end()
            break
    if where_start is None:
        return ""
    tail = masked[where_start:]
    end = re.search(r"\b(?:GROUP\s+BY|ORDER\s+BY|LIMIT|OFFSET|RETURNING|UNION|EXCEPT|INTERSECT)\b",
                    tail, re.IGNORECASE)
    return tail[:end.start()] if end else tail


def _top_level_query_source(sql):
    masked = _mask_sql_literals(sql)
    depth = 0
    for match in re.finditer(r"\(|\)|\b(?:FROM|UPDATE)\b", masked, re.IGNORECASE):
        token = match.group(0)
        if token == "(":
            depth += 1
        elif token == ")":
            depth = max(0, depth - 1)
        elif depth == 0:
            source = re.match(
                r"(?:FROM|UPDATE)\s+[\"`]?([A-Za-z_]\w*)[\"`]?(?:\s+(?:AS\s+)?([A-Za-z_]\w*))?",
                masked[match.start():], re.IGNORECASE,
            )
            if source:
                return source.group(1), source.group(2)
            return None
    return None


def has_household_predicate(sql):
    """Require an unbypassable predicate on the table that anchors the query."""
    root = _top_level_query_source(sql)
    if not root:
        return False
    table, possible_alias = root
    reserved = {"WHERE", "JOIN", "LEFT", "RIGHT", "INNER", "OUTER", "CROSS", "ON", "SET"}
    alias = possible_alias if possible_alias and possible_alias.upper() not in reserved else table
    expression = _where_expression(sql)
    if not expression.strip():
        return False

    def required_in_every_path(node):
        node = _strip_outer_parentheses(node)
        disjunction = _top_level_boolean_parts(node, "OR")
        if disjunction:
            return all(required_in_every_path(part) for part in disjunction)
        conjunction = _top_level_boolean_parts(node, "AND")
        if conjunction:
            return any(required_in_every_path(part) for part in conjunction)
        if table.lower() == "households" and re.fullmatch(
                rf"\s*{re.escape(alias)}\s*\.\s*id\s*=\s*(?::[A-Za-z_]\w*|\?)\s*",
                node, re.IGNORECASE):
            return True
        return bool(re.fullmatch(
            rf"\s*(?:(?:{re.escape(alias)}\s*\.\s*)?household_id)\s*=\s*(?::[A-Za-z_]\w*|\?)\s*",
            node, re.IGNORECASE,
        ))

    return required_in_every_path(expression)


def _top_level_table_aliases(sql):
    """Resolve simple top-level FROM/JOIN/UPDATE aliases for the static guard."""
    masked = _mask_sql_literals(sql)
    aliases = {}
    unsupported = False
    reserved = {
        "WHERE", "JOIN", "LEFT", "RIGHT", "INNER", "OUTER", "CROSS", "FULL",
        "ON", "SET", "GROUP", "ORDER", "LIMIT", "OFFSET", "UNION", "EXCEPT",
        "INTERSECT", "RETURNING", "INDEXED", "NOT",
    }
    depth = 0
    index = 0
    while index < len(masked):
        char = masked[index]
        if char == "(":
            depth += 1
            index += 1
            continue
        if char == ")":
            depth = max(0, depth - 1)
            index += 1
            continue
        if depth:
            index += 1
            continue
        word_match = re.match(r"[A-Za-z_]\w*", masked[index:])
        if not word_match:
            index += 1
            continue
        word = word_match.group(0)
        word_end = index + len(word)
        if word.upper() not in {"FROM", "JOIN", "UPDATE"}:
            index = word_end
            continue
        table_match = re.match(r"\s+[\"`]?([A-Za-z_]\w*)[\"`]?", masked[word_end:])
        if not table_match:
            unsupported = True
            index = word_end
            continue
        table = table_match.group(1)
        base_end = word_end + table_match.end()
        alias = table
        consumed_end = base_end
        alias_match = re.match(r"\s+(?:AS\s+)?([A-Za-z_]\w*)", masked[base_end:], re.IGNORECASE)
        if alias_match and alias_match.group(1).upper() not in reserved:
            alias = alias_match.group(1)
            consumed_end += alias_match.end()
        aliases[alias.lower()] = table.lower()
        index = consumed_end
    return aliases, unsupported


def _top_level_predicate_expressions(sql):
    """Return simple top-level ON and WHERE clauses, excluding nested queries."""
    masked = _mask_sql_literals(sql)
    tokens = []
    depth = 0
    for match in re.finditer(r"\(|\)|[A-Za-z_]+", masked):
        token = match.group(0)
        if token == "(":
            depth += 1
        elif token == ")":
            depth = max(0, depth - 1)
        elif depth == 0:
            tokens.append((match.start(), match.end(), token.upper()))

    starts = [(start, end, word) for start, end, word in tokens if word in {"ON", "WHERE"}]
    clauses = []
    stop_words = {"JOIN", "LEFT", "RIGHT", "INNER", "OUTER", "CROSS", "FULL",
                  "WHERE", "GROUP", "ORDER", "LIMIT", "OFFSET", "UNION", "EXCEPT",
                  "INTERSECT", "RETURNING", "SET"}
    for start, end, word in starts:
        stop = next((token_start for token_start, _token_end, token in tokens
                     if token_start > end and token in stop_words), len(masked))
        clauses.append(masked[end:stop].strip())
    return clauses


def _guaranteed_predicates(expression):
    """Return atomic predicates required on every boolean path in an expression."""
    expression = _strip_outer_parentheses(expression)
    disjunction = _top_level_boolean_parts(expression, "OR")
    if disjunction:
        branches = [_guaranteed_predicates(part) for part in disjunction]
        return set.intersection(*branches) if branches else set()
    conjunction = _top_level_boolean_parts(expression, "AND")
    if conjunction:
        return set().union(*(_guaranteed_predicates(part) for part in conjunction))
    return {expression.strip()} if expression.strip() else set()


def _name_positional_parameters(sql):
    """Give each positional placeholder a distinct name for scope comparison."""
    masked = _mask_sql_literals(sql)
    placeholders = list(re.finditer(r"\?\d*", masked))
    result = sql
    for index, match in reversed(list(enumerate(placeholders, start=1))):
        result = result[:match.start()] + f":__pos_{index}" + result[match.end():]
    return result


def tenant_join_scope_gaps(sql, tenant_tables):
    """Find simple top-level tenant aliases not tied to the query's household."""
    sql = _name_positional_parameters(sql)
    aliases, unsupported = _top_level_table_aliases(sql)
    if unsupported:
        return {"<unresolved>"}
    tenant_aliases = {alias for alias, table in aliases.items() if table in tenant_tables}
    if len(tenant_aliases) < 2:
        return set()

    graph = {alias: set() for alias in aliases}
    bound_parameters = {}
    root = _top_level_query_source(sql)
    default_alias = (root[1] if root and root[1] and root[1].upper() not in {
        "WHERE", "JOIN", "LEFT", "RIGHT", "INNER", "OUTER", "CROSS", "ON", "SET"
    } else root[0] if root else None)
    if not default_alias or default_alias.lower() not in graph:
        return {"<unresolved>"}
    alias_pattern = r"[A-Za-z_]\w*"
    for clause in _top_level_predicate_expressions(sql):
        for predicate in _guaranteed_predicates(clause):
            match = re.fullmatch(
                rf"\s*(?:(?P<alias>{alias_pattern})\s*\.\s*)?household_id\s*=\s*(?P<parameter>:[A-Za-z_]\w*)\s*",
                predicate, re.IGNORECASE,
            )
            if match:
                alias = match.group("alias") or default_alias
                if alias and alias.lower() in graph:
                    bound_parameters.setdefault(alias.lower(), set()).add(match.group("parameter").lower())
                continue
            match = re.fullmatch(
                rf"\s*(?P<left>{alias_pattern})\s*\.\s*household_id\s*=\s*"
                rf"(?P<right>{alias_pattern})\s*\.\s*(?P<right_column>household_id|id)\s*|"
                rf"\s*(?P<right2>{alias_pattern})\s*\.\s*(?P<right_column2>household_id|id)\s*=\s*"
                rf"(?P<left2>{alias_pattern})\s*\.\s*household_id\s*",
                predicate, re.IGNORECASE,
            )
            if match:
                left = (match.group("left") or match.group("left2")).lower()
                right = (match.group("right") or match.group("right2")).lower()
                right_column = (match.group("right_column") or match.group("right_column2")).lower()
                if (left in graph and right in graph and
                        ((right_column == "household_id" and left in tenant_aliases
                          and right in tenant_aliases) or
                         (right_column == "id" and aliases[right] == "households"
                          and left in tenant_aliases))):
                    graph[left].add(right)
                    graph[right].add(left)

    by_parameter = {}
    for alias, parameters in bound_parameters.items():
        for parameter in parameters:
            by_parameter.setdefault(parameter, set()).add(alias)
    for scoped_aliases in by_parameter.values():
        for alias in scoped_aliases:
            graph[alias].update(scoped_aliases - {alias})

    connected = {default_alias.lower()}
    pending = [default_alias.lower()]
    while pending:
        current = pending.pop()
        for neighbor in graph[current] - connected:
            connected.add(neighbor)
            pending.append(neighbor)
    return tenant_aliases - connected


def _resolved_query_segments(sql):
    """Split dictionary-resolved SQL alternatives concatenated by the AST reader."""
    masked = _mask_sql_literals(sql)
    selects = []
    depth = 0
    for match in re.finditer(r"\(|\)|\bSELECT\b", masked, re.IGNORECASE):
        token = match.group(0)
        if token == "(":
            depth += 1
        elif token == ")":
            depth = max(0, depth - 1)
        elif depth == 0:
            selects.append(match.start())
    if len(selects) < 2:
        return [sql]
    boundaries = [selects[0]]
    for position in selects[1:]:
        before = masked[boundaries[-1]:position]
        if not re.search(r"\bUNION\s+(?:ALL\s+)?$", before, re.IGNORECASE):
            boundaries.append(position)
    if len(boundaries) == 1:
        return [sql]
    return [sql[start:end].strip() for start, end in zip(boundaries, boundaries[1:] + [len(sql)])]


def _select_query_block_records(sql):
    """Extract SELECT blocks and nesting depth without executing SQL."""
    masked = _mask_sql_literals(sql)
    selects = []
    closes = []
    depth = 0
    for match in re.finditer(r"\(|\)|\bSELECT\b|;", masked, re.IGNORECASE):
        token = match.group(0)
        if token == "(":
            depth += 1
        elif token == ")":
            closes.append((match.start(), depth))
            depth = max(0, depth - 1)
        elif token.upper() == "SELECT":
            selects.append((match.start(), depth))
        elif token == ";":
            closes.append((match.start(), depth))

    blocks = []
    for index, (start, select_depth) in enumerate(selects):
        end = len(sql)
        for close_position, close_depth in closes:
            if close_position > start and close_depth == select_depth:
                end = min(end, close_position)
                break
        for next_start, next_depth in selects[index + 1:]:
            if next_start > start and next_depth == select_depth:
                end = min(end, next_start)
                break
        block = sql[start:end].strip()
        if block:
            blocks.append((block, select_depth))
    return blocks


def _select_query_blocks(sql):
    return [block for block, _depth in _select_query_block_records(sql)]


def unscoped_tenant_query_blocks(sql, tenant_tables):
    """Return query blocks with tenant tables but no direct household predicate."""
    unscoped = []
    records = _select_query_block_records(sql)
    if re.match(r"\s*WITH\b", sql, re.IGNORECASE):
        candidates = [block for block, depth in records if depth <= 1]
    else:
        candidates = [block for block, depth in records if depth == 0]
    candidates = candidates or [sql]
    table_reference = re.compile(r"\b(?:FROM|JOIN|UPDATE)\s+[\"`]?([A-Za-z_]\w*)", re.IGNORECASE)
    for block in candidates:
        referenced = {match.group(1).lower() for match in table_reference.finditer(block)}
        if referenced & tenant_tables and not has_household_predicate(block):
            unscoped.append(" ".join(block.split()))
    return unscoped


def literal_unscoped_tenant_join_queries():
    """Inventory literal tenant joins not tied to the root household alias."""
    tenant_tables = household_tables()
    gaps = set()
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
            for segment in _resolved_query_segments(sql):
                if not re.match(r"\s*(?:SELECT|UPDATE|DELETE|WITH)\b", segment, re.IGNORECASE):
                    continue
                for block in _select_query_blocks(segment) or [segment]:
                    aliases, unsupported = _top_level_table_aliases(block)
                    tenant_aliases = {alias for alias, table in aliases.items() if table in tenant_tables}
                    if len(tenant_aliases) < 2:
                        continue
                    unscoped = tenant_join_scope_gaps(block, tenant_tables)
                    if unscoped:
                        gaps.add((str(source.relative_to(ROOT)), call.lineno,
                                  tuple(sorted(unscoped)), " ".join(block.split())))
    return gaps


def literal_unscoped_tenant_queries():
    tenant_tables = household_tables()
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
            if not re.match(r"\s*(?:SELECT|UPDATE|DELETE|WITH)\b", sql, re.IGNORECASE):
                continue
            normalized = " ".join(sql.split())
            if (str(source.relative_to(ROOT)), normalized) in REVIEWED_QUERIES_WITHOUT_EXPLICIT_HOUSEHOLD_FILTER:
                unscoped.add((str(source.relative_to(ROOT)), normalized))
                continue
            for block in unscoped_tenant_query_blocks(sql, tenant_tables):
                unscoped.add((str(source.relative_to(ROOT)), block))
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
    observed_by_source = {}
    for source in sorted((ROOT / "app").rglob("*.py")):
        if "db_migrations" in source.parts or source.name == "database.py":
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
            source_name = str(source.relative_to(ROOT))
            observed_by_source[source_name] = observed_by_source.get(source_name, 0) + 1
            if not insert_has_household_column(sql):
                missing.add((source_name, call.lineno, target.group(1), " ".join(sql.split())))
            elif not insert_household_value_is_bound(sql):
                missing.add((source_name, call.lineno, target.group(1),
                             "household_id must use a bound value: " + " ".join(sql.split())))
    return observed, missing, observed_by_source


def unresolved_dynamic_query_call_sites():
    unresolved = set()
    for source in sorted((ROOT / "app").rglob("*.py")):
        if "db_migrations" in source.parts or source.name == "database.py":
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
        # These two functions are transparent SQL pass-through helpers. Their
        # parameter references are not query call sites; the concrete calls in
        # Mutation.__init__ and Mutation.finish are inventoried separately.
        if str(source.relative_to(ROOT)) == "app/mutations.py" and scope in {"row", "statement"}:
            continue
            unresolved.add((str(source.relative_to(ROOT)), scope, ast.unparse(query_node)))
    return unresolved


def untracked_sql_execution_api_calls():
    """Inventory SQLite APIs whose multi-row/script behavior is not query-scanned."""
    untracked = set()
    for source in sorted((ROOT / "app").rglob("*.py")):
        if "db_migrations" in source.parts:
            continue
        tree = ast.parse(source.read_text(encoding="utf-8"))
        for call in ast.walk(tree):
            if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
                continue
            if call.func.attr in {"executemany", "executescript"}:
                untracked.add((str(source.relative_to(ROOT)), call.func.attr, call.lineno))
    return untracked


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


def _parenthesized_sql_content(sql, opening_index):
    if opening_index >= len(sql) or sql[opening_index] != "(":
        return None, opening_index
    depth = 1
    quote = None
    index = opening_index + 1
    while index < len(sql):
        char = sql[index]
        if quote:
            if char == quote:
                if index + 1 < len(sql) and sql[index + 1] == quote:
                    index += 2
                    continue
                quote = None
        elif char in "'\"`":
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return sql[opening_index + 1:index], index
        index += 1
    return None, opening_index


def _split_sql_items(sql):
    items = []
    start = 0
    depth = 0
    quote = None
    index = 0
    while index < len(sql):
        char = sql[index]
        if quote:
            if char == quote:
                if index + 1 < len(sql) and sql[index + 1] == quote:
                    index += 2
                    continue
                quote = None
        elif char in "'\"`":
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        elif char == "," and depth == 0:
            items.append(sql[start:index].strip())
            start = index + 1
        index += 1
    items.append(sql[start:].strip())
    return items


def insert_household_value_is_bound(sql):
    target = re.match(
        r"\s*INSERT(?:\s+OR\s+\w+)?\s+INTO\s+[\"`]?([A-Za-z_]\w*)[\"`]?\s*\(",
        sql, re.IGNORECASE,
    )
    if not target:
        return False
    columns_sql, columns_end = _parenthesized_sql_content(sql, target.end() - 1)
    if columns_sql is None:
        return False
    columns = [column.strip().strip("\"`").lower() for column in _split_sql_items(columns_sql)]
    try:
        household_index = columns.index("household_id")
    except ValueError:
        return False
    values = re.match(r"\s*VALUES\s*\(", sql[columns_end + 1:], re.IGNORECASE)
    if not values:
        return False
    opening_index = columns_end + 1 + values.end() - 1
    rows = 0
    while True:
        values_sql, row_end = _parenthesized_sql_content(sql, opening_index)
        if values_sql is None:
            return False
        row = _split_sql_items(values_sql)
        if len(row) != len(columns) or household_index >= len(row):
            return False
        if not re.fullmatch(r"(?::[A-Za-z_]\w*|\?(?:\d+)?)", row[household_index]):
            return False
        rows += 1
        next_row = re.match(r"\s*,\s*\(", sql[row_end + 1:])
        if not next_row:
            break
        opening_index = row_end + 1 + next_row.end() - 1
    return rows > 0


def binding_expression_uses_request_body(expression, assignments, body_names, depth=0, visited=None):
    """Follow simple local aliases and detect request-body-derived SQL bindings."""
    if expression is None or depth > 12:
        return False
    if isinstance(expression, (list, tuple)):
        return any(binding_expression_uses_request_body(item, assignments, body_names, depth + 1, visited)
                   for item in expression)
    visited = visited or set()
    if isinstance(expression, ast.Name):
        if expression.id in body_names:
            return True
        if expression.id in visited or expression.id not in assignments:
            return False
        return binding_expression_uses_request_body(
            assignments[expression.id], assignments, body_names, depth + 1,
            visited | {expression.id},
        )
    if isinstance(expression, ast.Attribute):
        key = ast.unparse(expression)
        if key not in visited and key in assignments:
            return binding_expression_uses_request_body(
                assignments[key], assignments, body_names, depth + 1, visited | {key},
            )
    return any(binding_expression_uses_request_body(child, assignments, body_names, depth + 1, visited)
               for child in ast.iter_child_nodes(expression))


def _assignments_before_call(call, parents):
    scope = call
    while scope in parents:
        scope = parents[scope]
        if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
            break
    else:
        return {}

    assignments = {}

    def scoped_nodes(node):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                continue
            yield child
            yield from scoped_nodes(child)

    def conditional_assignment(node, assignment_scope):
        parent = node
        while parent in parents:
            parent = parents[parent]
            if parent is assignment_scope:
                return False
            if isinstance(parent, (ast.If, ast.Try, ast.TryStar, ast.For, ast.AsyncFor, ast.While, ast.Match)):
                return True
        return False

    def assignment_key(target, *, include_names):
        if include_names and isinstance(target, ast.Name):
            return target.id
        if (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name)
                and target.value.id == "self"):
            return ast.unparse(target)
        return None

    def save_assignment(key, value, conditional, target_assignments):
        if not conditional:
            target_assignments[key] = value
            return
        previous = target_assignments.get(key)
        options = list(previous) if isinstance(previous, list) else ([previous] if previous is not None else [])
        options.append(value)
        target_assignments[key] = options

    def assignments_in(function, *, include_names, before_line=None):
        target_assignments = {}
        function_nodes = sorted(scoped_nodes(function), key=lambda item: (getattr(item, "lineno", 0),
                                                                            getattr(item, "col_offset", 0)))
        for node in function_nodes:
            if before_line is not None and getattr(node, "lineno", 0) >= before_line:
                continue
            if isinstance(node, ast.Assign):
                conditional = conditional_assignment(node, function)
                for target in node.targets:
                    key = assignment_key(target, include_names=include_names)
                    if key is not None:
                        save_assignment(key, node.value, conditional, target_assignments)
                    elif isinstance(target, (ast.Tuple, ast.List)) and isinstance(node.value, (ast.Tuple, ast.List)):
                        if len(target.elts) == len(node.value.elts):
                            for name, value in zip(target.elts, node.value.elts):
                                key = assignment_key(name, include_names=include_names)
                                if key is not None:
                                    save_assignment(key, value, conditional, target_assignments)
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                key = assignment_key(node.target, include_names=include_names)
                if key is not None:
                    save_assignment(key, node.value, conditional_assignment(node, function), target_assignments)
            elif isinstance(node, ast.AugAssign):
                key = assignment_key(node.target, include_names=include_names)
                if key is not None:
                    target_assignments.pop(key, None)
        return target_assignments

    # Carry constructor scope into member methods only while no other method
    # can rebind that instance attribute; ambiguous object state stays untrusted.
    owner = call
    while owner in parents:
        owner = parents[owner]
        if isinstance(owner, ast.ClassDef):
            initializer = next((node for node in owner.body if isinstance(node, ast.FunctionDef)
                                and node.name == "__init__"), None)
            if initializer is not None and scope is not initializer:
                instance_values = assignments_in(initializer, include_names=False)
                reassigned = set()
                for method in owner.body:
                    if not isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)) or method is initializer:
                        continue
                    for node in scoped_nodes(method):
                        targets = node.targets if isinstance(node, ast.Assign) else (
                            [node.target] if isinstance(node, (ast.AnnAssign, ast.AugAssign)) else []
                        )
                        reassigned.update(key for key in (assignment_key(target, include_names=False)
                                                          for target in targets) if key is not None)
                for key in reassigned:
                    if key in instance_values:
                        instance_values[key] = None
                assignments.update(instance_values)
            break

    assignments.update(assignments_in(scope, include_names=True, before_line=call.lineno))
    return assignments


def _mapping_value_expression(expression, key, assignments, depth=0, visited=None):
    if expression is None or depth > 12:
        return None
    if isinstance(expression, (list, tuple)):
        candidates = [_mapping_value_expression(item, key, assignments, depth + 1, visited)
                      for item in expression]
        candidates = [candidate for candidate in candidates if candidate is not None]
        return candidates or None
    visited = visited or set()
    if isinstance(expression, ast.Name):
        if expression.id in visited or expression.id not in assignments:
            return None
        return _mapping_value_expression(assignments[expression.id], key, assignments, depth + 1,
                                         visited | {expression.id})
    if isinstance(expression, ast.Attribute):
        name = ast.unparse(expression)
        if name in visited or name not in assignments:
            return None
        return _mapping_value_expression(assignments[name], key, assignments, depth + 1,
                                         visited | {name})
    if isinstance(expression, ast.Dict):
        result = None
        for candidate, value in zip(expression.keys, expression.values):
            if candidate is None:
                expanded = _mapping_value_expression(value, key, assignments, depth + 1, visited)
                if expanded is not None:
                    result = expanded
            elif isinstance(candidate, ast.Constant) and candidate.value == key:
                result = value
        return result
    if isinstance(expression, ast.Call) and isinstance(expression.func, ast.Name) and expression.func.id == "dict":
        for keyword in expression.keywords:
            if keyword.arg is None:
                expanded = _mapping_value_expression(keyword.value, key, assignments, depth + 1, visited)
                if expanded is not None:
                    return expanded
            elif keyword.arg == key:
                return keyword.value
        if expression.args:
            return _mapping_value_expression(expression.args[0], key, assignments, depth + 1, visited)
    return None


def _anonymous_positional_placeholder_count(expression):
    masked = _mask_sql_literals(expression)
    if re.search(r":[A-Za-z_]\w*", masked):
        return None
    placeholders = re.findall(r"\?(?:\d+)?", masked)
    if any(placeholder != "?" for placeholder in placeholders):
        return None
    return len(placeholders)


def _insert_household_binding_keys(sql):
    target = re.match(
        r"\s*INSERT(?:\s+OR\s+\w+)?\s+INTO\s+[\"`]?([A-Za-z_]\w*)[\"`]?\s*\(",
        sql, re.IGNORECASE,
    )
    if not target:
        return []
    columns_sql, columns_end = _parenthesized_sql_content(sql, target.end() - 1)
    if columns_sql is None:
        return []
    columns = [column.strip().strip("\"`").lower() for column in _split_sql_items(columns_sql)]
    try:
        household_index = columns.index("household_id")
    except ValueError:
        return []
    values = re.match(r"\s*VALUES\s*\(", sql[columns_end + 1:], re.IGNORECASE)
    if not values:
        return []
    opening_index = columns_end + 1 + values.end() - 1
    bindings = []
    positional_offset = 0
    while True:
        values_sql, row_end = _parenthesized_sql_content(sql, opening_index)
        if values_sql is None:
            return []
        row = _split_sql_items(values_sql)
        if len(row) != len(columns) or household_index >= len(row):
            return []
        value = row[household_index].strip()
        named = re.fullmatch(r":([A-Za-z_]\w*)", value)
        if named:
            bindings.append(("named", named.group(1)))
        elif re.fullmatch(r"\?(?:\d+)?", value):
            numbered = re.fullmatch(r"\?(\d+)", value)
            if numbered:
                bindings.append(("positional", int(numbered.group(1)) - 1))
            else:
                before_household = 0
                for previous_value in row[:household_index]:
                    count = _anonymous_positional_placeholder_count(previous_value)
                    if count is None:
                        return []
                    before_household += count
                row_counts = [_anonymous_positional_placeholder_count(item) for item in row]
                if any(count is None for count in row_counts):
                    return []
                row_count = sum(row_counts)
                bindings.append(("positional", positional_offset + before_household))
                positional_offset += row_count
        else:
            return []
        next_row = re.match(r"\s*,\s*\(", sql[row_end + 1:])
        if not next_row:
            break
        opening_index = row_end + 1 + next_row.end() - 1
    return bindings


def _insert_binding_expression(call, binding, assignments):
    mode, key = binding
    if mode == "named":
        expression = None
        for keyword in call.keywords:
            if keyword.arg == key:
                expression = keyword.value
            elif keyword.arg is None:
                expanded = _mapping_value_expression(keyword.value, key, assignments)
                if expanded is not None:
                    expression = expanded
        if expression is not None:
            return expression
        for parameter in call.args[1:]:
            expression = _mapping_value_expression(parameter, key, assignments)
            if expression is not None:
                return expression
        return None

    for parameter in call.args[1:]:
        if isinstance(parameter, (ast.Tuple, ast.List)) and key < len(parameter.elts):
            return parameter.elts[key]
        if isinstance(parameter, ast.Name) and parameter.id in assignments:
            assigned = assignments[parameter.id]
            if isinstance(assigned, (ast.Tuple, ast.List)) and key < len(assigned.elts):
                return assigned.elts[key]
    return None


def literal_tenant_inserts_using_request_body():
    """Find tenant inserts whose household binding aliases a request body field."""
    tenant_tables = household_tables()
    unresolved, body_derived = set(), set()
    observed = 0
    body_names = REQUEST_BODY_NAMES
    for source in sorted((ROOT / "app").rglob("*.py")):
        if "db_migrations" in source.parts or source.name == "database.py":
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
            assignments = _assignments_before_call(call, parents)
            for binding in _insert_household_binding_keys(sql):
                expression = _insert_binding_expression(call, binding, assignments)
                item = (str(source.relative_to(ROOT)), call.lineno, target.group(1), " ".join(sql.split()))
                if expression is None:
                    unresolved.add(item)
                elif binding_expression_uses_request_body(expression, assignments, body_names):
                    body_derived.add(item)
    return observed, unresolved, body_derived


TRUSTED_HOUSEHOLD_ROW_NAMES = {"user", "actor", "invitation", "schedule", "job", "subscription"}
REQUEST_BODY_NAMES = {"data", "payload", "body", "request_data", "request_body"}
TRUSTED_TENANT_INSERT_HELPERS = {
    ("app/accounts.py", "_verify_parent_pin", "household_id"),
    ("app/documents.py", "_link", "household"),
    ("app/ledger.py", "entry", "household"),
    ("app/server.py", "complete_item", "household_id"),
}


def _trusted_household_source(expression, assignments, depth=0, visited=None):
    """Accept only actor or already-scoped row household IDs through local aliases."""
    if expression is None or depth > 12:
        return False
    if isinstance(expression, (list, tuple)):
        return bool(expression) and all(
            _trusted_household_source(item, assignments, depth + 1, visited)
            for item in expression
        )
    visited = visited or set()
    if isinstance(expression, ast.Name):
        if expression.id in visited or expression.id not in assignments:
            return False
        return _trusted_household_source(
            assignments[expression.id], assignments, depth + 1, visited | {expression.id},
        )
    if isinstance(expression, ast.Attribute):
        name = ast.unparse(expression)
        if name in visited or name not in assignments:
            return False
        return _trusted_household_source(
            assignments[name], assignments, depth + 1, visited | {name},
        )
    if isinstance(expression, ast.Subscript):
        key = expression.slice
        return (
            isinstance(key, ast.Constant) and key.value == "household_id"
            and isinstance(expression.value, ast.Name)
            and expression.value.id in TRUSTED_HOUSEHOLD_ROW_NAMES
            and not binding_expression_uses_request_body(expression, assignments, REQUEST_BODY_NAMES)
        )
    return False


def _is_generated_identifier(expression):
    if isinstance(expression, (list, tuple)):
        return bool(expression) and all(_is_generated_identifier(item) for item in expression)
    return (
        isinstance(expression, ast.Call) and isinstance(expression.func, ast.Name)
        and expression.func.id == "new_id"
    )


def _tenant_helper_for_call(source_name, call, imports):
    if isinstance(call.func, ast.Name):
        local_name = call.func.id
        for target in TRUSTED_TENANT_INSERT_HELPERS:
            path, function, _parameter = target
            module_name = "app." + path.removeprefix("app/").removesuffix(".py")
            if source_name == path and local_name == function:
                return target
            if imports.get(local_name) == (module_name, function):
                return target
    return None


def _trusted_tenant_helper_call_sites():
    """Check every local call that supplies household scope to a reviewed helper."""
    call_sites = {target: [] for target in TRUSTED_TENANT_INSERT_HELPERS}
    for source in sorted((ROOT / "app").rglob("*.py")):
        if "db_migrations" in source.parts:
            continue
        source_name = str(source.relative_to(ROOT))
        tree = ast.parse(source.read_text(encoding="utf-8"))
        parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
        imports = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                for imported in node.names:
                    imports[imported.asname or imported.name] = (node.module, imported.name)
        for call in ast.walk(tree):
            if not isinstance(call, ast.Call):
                continue
            target = _tenant_helper_for_call(source_name, call, imports)
            if target is None:
                continue
            helper_path, helper_name, parameter = target
            helper_tree = ast.parse((ROOT / helper_path).read_text(encoding="utf-8"))
            helper = next((node for node in helper_tree.body
                           if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                           and node.name == helper_name), None)
            if helper is None:
                call_sites[target].append(False)
                continue
            parameters = [arg.arg for arg in helper.args.args]
            try:
                index = parameters.index(parameter)
            except ValueError:
                call_sites[target].append(False)
                continue
            argument = call.args[index] if index < len(call.args) else None
            for keyword in call.keywords:
                if keyword.arg == parameter:
                    argument = keyword.value
            assignments = _assignments_before_call(call, parents)
            call_sites[target].append(_trusted_household_source(argument, assignments))
    return call_sites


def literal_tenant_inserts_with_untrusted_scope():
    """Find tenant inserts not tied to actor/scoped-row context or setup ID creation."""
    tenant_tables = household_tables()
    helper_calls = _trusted_tenant_helper_call_sites()
    helper_context_is_trusted = {
        target: bool(sites) and all(sites) for target, sites in helper_calls.items()
    }
    untrusted = set()
    observed = 0
    for source in sorted((ROOT / "app").rglob("*.py")):
        if "db_migrations" in source.parts or source.name == "database.py":
            continue
        source_name = str(source.relative_to(ROOT))
        tree = ast.parse(source.read_text(encoding="utf-8"))
        constants = module_sql_constants(tree, source)
        parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
        scope_nodes_cache = {}
        for call in ast.walk(tree):
            if not isinstance(call, ast.Call):
                continue
            function_name = call.func.id if isinstance(call.func, ast.Name) else getattr(call.func, "attr", None)
            if function_name in {"row", "statement"} and len(call.args) >= 2:
                query_node = call.args[1]
            elif function_name in {"execute", "exec_driver_sql"} and call.args:
                query_node = call.args[0]
            else:
                continue
            sql = sql_for_call(tree, call, query_node, constants, parents, scope_nodes_cache)
            target_match = re.match(
                r"\s*INSERT(?:\s+OR\s+\w+)?\s+INTO\s+[\"`]?([A-Za-z_]\w*)",
                sql, re.IGNORECASE,
            )
            if not target_match or target_match.group(1).lower() not in tenant_tables:
                continue
            observed += 1
            table = target_match.group(1).lower()
            assignments = _assignments_before_call(call, parents)
            scope = call
            while scope in parents:
                scope = parents[scope]
                if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    break
            for binding in _insert_household_binding_keys(sql):
                expression = _insert_binding_expression(call, binding, assignments)
                trusted = _trusted_household_source(expression, assignments)
                if (not trusted and isinstance(expression, ast.Name) and expression.id == "hid"
                        and source_name == "app/server.py" and getattr(scope, "name", None) == "setup"
                        and table == "users" and _is_generated_identifier(assignments.get("hid"))):
                    trusted = True
                if (not trusted and isinstance(expression, ast.Name)
                        and (source_name, getattr(scope, "name", None), expression.id) in helper_context_is_trusted):
                    helper = (source_name, scope.name, expression.id)
                    trusted = helper_context_is_trusted[helper]
                if not trusted:
                    untrusted.add((source_name, call.lineno, table, ast.unparse(expression) if expression else "UNRESOLVED"))
    return observed, untrusted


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
    def test_multirow_and_script_sql_apis_stay_outside_application_code(self):
        self.assertEqual(untracked_sql_execution_api_calls(), set())

    def test_literal_query_inventory_has_only_reviewed_scope_exceptions(self):
        actual = literal_unscoped_tenant_queries()
        self.assertEqual(actual, REVIEWED_QUERIES_WITHOUT_EXPLICIT_HOUSEHOLD_FILTER)

    def test_reviewed_query_exceptions_have_runtime_regression_anchors(self):
        self.assertEqual(set(REVIEWED_QUERY_RUNTIME_REGRESSIONS),
                         REVIEWED_QUERIES_WITHOUT_EXPLICIT_HOUSEHOLD_FILTER)
        self.assertEqual(len(_REVIEWED_QUERY_REGRESSION_ROWS),
                         len(REVIEWED_QUERY_RUNTIME_REGRESSIONS))
        missing = []
        empty = []
        for query, test_ids in REVIEWED_QUERY_RUNTIME_REGRESSIONS.items():
            if not test_ids:
                empty.append(query[0])
            for test_file, test_name in test_ids:
                path = ROOT / test_file
                if not path.is_file():
                    missing.append((test_file, test_name))
                    continue
                functions = {node.name for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                             if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
                if test_name not in functions:
                    missing.append((test_file, test_name))
        self.assertEqual(empty, [])
        self.assertEqual(missing, [])

    def test_literal_tenant_joins_remain_bound_to_the_root_household(self):
        self.assertEqual(literal_unscoped_tenant_join_queries(), set())

    def test_tenant_table_inserts_include_the_household_column(self):
        observed, missing, observed_by_source = literal_tenant_inserts_missing_household_column()
        self.assertGreater(observed, 0)
        self.assertEqual(missing, set())
        self.assertEqual(observed_by_source.get("app/mutations.py"), 2)

    def test_household_predicate_detector_rejects_unscoped_sql(self):
        self.assertTrue(has_household_predicate(
            "SELECT * FROM chores c WHERE c.household_id=:household AND c.id=:id"
        ))
        self.assertFalse(has_household_predicate(
            "SELECT c.id FROM chores c JOIN users u ON u.id=c.created_by AND u.household_id=:household"
        ))
        self.assertTrue(has_household_predicate(
            "SELECT c.id FROM chores c JOIN users u ON u.id=c.created_by "
            "WHERE c.household_id=:household"
        ))
        self.assertFalse(has_household_predicate("SELECT * FROM chores WHERE id=:id"))

    def test_household_predicate_detector_rejects_or_bypass(self):
        self.assertFalse(has_household_predicate(
            "SELECT * FROM chores c WHERE c.household_id=:household OR c.id=:id"
        ))
        self.assertFalse(has_household_predicate(
            "SELECT * FROM chores c WHERE (c.household_id=:household AND c.id=:id) OR c.title=:title"
        ))

    def test_household_predicate_detector_ignores_unrelated_join_filter(self):
        self.assertFalse(has_household_predicate(
            "SELECT c.id FROM chores c JOIN users u "
            "ON u.id=c.created_by AND u.household_id=:household WHERE c.id=:id"
        ))

    def test_query_scope_inventory_checks_ctes_and_nested_selects(self):
        tenant_tables = {"items", "budget_expenses", "document_links"}
        cte_sql = ("WITH scoped AS (SELECT category FROM budget_expenses "
                   "WHERE household_id=:household) SELECT category FROM scoped")
        blocks = _select_query_blocks(cte_sql)
        self.assertEqual(len(blocks), 2)
        self.assertEqual(unscoped_tenant_query_blocks(cte_sql, tenant_tables), [])
        unsafe_cte = ("WITH unscoped AS (SELECT category FROM budget_expenses "
                      "WHERE id=:expense) SELECT category FROM unscoped")
        self.assertEqual(len(unscoped_tenant_query_blocks(unsafe_cte, tenant_tables)), 1)
        nested_sql = ("SELECT i.id FROM items i WHERE i.household_id=:household "
                      "AND EXISTS (SELECT 1 FROM budget_expenses e JOIN document_links d "
                      "ON d.document_id=e.id WHERE e.id=i.id)")
        self.assertEqual(len(_select_query_blocks(nested_sql)), 2)
        self.assertEqual(unscoped_tenant_query_blocks(nested_sql, tenant_tables), [])
        nested_block = next(block for block, depth in _select_query_block_records(nested_sql) if depth == 1)
        self.assertEqual(tenant_join_scope_gaps(nested_block, tenant_tables), {"d"})

    def test_joined_tenant_aliases_must_share_the_scoped_household(self):
        detector = globals().get("tenant_join_scope_gaps")
        self.assertIsNotNone(detector, "tenant join scope detector is missing")
        tenant_tables = {"items", "budget_expenses", "document_links"}
        self.assertEqual(detector(
            "SELECT i.id FROM items i JOIN budget_expenses e ON e.id=i.id "
            "WHERE i.household_id=:household", tenant_tables),
            {"e"})
        self.assertEqual(detector(
            "SELECT i.id FROM items i JOIN document_links l "
            "ON l.document_id=i.id AND l.household_id=i.household_id "
            "WHERE i.household_id=:household", tenant_tables), set())
        self.assertEqual(detector(
            "SELECT i.id FROM items i JOIN document_links l "
            "ON l.document_id=i.id WHERE i.household_id=:household "
            "AND l.household_id=:household", tenant_tables), set())
        self.assertEqual(detector(
            "SELECT items.id FROM items JOIN document_links "
            "ON document_links.document_id=items.id "
            "WHERE items.household_id=:household "
            "AND document_links.household_id=items.household_id",
            tenant_tables), set())
        self.assertEqual(detector(
            "SELECT e.id FROM budget_expenses e JOIN households h "
            "ON h.id=e.household_id JOIN users u ON u.household_id=e.household_id "
            "WHERE e.active=1", tenant_tables), set())
        self.assertEqual(detector(
            "SELECT i.id FROM items i JOIN document_links l "
            "ON l.document_id=i.id WHERE i.household_id=:household "
            "AND l.household_id=:different_household", tenant_tables), {"l"})
        self.assertEqual(detector(
            "SELECT i.id FROM items i JOIN document_links l "
            "ON l.document_id=i.id WHERE i.household_id=? "
            "AND l.household_id=?", tenant_tables), {"l"})
        self.assertEqual(detector(
            "SELECT i.id FROM items i JOIN document_links l "
            "ON l.household_id=categories.id WHERE i.household_id=:household",
            {"items", "document_links"}), {"l"})

    def test_joined_tenant_alias_scope_cannot_be_bypassed_with_or(self):
        detector = globals().get("tenant_join_scope_gaps")
        self.assertIsNotNone(detector, "tenant join scope detector is missing")
        self.assertEqual(detector(
            "SELECT i.id FROM items i JOIN budget_expenses e ON e.id=i.id "
            "WHERE i.household_id=:household AND "
            "(e.household_id=:household OR e.id=:expense)",
            {"items", "budget_expenses"}), {"e"})

    def test_join_scope_detector_ignores_non_tenant_joined_tables(self):
        detector = globals().get("tenant_join_scope_gaps")
        self.assertIsNotNone(detector, "tenant join scope detector is missing")
        self.assertEqual(detector(
            "SELECT i.id FROM items i JOIN categories c ON c.id=i.id "
            "WHERE i.household_id=:household", {"items"}), set())

    def test_insert_column_detector_requires_household_id(self):
        self.assertTrue(insert_has_household_column(
            "INSERT INTO chores(id,household_id,title) VALUES(:id,:h,:title)"
        ))
        self.assertFalse(insert_has_household_column(
            "INSERT INTO chores(id,title) VALUES(:id,:title)"
        ))

    def test_insert_household_value_detector_requires_a_bound_parameter(self):
        self.assertTrue(insert_household_value_is_bound(
            "INSERT INTO chores(id,household_id,title) VALUES(:id,:household,:title)"
        ))
        self.assertTrue(insert_household_value_is_bound(
            "INSERT INTO chores(id,household_id,title) VALUES(?,?,?)"
        ))
        self.assertTrue(insert_household_value_is_bound(
            "INSERT INTO chores(id,household_id) VALUES(:id,:household),(:next_id,:next_household)"
        ))
        self.assertFalse(insert_household_value_is_bound(
            "INSERT INTO chores(id,household_id) VALUES(:id,:household),(:next_id,'other-home')"
        ))
        self.assertFalse(insert_household_value_is_bound(
            "INSERT INTO chores(id,household_id,title) VALUES(:id,'other-home',:title)"
        ))
        self.assertFalse(insert_household_value_is_bound(
            "INSERT INTO chores(id,household_id,title) VALUES(:id,NULL,:title)"
        ))

    def test_positional_household_bind_index_skips_literal_values(self):
        bindings = _insert_household_binding_keys(
            "INSERT INTO chores(id,household_id,kind) VALUES('fixed-id',?,'task')"
        )
        self.assertEqual(bindings, [("positional", 0)])

    def test_household_binding_origin_detector_follows_request_body_aliases(self):
        source = ast.parse('''
def save(user, data):
    requested_household = data.get("household_id")
    household = requested_household
    trusted_household = user["household_id"]
''')
        function = source.body[0]
        assignments = {
            node.targets[0].id: node.value
            for node in function.body
            if isinstance(node, ast.Assign) and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
        }
        detector = globals().get("binding_expression_uses_request_body")
        self.assertIsNotNone(detector, "tenant binding request-body origin analysis is missing")
        self.assertTrue(detector(ast.Name(id="household", ctx=ast.Load()), assignments, {"data"}))
        self.assertFalse(detector(ast.Name(id="trusted_household", ctx=ast.Load()), assignments, {"data"}))

    def test_household_binding_origin_detector_checks_both_conditional_assignments(self):
        source = ast.parse('''
def save(user, data, choose_request_value, connection):
    if choose_request_value:
        household = data.get("household_id")
    else:
        household = user["household_id"]
    statement(connection, "INSERT INTO chores(id,household_id) VALUES(:id,:h)", h=household)
''')
        function = source.body[0]
        call = next(node for node in ast.walk(function) if isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name) and node.func.id == "statement")
        parents = {child: parent for parent in ast.walk(source) for child in ast.iter_child_nodes(parent)}
        assignments = _assignments_before_call(call, parents)
        self.assertTrue(binding_expression_uses_request_body(
            assignments["household"], assignments, {"data"},
        ))

    def test_tenant_inserts_do_not_bind_household_from_request_body(self):
        scanner = globals().get("literal_tenant_inserts_using_request_body")
        self.assertIsNotNone(scanner, "tenant insert request-body origin inventory is missing")
        observed, unresolved, body_derived = scanner()
        self.assertGreater(observed, 0)
        self.assertEqual(unresolved, set())
        self.assertEqual(body_derived, set())

    def test_shared_mutation_receipt_helper_scopes_lookup_and_writes_to_actor_household(self):
        source = ROOT / "app/mutations.py"
        tree = ast.parse(source.read_text(encoding="utf-8"))
        mutation = next(node for node in tree.body
                        if isinstance(node, ast.ClassDef) and node.name == "Mutation")
        methods = {node.name: node for node in mutation.body if isinstance(node, ast.FunctionDef)}
        parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
        constants = module_sql_constants(tree, source)
        scope_nodes_cache = {}

        def calls_in(method_name):
            method = methods[method_name]
            result = []
            for call in ast.walk(method):
                if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name):
                    continue
                if call.func.id not in {"row", "statement"} or len(call.args) < 2:
                    continue
                sql = sql_for_call(tree, call, call.args[1], constants, parents, scope_nodes_cache)
                result.append((call, sql))
            return result

        init = methods["__init__"]
        values_assignment = next(
            node for node in ast.walk(init)
            if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Attribute) and target.attr == "values"
                and isinstance(target.value, ast.Name) and target.value.id == "self"
                for target in node.targets
            )
        )
        self.assertIsInstance(values_assignment.value, ast.Dict)
        household_binding = next(
            value for key, value in zip(values_assignment.value.keys, values_assignment.value.values)
            if isinstance(key, ast.Constant) and key.value == "household"
        )
        self.assertEqual(ast.unparse(household_binding), "user['household_id']")

        lookups = [(call, sql) for call, sql in calls_in("__init__")
                   if re.search(r"\bFROM\s+mutation_receipts\b", sql, re.IGNORECASE)]
        self.assertEqual(len(lookups), 1)
        self.assertTrue(has_household_predicate(lookups[0][1]), lookups[0][1])
        self.assertTrue(any(
            keyword.arg is None and ast.unparse(keyword.value) == "self.values"
            for keyword in lookups[0][0].keywords
        ))

        finish = methods["finish"]
        params_assignment = next(
            node for node in ast.walk(finish)
            if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "params" for target in node.targets
            )
        )
        self.assertTrue(any(
            key is None and ast.unparse(value) == "self.values"
            for key, value in zip(params_assignment.value.keys, params_assignment.value.values)
        ))
        writes = [(call, sql) for call, sql in calls_in("finish")
                  if re.match(r"\s*INSERT\s+INTO\s+(?:mutation_receipts|audit_log)\b", sql, re.IGNORECASE)]
        self.assertEqual(len(writes), 2)
        for call, sql in writes:
            self.assertTrue(insert_has_household_column(sql), sql)
            self.assertTrue(insert_household_value_is_bound(sql), sql)
            self.assertIn(":household", sql)
            self.assertTrue(any(
                keyword.arg is None and ast.unparse(keyword.value) == "params"
                for keyword in call.keywords
            ))
        concrete_sql = [sql for _call, sql in sql_calls("app/mutations.py")]
        self.assertEqual(len(concrete_sql), 3)
        self.assertEqual(sum(bool(re.match(r"\s*INSERT\s+INTO\s+", sql, re.IGNORECASE))
                             for sql in concrete_sql), 2)

    def test_tenant_insert_household_bindings_come_from_scoped_context(self):
        detector = globals().get("literal_tenant_inserts_with_untrusted_scope")
        self.assertIsNotNone(detector, "tenant insert trusted-scope inventory is missing")
        observed, untrusted = detector()
        self.assertGreater(observed, 0)
        self.assertEqual(untrusted, set())

    def test_instance_attribute_insert_bindings_follow_mutation_constructor_scope(self):
        source_path = ROOT / "app/mutations.py"
        tree = ast.parse(source_path.read_text(encoding="utf-8"))
        mutation = next(node for node in tree.body
                        if isinstance(node, ast.ClassDef) and node.name == "Mutation")
        finish = next(node for node in mutation.body
                      if isinstance(node, ast.FunctionDef) and node.name == "finish")
        parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
        constants = module_sql_constants(tree, source_path)
        scope_nodes_cache = {}
        writes = []
        for call in ast.walk(finish):
            if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name):
                continue
            if call.func.id != "statement" or len(call.args) < 2:
                continue
            sql = sql_for_call(tree, call, call.args[1], constants, parents, scope_nodes_cache)
            if re.match(r"\s*INSERT\s+INTO\s+(?:mutation_receipts|audit_log)\b", sql, re.IGNORECASE):
                writes.append(call)

        self.assertEqual(len(writes), 2)
        for call in writes:
            assignments = _assignments_before_call(call, parents)
            expression = _insert_binding_expression(call, ("named", "household"), assignments)
            self.assertIsNotNone(expression)
            self.assertTrue(_trusted_household_source(expression, assignments))
            self.assertFalse(binding_expression_uses_request_body(expression, assignments, REQUEST_BODY_NAMES))

    def test_trusted_scope_source_detector_rejects_arbitrary_household_values(self):
        detector = globals().get("_trusted_household_source")
        self.assertIsNotNone(detector, "trusted household source detector is missing")
        source = ast.parse('''
def save(user, invitation, data):
    trusted_user = user["household_id"]
    trusted_invitation = invitation["household_id"]
    requested = data.get("household_id")
''')
        function = source.body[0]
        assignments = {
            node.targets[0].id: node.value
            for node in function.body
            if isinstance(node, ast.Assign) and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
        }
        self.assertTrue(detector(ast.Name(id="trusted_user", ctx=ast.Load()), assignments))
        self.assertTrue(detector(ast.Name(id="trusted_invitation", ctx=ast.Load()), assignments))
        self.assertFalse(detector(ast.Name(id="requested", ctx=ast.Load()), assignments))

    def test_trusted_scope_source_detector_rejects_request_rebound_actor_rows(self):
        source = ast.parse('''
def save(data):
    user = data
    household = user["household_id"]
''')
        function = source.body[0]
        assignments = {
            node.targets[0].id: node.value
            for node in function.body
            if isinstance(node, ast.Assign) and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
        }
        detector = globals().get("_trusted_household_source")
        self.assertIsNotNone(detector, "trusted household source detector is missing")
        self.assertFalse(detector(ast.Name(id="household", ctx=ast.Load()), assignments))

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

    def test_reward_request_list_resolves_with_household_and_child_visibility_predicates(self):
        tree = ast.parse((ROOT / "app/rewards.py").read_text(encoding="utf-8"))
        load = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "load")
        queries = [(call, sql) for call, sql in sql_calls("app/rewards.py")
                   if load.lineno < call.lineno < load.end_lineno and
                   re.search(r"\bFROM\s+reward_redemptions\b", sql, re.IGNORECASE)]

        self.assertEqual(len(queries), 1)
        sql = queries[0][1]
        self.assertTrue(has_household_predicate(sql), sql)
        self.assertRegex(sql, r"\(:adult\s*=\s*1\s+OR\s+r\.member_id\s*=\s*:actor\)")

    def test_announcement_list_resolves_with_household_role_and_archive_filters(self):
        tree = ast.parse((ROOT / "app/announcements.py").read_text(encoding="utf-8"))
        load = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "load")
        queries = [(call, sql) for call, sql in sql_calls("app/announcements.py")
                   if load.lineno < call.lineno < load.end_lineno and
                   "FROM items i LEFT JOIN announcement_settings" in sql]

        self.assertEqual(len(queries), 1)
        sql = queries[0][1]
        self.assertTrue(has_household_predicate(sql), sql)
        for binding in (":include_expired", ":adult", ":display", ":actor"):
            self.assertIn(binding, sql)

    def test_calendar_list_resolves_member_and_calendar_filters(self):
        tree = ast.parse((ROOT / "app/calendar_service.py").read_text(encoding="utf-8"))
        load = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "load")
        queries = [(call, sql) for call, sql in sql_calls("app/calendar_service.py")
                   if load.lineno < call.lineno < load.end_lineno and
                   "FROM items i LEFT JOIN calendar_events" in sql]

        self.assertEqual(len(queries), 1)
        sql = queries[0][1]
        self.assertTrue(has_household_predicate(sql), sql)
        self.assertIn(":filter_member", sql)
        self.assertIn(":filter_calendar", sql)

    def test_chore_history_resolves_child_beneficiary_filter(self):
        tree = ast.parse((ROOT / "app/chores.py").read_text(encoding="utf-8"))
        load = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "load_dates")
        queries = [(call, sql) for call, sql in sql_calls("app/chores.py")
                   if load.lineno < call.lineno < load.end_lineno and "FROM chore_completions c" in sql
                   and "ORDER BY c.status" in sql]

        self.assertEqual(len(queries), 1)
        sql = queries[0][1]
        self.assertTrue(has_household_predicate(sql), sql)
        self.assertIn(":child", sql)
        self.assertIn(":actor", sql)

    def test_meal_and_recipe_entity_queries_resolve_with_household_ids(self):
        tree = ast.parse((ROOT / "app/meals.py").read_text(encoding="utf-8"))
        current = next(node for node in tree.body
                       if isinstance(node, ast.FunctionDef) and node.name == "current_entity")
        queries = [(call, sql) for call, sql in sql_calls("app/meals.py")
                   if current.lineno < call.lineno < current.end_lineno and "FROM items i" in sql]

        self.assertEqual(len(queries), 2)
        for call, sql in queries:
            with self.subTest(line=call.lineno):
                self.assertTrue(has_household_predicate(sql), sql)
                self.assertIn("i.id=:id", sql)

    def test_property_history_queries_resolve_with_household_predicates(self):
        tree = ast.parse((ROOT / "app/property_care.py").read_text(encoding="utf-8"))
        expected = {
            "search_maintenance_history": "FROM maintenance_history h",
            "search_vehicle_history": "FROM vehicle_services s",
        }
        for function_name, sql_fragment in expected.items():
            function = next(node for node in tree.body
                            if isinstance(node, ast.FunctionDef) and node.name == function_name)
            queries = [(call, sql) for call, sql in sql_calls("app/property_care.py")
                       if function.lineno < call.lineno < function.end_lineno and sql_fragment in sql]
            with self.subTest(function=function_name):
                self.assertEqual(len(queries), 1)
                self.assertTrue(has_household_predicate(queries[0][1]), queries[0][1])

    def test_inventory_load_queries_resolve_as_household_scoped_location_filters(self):
        tree = ast.parse((ROOT / "app/inventory.py").read_text(encoding="utf-8"))
        load = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "load")
        statements = [(call, sql) for call, sql in sql_calls("app/inventory.py")
                      if load.lineno < call.lineno < load.end_lineno and
                      re.search(r"\b(?:FROM\s+items|FROM\s+stock_movements)\b", sql, re.IGNORECASE)]

        self.assertEqual(len(statements), 2)
        for call, sql in statements:
            with self.subTest(line=call.lineno):
                self.assertTrue(has_household_predicate(sql), sql)
                self.assertRegex(sql, r"s\.location\s*=\s*:location\b")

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
