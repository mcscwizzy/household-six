"""Fail-closed checks for shared and specialized write dispatchers."""
import asyncio
import ast
import json
import re
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch

from app import permissions, server
from app.mutations import DomainError


# Each direct API GET route is paired with the live HTTP regression that
# exercises its tenant/member boundary or explicitly global/session-bound
# behavior. This inventory makes new
# direct reads require an explicit scope-test review alongside their role gate.
DIRECT_READ_SCOPE_TESTS = {
    "invitations_read": ("test_cross_household_specialized_collections_and_aggregates_are_scoped",),
    "parent_pin_status_read": ("test_cross_household_profile_and_parent_pin_writes_stay_in_actor_home",),
    "notifications_read": (
        "test_cross_household_specialized_collections_and_aggregates_are_scoped",
        "test_notification_read_and_reminder_cancel_are_scoped_to_the_member",
    ),
    "shopping_read": ("test_cross_household_api_cannot_read_or_modify_identified_records",),
    "calendar_read": (
        "test_cross_household_http_scopes_calendar_property_budget_and_emergency_records",
        "test_foreign_household_cannot_mutate_recurring_calendar_objects",
        "test_cross_household_specialized_collections_and_aggregates_are_scoped",
        "test_calendar_occurrence_and_future_edit_scopes",
    ),
    "calendars_read": ("test_cross_household_specialized_collections_and_aggregates_are_scoped",),
    "calendar_export": ("test_cross_household_specialized_collections_and_aggregates_are_scoped",),
    "calendar.subscription.list": ("test_provider_accounts_and_disconnects_are_scoped_to_the_request_household",),
    "calendar.provider.callback": ("test_google_provider_oauth_is_adult_only_one_use_and_session_bound",),
    "calendar.provider.calendars": ("test_provider_accounts_and_disconnects_are_scoped_to_the_request_household",),
    "calendar.subscription.conflicts": ("test_bidirectional_caldav_creation_requires_a_separate_default_off_flag",),
    "dashboard_read": (
        "test_cross_household_planner_collection_reads_hide_all_foreign_records",
        "test_cross_household_specialized_collections_and_aggregates_are_scoped",
    ),
    "dashboard_preferences_read": ("test_today_preferences_are_persistent_versioned_and_self_scoped",),
    "wall_display_preferences_read": (
        "test_wall_display_preferences_are_shared_and_role_protected",
        "test_cross_household_specialized_collections_and_aggregates_are_scoped",
    ),
    "chores_read": ("test_cross_household_planner_collection_reads_hide_all_foreign_records",),
    "chore_history_read": ("test_cross_household_planner_collection_reads_hide_all_foreign_records",),
    "rewards_read": ("test_cross_household_planner_collection_reads_hide_all_foreign_records",),
    "recipes_read": ("test_cross_household_planner_collection_reads_hide_all_foreign_records",),
    "meals_read": ("test_cross_household_planner_collection_reads_hide_all_foreign_records",),
    "six_read": ("test_six_proposal_edit_is_adult_only_and_confirmation_uses_edited_version",),
    "inventory_read": ("test_cross_household_http_scopes_calendar_property_budget_and_emergency_records",),
    "inventory_history_read": ("test_cross_household_http_scopes_calendar_property_budget_and_emergency_records",),
    "maintenance_templates_read": ("test_property_care_http_permissions_schedules_and_vehicle_history",),
    "maintenance_read": (
        "test_cross_household_http_scopes_calendar_property_budget_and_emergency_records",
    ),
    "maintenance_history_read": ("test_cross_household_specialized_collections_and_aggregates_are_scoped",),
    "vehicles_read": ("test_cross_household_http_scopes_calendar_property_budget_and_emergency_records",),
    "vehicle_history_read": ("test_cross_household_specialized_collections_and_aggregates_are_scoped",),
    "budget_read": ("test_cross_household_specialized_collections_and_aggregates_are_scoped",),
    "budget_range_report": ("test_cross_household_specialized_collections_and_aggregates_are_scoped",),
    "budget_export": ("test_cross_household_specialized_collections_and_aggregates_are_scoped",),
    "devotional_read": ("test_cross_household_specialized_collections_and_aggregates_are_scoped",),
    "emergency_read": ("test_cross_household_http_scopes_calendar_property_budget_and_emergency_records",),
    "document_targets_read": ("test_document_record_and_file_access_are_household_and_role_scoped",),
    "documents_read": ("test_document_record_and_file_access_are_household_and_role_scoped",),
    "document_preview": ("test_document_record_and_file_access_are_household_and_role_scoped",),
    "document_download": ("test_document_record_and_file_access_are_household_and_role_scoped",),
    "photos_read": ("test_photo_record_and_file_access_are_household_and_role_scoped",),
    "photos_display_read": ("test_photo_record_and_file_access_are_household_and_role_scoped",),
    "photo_thumbnail": ("test_photo_record_and_file_access_are_household_and_role_scoped",),
    "photo_image": ("test_photo_record_and_file_access_are_household_and_role_scoped",),
    "announcements_read": ("test_cross_household_planner_collection_reads_hide_all_foreign_records",),
    "habits_read": ("test_cross_household_planner_collection_reads_hide_all_foreign_records",),
    "allowance_read": ("test_cross_household_planner_collection_reads_hide_all_foreign_records",),
}


# The shared read dispatcher serves several paths whose authorization and
# household predicates live in RequestContext.read(). Keep these separate from
# direct FastAPI handlers so adding a dispatcher path requires live scope review.
READ_API_SCOPE_TESTS = {
    "/api/me": ("test_cross_household_profile_and_parent_pin_writes_stay_in_actor_home",),
    "/api/members": ("test_cross_household_specialized_collections_and_aggregates_are_scoped",),
    "/api/items": ("test_cross_household_shared_item_projections_cover_every_kind",),
    "/api/summary": ("test_cross_household_planner_collection_reads_hide_all_foreign_records",),
    "/api/events": ("test_household_sse_fanout_and_revision_replay_are_isolated",),
    "/api/sessions": ("test_cross_household_specialized_collections_and_aggregates_are_scoped",),
}


DIRECT_POST_READ_SCOPE_TESTS = {
    "budget_archive_search": ("test_budget_http_is_adult_only_and_csv_is_authorized",),
    "documents_search": ("test_document_record_and_file_access_are_household_and_role_scoped",),
    "photos_search": ("test_photo_record_and_file_access_are_household_and_role_scoped",),
}


DIRECT_TARGET_WRITE_SCOPE_TESTS = {
    "reminders.update": ("test_cross_household_reminder_review_and_habit_writes_are_hidden",),
    "chore.review": ("test_cross_household_reminder_review_and_habit_writes_are_hidden",),
    "reward.request": ("test_cross_household_reminder_review_and_habit_writes_are_hidden",),
    "reward.review": ("test_cross_household_reminder_review_and_habit_writes_are_hidden",),
    "habit.check": ("test_cross_household_reminder_review_and_habit_writes_are_hidden",),
    "meal.groceries": ("test_foreign_household_cannot_generate_groceries_into_another_household_list",),
    "recipe.favorite": ("test_foreign_household_cannot_change_recipe_favorite_over_http",),
    "six.decision": ("test_six_proposal_edit_is_adult_only_and_confirmation_uses_edited_version",),
    "six.proposal.update": ("test_six_proposal_edit_is_adult_only_and_confirmation_uses_edited_version",),
    "members.profile.update": ("test_account_management_write_routes_enforce_role_and_household_scope_over_http",),
    "members.status.update": ("test_account_management_write_routes_enforce_role_and_household_scope_over_http",),
    "members.password.reset": ("test_account_management_write_routes_enforce_role_and_household_scope_over_http",),
    "sessions.revoke": ("test_account_management_write_routes_enforce_role_and_household_scope_over_http",),
    "invitations.revoke": ("test_account_management_write_routes_enforce_role_and_household_scope_over_http",),
    "profiles.switch": ("test_invitation_claim_and_parent_pin_managed_profile_switch",),
    "devotional.update": ("test_cross_household_devotional_mutations_are_hidden",),
    "devotional.archive": ("test_cross_household_devotional_mutations_are_hidden",),
    "devotional.plan.update": ("test_cross_household_devotional_mutations_are_hidden",),
    "devotional.plan.archive": ("test_cross_household_devotional_mutations_are_hidden",),
    "devotional.plan.reminder": ("test_cross_household_devotional_mutations_are_hidden",),
    "devotional.progress": ("test_cross_household_devotional_mutations_are_hidden",),
    "devotional.note": ("test_cross_household_devotional_mutations_are_hidden",),
    "prayer.update": ("test_cross_household_devotional_mutations_are_hidden",),
    "prayer.archive": ("test_cross_household_devotional_mutations_are_hidden",),
    "prayer.answer": ("test_cross_household_devotional_mutations_are_hidden",),
}


# These household-owned creation and collection operations need a positive
# request authenticated in a second household. Existing negative edit tests
# do not establish that an insert is bound to its caller's household.
DOMAIN_WRITE_SCOPE_TESTS = {
    "calendar.import": ("test_foreign_household_can_create_domain_records_in_its_own_scope",),
    "calendar.collection.create": ("test_foreign_household_can_create_domain_records_in_its_own_scope",),
    "chore.routines.order": ("test_foreign_household_can_create_domain_records_in_its_own_scope",),
    "chore.create": ("test_foreign_household_can_create_domain_records_in_its_own_scope",),
    "reward.create": ("test_foreign_household_can_create_domain_records_in_its_own_scope",),
    "recipe.create": ("test_foreign_household_can_create_domain_records_in_its_own_scope",),
    "meal.create": ("test_foreign_household_can_create_domain_records_in_its_own_scope",),
    "six.enqueue": ("test_foreign_household_can_create_domain_records_in_its_own_scope",),
    "budget.income.record": ("test_foreign_household_can_create_domain_records_in_its_own_scope",),
    "budget.bill.create": ("test_foreign_household_can_create_domain_records_in_its_own_scope",),
    "budget.expense.create": ("test_foreign_household_can_create_domain_records_in_its_own_scope",),
    "budget.target.create": ("test_foreign_household_can_create_domain_records_in_its_own_scope",),
    "budget.goal.create": ("test_foreign_household_can_create_domain_records_in_its_own_scope",),
    "emergency.create": ("test_foreign_household_can_create_domain_records_in_its_own_scope",),
    "inventory.create": ("test_foreign_household_can_create_domain_records_in_its_own_scope",),
    "announcement.create": ("test_foreign_household_can_create_domain_records_in_its_own_scope",),
    "announcement.ack": ("test_foreign_household_can_create_domain_records_in_its_own_scope",),
    "habit.create": ("test_foreign_household_can_create_domain_records_in_its_own_scope",),
    "allowance.record": ("test_foreign_household_can_create_domain_records_in_its_own_scope",),
    "allowance.schedule.create": ("test_foreign_household_can_create_domain_records_in_its_own_scope",),
}


# The shared request dispatcher also owns household-scoped writes and POST
# reads whose routes are not represented by a named domain-write operation.
# Track those concrete method/path pairs separately from public setup, login,
# invitation redemption, logout and self-password operations.
DISPATCHED_WRITE_SCOPE_TESTS = {
    ("POST", "/api/items"): ("test_cross_household_api_cannot_read_or_modify_identified_records",),
    ("POST", "/api/items/{item_id}/complete"): (
        "test_cross_household_api_cannot_read_or_modify_identified_records",
    ),
    ("POST", "/api/members"): (
        "test_account_management_write_routes_enforce_role_and_household_scope_over_http",
    ),
    ("POST", "/api/sessions/list"): (
        "test_account_management_write_routes_enforce_role_and_household_scope_over_http",
    ),
    ("POST", "/api/members/managed-child"): (
        "test_invitation_claim_and_parent_pin_managed_profile_switch",
    ),
    ("PUT", "/api/parent-pin"): ("test_invitation_claim_and_parent_pin_managed_profile_switch",),
    ("POST", "/api/invitations"): (
        "test_account_management_write_routes_enforce_role_and_household_scope_over_http",
    ),
    ("POST", "/api/reminders"): (
        "test_cross_household_reminder_review_and_habit_writes_are_hidden",
    ),
    ("DELETE", "/api/reminders/{reminder_id}"): (
        "test_notification_read_and_reminder_cancel_are_scoped_to_the_member",
    ),
    ("POST", "/api/notifications/{notification_id}/read"): (
        "test_notification_read_and_reminder_cancel_are_scoped_to_the_member",
    ),
    ("PUT", "/api/notifications/preferences"): (
        "test_notification_preferences_are_member_scoped_and_display_cannot_change_them",
    ),
    ("PUT", "/api/dashboard/preferences"): (
        "test_today_preferences_are_persistent_versioned_and_self_scoped",
    ),
    ("PUT", "/api/dashboard/display-preferences"): (
        "test_wall_display_preferences_are_shared_and_role_protected",
    ),
}


# These dispatcher endpoints establish identity through one-time setup/login/
# invitation redemption, or operate on the authenticated session itself.
# Keep them explicit so a new dispatcher route cannot silently inherit an
# authentication-flow exception.
AUTHENTICATION_FLOW_WRITE_API_EXCEPTIONS = {
    ("POST", "/api/setup"),
    ("POST", "/api/login"),
    ("POST", "/api/logout"),
    ("POST", "/api/password"),
    ("POST", "/api/invitations/redeem"),
}


DIRECT_HANDLER_SCOPE_TESTS = {
    "calendar.provider.connect": ("test_google_provider_oauth_is_adult_only_one_use_and_session_bound",),
    "calendar.provider.disconnect": ("test_provider_accounts_and_disconnects_are_scoped_to_the_request_household",),
    "calendar.subscription.create": (
        "test_calendar_subscriptions_are_default_off_and_feature_enabled_routes_are_scoped",
        "test_caldav_routes_require_explicit_enablement_and_hide_credentials",
    ),
    "calendar.subscription.discover": ("test_caldav_routes_require_explicit_enablement_and_hide_credentials",),
    "calendar.subscription.sync": (
        "test_calendar_subscriptions_are_default_off_and_feature_enabled_routes_are_scoped",
        "test_caldav_routes_require_explicit_enablement_and_hide_credentials",
    ),
    "calendar.subscription.conflict.resolve": (
        "test_bidirectional_caldav_creation_requires_a_separate_default_off_flag",
    ),
    "calendar.subscription.delete": ("test_calendar_subscriptions_are_default_off_and_feature_enabled_routes_are_scoped",),
    "document.create": ("test_document_record_and_file_access_are_household_and_role_scoped",),
    "photo.preferences.update": ("test_photo_record_and_file_access_are_household_and_role_scoped",),
    "photo.create": ("test_photo_record_and_file_access_are_household_and_role_scoped",),
}


# A few older HTTP regressions create their second owner directly instead of
# using setup_foreign_owner(). Keep the logged-in client explicit for those
# tests so their route requests can still be tied to the foreign household.
MANUAL_SECOND_HOUSEHOLD_CLIENTS = {
    "test_cross_household_api_cannot_read_or_modify_identified_records": ("second",),
    "test_cross_household_http_scopes_calendar_property_budget_and_emergency_records": ("second",),
    "test_cross_household_planner_collection_reads_hide_all_foreign_records": ("foreign",),
    "test_six_proposal_edit_is_adult_only_and_confirmation_uses_edited_version": ("other",),
}


def _scope_route_path_chunks(path):
    return tuple(chunk.rstrip("/") for chunk in re.split(r"\{[^{}]+\}", path) if chunk.strip("/"))


def _scope_route_matches_http_path(route_path, request_path):
    if not isinstance(route_path, str) or not isinstance(request_path, str):
        return False
    path = request_path.split("?", 1)[0].split("#", 1)[0]
    pattern = re.sub(r"\\\{[^{}]+\\\}", r"[^/]+", re.escape(route_path))
    return re.fullmatch(pattern, path) is not None


def _scope_test_http_requests(function_node, *, include_client=False):
    """Return static HTTP calls, optionally retaining each request's client name."""
    scopes = []
    scope_parents = {}
    scope_values = {}

    def collect_scope(scope, parent=None):
        scopes.append(scope)
        scope_parents[scope] = parent
        scope_values[scope] = {"assignments": {}, "loops": {}}
        values = scope_values[scope]

        def visit(node):
            if node is not scope and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    collect_scope(node, scope)
                return
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        values["assignments"].setdefault(target.id, []).append(node.value)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                values["assignments"].setdefault(node.target.id, []).append(node.value)
            elif isinstance(node, (ast.For, ast.AsyncFor)):
                targets = node.target.elts if isinstance(node.target, (ast.Tuple, ast.List)) else [node.target]
                iterable = node.iter
                if isinstance(node.target, (ast.Tuple, ast.List)) and isinstance(iterable, (ast.Tuple, ast.List)):
                    columns = [[] for _ in targets]
                    for row_index, row in enumerate(iterable.elts):
                        if isinstance(row, (ast.Tuple, ast.List)) and len(row.elts) == len(targets):
                            for index, cell in enumerate(row.elts):
                                columns[index].append((cell, ((id(node), row_index),)))
                    for index, target in enumerate(targets):
                        if isinstance(target, ast.Name) and columns[index]:
                            values["loops"].setdefault(target.id, []).extend(columns[index])
                else:
                    for target in targets:
                        if isinstance(target, ast.Name):
                            expressions = iterable.elts if isinstance(iterable, (ast.Tuple, ast.List)) else (iterable,)
                            values["loops"].setdefault(target.id, []).extend(
                                (expression, ((id(node), row_index),))
                                for row_index, expression in enumerate(expressions)
                            )
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        collect_scope(child, scope)
                    continue
                visit(child)

        for statement_node in scope.body:
            visit(statement_node)

    collect_scope(function_node)

    def nodes_in_scope(scope):
        yield scope
        for child in ast.iter_child_nodes(scope):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                continue
            yield from nodes_in_scope(child)

    def _function_parameter(scope, name):
        arguments = (scope.args.posonlyargs + scope.args.args + scope.args.kwonlyargs)
        for index, argument in enumerate(arguments):
            if argument.arg == name:
                return index, argument
        return None

    def _local_call_arguments(scope, function_name, index, parameter_name):
        for node in nodes_in_scope(scope):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
                continue
            if node.func.id != function_name:
                continue
            argument = node.args[index] if index < len(node.args) else None
            for keyword in node.keywords:
                if keyword.arg == parameter_name:
                    argument = keyword.value
            if argument is not None:
                yield argument

    def merge_contexts(left, right):
        merged = dict(left)
        for loop_id, row_index in right:
            if loop_id in merged and merged[loop_id] != row_index:
                return None
            merged[loop_id] = row_index
        return tuple(sorted(merged.items()))

    def static_paths(node, scope, seen=frozenset()):
        if node is None:
            return []
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return [(node.value, ())]
        if isinstance(node, ast.JoinedStr):
            combinations = [("", ())]
            for part in node.values:
                if isinstance(part, ast.Constant) and isinstance(part.value, str):
                    choices = [(part.value, ())]
                elif isinstance(part, ast.FormattedValue):
                    choices = static_paths(part.value, scope, seen) or [("{value}", ())]
                else:
                    choices = [("{value}", ())]
                combinations = [
                    (prefix + choice, merged)
                    for prefix, left_context in combinations
                    for choice, right_context in choices
                    if (merged := merge_contexts(left_context, right_context)) is not None
                ]
            return combinations
        if isinstance(node, ast.Name):
            key = (id(scope), node.id)
            if key in seen:
                return []
            local = scope_values[scope]
            expressions = [(expression, ()) for expression in local["assignments"].get(node.id, [])]
            expressions.extend(local["loops"].get(node.id, []))
            if expressions:
                return [
                    (path, merged)
                    for expression, binding_context in expressions
                    for path, value_context in static_paths(expression, scope, seen | {key})
                    if (merged := merge_contexts(binding_context, value_context)) is not None
                ]
            parameter = _function_parameter(scope, node.id)
            parent = scope_parents[scope]
            if parameter and parent:
                index, _argument = parameter
                return [path for expression in _local_call_arguments(parent, scope.name, index, node.id)
                        for path in static_paths(expression, parent, seen | {key})]
            return []
        if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
            return [path for item in node.elts for path in static_paths(item, scope, seen)]
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left = static_paths(node.left, scope, seen) or [("", ())]
            right = static_paths(node.right, scope, seen) or [("", ())]
            return [
                (first + second, merged)
                for first, left_context in left
                for second, right_context in right
                if (merged := merge_contexts(left_context, right_context)) is not None
            ]
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute) and node.func.attr in {"format", "replace"}:
                return static_paths(node.func.value, scope, seen)
            if isinstance(node.func, ast.Attribute) and node.func.attr == "Request" and node.args:
                return static_paths(node.args[0], scope, seen)
        return []

    def static_names(node, scope, seen=frozenset()):
        if node is None:
            return []
        if isinstance(node, ast.Name):
            key = (id(scope), node.id)
            if key in seen:
                return [node.id]
            local = scope_values[scope]
            expressions = [(expression, ()) for expression in local["assignments"].get(node.id, [])]
            expressions.extend(local["loops"].get(node.id, []))
            resolved = [
                name
                for expression, _binding_context in expressions
                for name in static_names(expression, scope, seen | {key})
            ]
            if resolved:
                return resolved
            parameter = _function_parameter(scope, node.id)
            parent = scope_parents[scope]
            if parameter and parent:
                index, _argument = parameter
                names = [
                    name
                    for expression in _local_call_arguments(parent, scope.name, index, node.id)
                    for name in static_names(expression, parent, seen | {key})
                ]
                if names:
                    return names
            return [node.id]
        if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
            return [name for item in node.elts for name in static_names(item, scope, seen)]
        return []

    def static_request_methods(node, scope, seen=frozenset()):
        """Resolve urllib Request methods through local variables and helper parameters."""
        if isinstance(node, ast.Name):
            key = (id(scope), node.id)
            if key in seen:
                return []
            local = scope_values[scope]
            expressions = [expression for expression in local["assignments"].get(node.id, [])]
            expressions.extend(expression for expression, _context in local["loops"].get(node.id, []))
            if expressions:
                return [
                    method
                    for expression in expressions
                    for method in static_request_methods(expression, scope, seen | {key})
                ]
            parameter = _function_parameter(scope, node.id)
            parent = scope_parents[scope]
            if parameter and parent:
                index, _argument = parameter
                return [
                    method
                    for expression in _local_call_arguments(parent, scope.name, index, node.id)
                    for method in static_request_methods(expression, parent, seen | {key})
                ]
            return []
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute) and node.func.attr == "Request":
                explicit = next((keyword.value for keyword in node.keywords if keyword.arg == "method"), None)
                if explicit is not None:
                    return [method.upper() for method, _context in static_paths(explicit, scope)
                            if isinstance(method, str)]
                data = next((keyword.value for keyword in node.keywords if keyword.arg == "data"), None)
                if data is None and len(node.args) > 1:
                    data = node.args[1]
                return ["GET" if data is None or (isinstance(data, ast.Constant) and data.value is None)
                        else "POST"]
        return ["GET"]

    def rendered_call(method, path, client):
        if include_client:
            return ((method, path, client),) if client is not None else ()
        return ((method, path),)

    def method_for_request(call, scope, *, request_status=False):
        explicit = next((keyword.value for keyword in call.keywords if keyword.arg == "method"), None)
        if explicit is not None:
            methods = static_paths(explicit, scope)
            return [(method.upper(), context) for method, context in methods if isinstance(method, str)]
        if request_status:
            return [("GET", ())]
        data = call.args[2] if len(call.args) > 2 else None
        if data is None or (isinstance(data, ast.Constant) and data.value is None):
            return [("GET", ())]
        return [("POST", ())]

    requests = []
    for scope in scopes:
        for node in nodes_in_scope(scope):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name)
                    and func.value.id == "self" and func.attr in {"request", "request_status"}):
                if len(node.args) > 1:
                    clients = static_names(node.args[0], scope) if include_client else [None]
                    requests.extend(call
                                    for method, method_context in method_for_request(
                                        node, scope, request_status=func.attr == "request_status")
                                    for path, path_context in static_paths(node.args[1], scope)
                                    for client in clients
                                    for call in rendered_call(method, path, client)
                                    if merge_contexts(method_context, path_context) is not None)
            elif isinstance(func, ast.Attribute) and func.attr == "open" and node.args:
                clients = static_names(func.value, scope) if include_client else [None]
                requests.extend(call
                                for method in static_request_methods(node.args[0], scope)
                                for path, _context in static_paths(node.args[0], scope)
                                for client in clients
                                for call in rendered_call(method, path, client))
            elif isinstance(func, ast.Attribute) and func.attr == "Request" and node.args:
                clients = [] if include_client else [None]
                requests.extend(call
                                for method, method_context in method_for_request(node, scope)
                                for path, path_context in static_paths(node.args[0], scope)
                                for client in clients
                                for call in rendered_call(method, path, client)
                                if merge_contexts(method_context, path_context) is not None)
    return tuple(requests)


def _scope_test_foreign_clients(function_node, test_name):
    clients = set()
    for call in ast.walk(function_node):
        if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                and call.func.attr == "setup_foreign_owner" and call.args
                and isinstance(call.args[0], ast.Name)):
            clients.add(call.args[0].id)

    manual_candidates = set(MANUAL_SECOND_HOUSEHOLD_CLIENTS.get(test_name, ()))
    if manual_candidates:
        login_clients = {
            client for method, path, client in _scope_test_http_requests(function_node, include_client=True)
            if method == "POST" and path.split("?", 1)[0] == "/api/login"
        }
        clients.update(manual_candidates & login_clients)
    return clients


def _scope_test_foreign_http_requests(function_node, test_name):
    foreign_clients = _scope_test_foreign_clients(function_node, test_name)
    return tuple(
        (method, path)
        for method, path, client in _scope_test_http_requests(function_node, include_client=True)
        if client in foreign_clients
    )


class DomainWriteAuthorizationTest(unittest.TestCase):
    def test_route_path_chunks_require_all_static_segments(self):
        chunks = globals().get("_scope_route_path_chunks")
        self.assertIsNotNone(chunks, "scope route path chunk extraction is missing")
        self.assertEqual(chunks("/api/calendar/{event_id}/conflicts/{job_id}/resolve"),
                         ("/api/calendar", "/conflicts", "/resolve"))
        self.assertEqual(chunks("/api/notifications"), ("/api/notifications",))

    def test_http_route_match_requires_exact_static_path_and_accepts_parameters(self):
        matches = globals().get("_scope_route_matches_http_path")
        self.assertIsNotNone(matches, "scope route path matcher is missing")
        self.assertTrue(matches("/api/calendar", "/api/calendar?from=2035-04-01"))
        self.assertFalse(matches("/api/calendar", "/api/calendar/export"))
        self.assertTrue(matches("/api/calendar/{event_id}/conflicts/{job_id}/resolve",
                                "/api/calendar/{value}/conflicts/{value}/resolve"))

    def test_scope_http_paths_follow_get_path_loops_and_request_objects(self):
        source = '''
def test_scope(self):
    paths = ("/api/chores", f"/api/chores/history?from={today}")
    for path in paths:
        self.request(client, path)
    export = urllib.request.Request(self.base + "/api/calendar/export")
    client.open(export)
'''
        function = ast.parse(source).body[0]
        requests = _scope_test_http_requests(function)
        self.assertIn(("GET", "/api/chores"), requests)
        self.assertIn(("GET", "/api/chores/history?from={value}"), requests)
        self.assertIn(("GET", "/api/calendar/export"), requests)

    def test_scope_http_requests_preserve_urllib_request_methods_and_clients(self):
        source = '''
def test_scope(self):
    owner = self.client()
    foreign = self.client()
    request = urllib.request.Request(self.base + "/api/documents", b"payload", method="POST")
    foreign.open(request)
    owner.open(urllib.request.Request(self.base + "/api/photos", b"payload", method="PUT"))
'''
        function = ast.parse(source).body[0]
        requests = _scope_test_http_requests(function, include_client=True)
        self.assertIn(("POST", "/api/documents", "foreign"), requests)
        self.assertIn(("PUT", "/api/photos", "owner"), requests)

    def test_scope_http_paths_follow_nested_request_helper_arguments(self):
        source = '''
def test_scope(self):
    invitations_path = "/api/invitations"
    def write(client, path, fields, method="POST"):
        return self.request(client, path, fields, method=method)
    for path, fields, method in (
        (f"/api/devotional/{entry_id}", {}, "PUT"),
        (f"{invitations_path}/{invitation_id}", {}, "DELETE"),
    ):
        write(client, path, fields, method)
'''
        function = ast.parse(source).body[0]
        requests = _scope_test_http_requests(function)
        self.assertIn(("PUT", "/api/devotional/{value}"), requests)
        self.assertIn(("DELETE", "/api/invitations/{value}"), requests)

    def test_scope_http_inventory_preserves_the_requesting_client(self):
        source = '''
def test_scope(self):
    owner, foreign = self.client(), self.client()
    def read(client, path):
        return self.request(client, path)
    read(foreign, "/api/calendar")
    export = urllib.request.Request(self.base + "/api/documents/export")
    foreign.open(export)
'''
        function = ast.parse(source).body[0]
        requests = _scope_test_http_requests(function, include_client=True)
        self.assertIn(("GET", "/api/calendar", "foreign"), requests)
        self.assertIn(("GET", "/api/documents/export", "foreign"), requests)

    def test_scope_inventory_rejects_a_same_household_request_as_foreign_evidence(self):
        owner_only_source = '''
def test_scope(self):
    owner, foreign = self.client(), self.client()
    foreign_auth = self.setup_foreign_owner(foreign)
    self.request(owner, "/api/calendar")
'''
        source = '''
def test_scope(self):
    owner, foreign = self.client(), self.client()
    foreign_auth = self.setup_foreign_owner(foreign)
    self.request(foreign, "/api/calendar")
'''
        owner_only = ast.parse(owner_only_source).body[0]
        function = ast.parse(source).body[0]
        self.assertNotIn(("GET", "/api/calendar"),
                         _scope_test_foreign_http_requests(owner_only, owner_only.name))
        self.assertIn(("GET", "/api/calendar"),
                      _scope_test_foreign_http_requests(function, function.name))

    def test_scope_http_paths_do_not_cross_pair_methods_from_other_loop_rows(self):
        source = '''
def test_scope(self):
    def write(client, path, fields, method):
        return self.request(client, path, fields, method=method)
    for path, fields, method in (
        ("/api/only-get", {}, "GET"),
        ("/api/only-post", {}, "POST"),
    ):
        write(client, path, fields, method)
'''
        function = ast.parse(source).body[0]
        requests = _scope_test_http_requests(function)
        self.assertIn(("GET", "/api/only-get"), requests)
        self.assertIn(("POST", "/api/only-post"), requests)
        self.assertNotIn(("POST", "/api/only-get"), requests)
        self.assertNotIn(("GET", "/api/only-post"), requests)

    def test_scope_http_paths_do_not_guess_unknown_explicit_methods(self):
        source = '''
def test_scope(self):
    def write(client, path, fields, method):
        return self.request(client, path, fields, method=method)
    write(client, "/api/only-put", {}, selected_method)
'''
        function = ast.parse(source).body[0]
        requests = _scope_test_http_requests(function)
        self.assertNotIn(("POST", "/api/only-put"), requests)
        self.assertNotIn(("GET", "/api/only-put"), requests)

    def test_recipe_unit_module_is_available_through_the_static_allowlist(self):
        response = server.static("recipe-units.js")
        self.assertEqual(response.media_type, "text/javascript")
        self.assertEqual(Path(response.path).name, "recipe-units.js")

    def test_specialized_write_routes_have_explicit_role_permission_gates(self):
        specialized = {
            "members.profile.update", "members.status.update", "members.password.reset",
            "sessions.revoke", "sessions.list.household", "members.managed.create",
            "invitations.create", "invitations.revoke", "parent-pin.update", "profiles.switch",
            "reminders.create", "reminders.cancel", "reminders.update",
            "notifications.preferences.update", "notifications.read",
            "dashboard.preferences.update.self", "display.preferences.update",
        }
        general_dispatch_paths = {
            "/api/setup", "/api/login", "/api/logout", "/api/items", "/api/items/{item_id}/complete",
            "/api/members", "/api/password",
        }
        direct_routes = {
            route.name for route in server.app.routes
            if route.endpoint is server.write_api and route.name not in {"write_api", "invitations.redeem"}
        }
        unnamed_routes = {
            route.path for route in server.app.routes
            if route.endpoint is server.write_api and route.name == "write_api"
        }
        self.assertEqual(unnamed_routes, general_dispatch_paths)
        self.assertEqual(direct_routes, specialized)

    def test_specialized_write_permission_matrix_fails_closed_by_role(self):
        cases = (
            ("members.profile.update", "actor-id", {"targetId": "actor-id"}, {"owner", "admin", "adult", "child"}),
            ("members.profile.update", "actor-id", {"targetId": "target-id"}, {"owner", "admin"}),
            ("members.status.update", "child", {"targetId": "child", "disabled": True}, {"owner", "admin"}),
            ("members.password.reset", "child", {"targetId": "child", "newPassword": "a sufficiently long test password"}, {"owner", "admin"}),
            ("sessions.list.household", "child", {}, {"owner", "admin", "adult", "child"}),
            ("sessions.list.household", "actor-id", {"targetId": "target-id"}, {"owner", "admin"}),
            ("sessions.revoke", "child", {"deviceId": "device"}, {"owner", "admin", "adult", "child"}),
            ("members.managed.create", "owner", {}, {"owner", "admin"}),
            ("invitations.create", "owner", {"role": "child"}, {"owner", "admin"}),
            ("invitations.revoke", "owner", {}, {"owner", "admin"}),
            ("parent-pin.update", "owner", {"pin": "539182"}, {"owner", "admin", "adult"}),
            ("profiles.switch", "owner", {"targetId": "managed-child"}, {"owner", "admin", "adult"}),
            ("profiles.switch", "actor-id", {"returnToParent": True}, {"child"}),
            ("reminders.create", "child", {}, {"owner", "admin", "adult", "child"}),
            ("reminders.update", "child", {}, {"owner", "admin", "adult", "child"}),
            ("reminders.cancel", "child", {}, {"owner", "admin", "adult", "child"}),
            ("notifications.preferences.update", "child", {}, {"owner", "admin", "adult", "child"}),
            ("notifications.read", "child", {}, {"owner", "admin", "adult", "child"}),
            ("dashboard.preferences.update.self", "child", {}, {"owner", "admin", "adult", "child"}),
            ("display.preferences.update", "owner", {}, {"owner", "admin", "adult"}),
        )

        for operation, actor_role, data, allowed_roles in cases:
            for role in permissions.ROLE_PERMISSIONS:
                actor = {"id": actor_role, "role": role}
                with self.subTest(operation=operation, role=role, data=data):
                    if role in allowed_roles:
                        server.enforce_specialized_write_permission(operation, actor, data)
                    else:
                        with self.assertRaises(DomainError) as denied:
                            server.enforce_specialized_write_permission(operation, actor, data)
                        self.assertEqual(denied.exception.status, 403)

        with self.assertRaises(DomainError) as unknown_role:
            server.enforce_specialized_write_permission(
                "notifications.read", {"id": "actor-id", "role": "unknown"}, {},
            )
        self.assertEqual(unknown_role.exception.status, 403)

    def test_specialized_write_gate_accepts_the_authenticated_sqlite_row_shape(self):
        connection = sqlite3.connect(":memory:")
        self.addCleanup(connection.close)
        connection.row_factory = sqlite3.Row
        actor = connection.execute("SELECT 'member-id' AS id, 'child' AS role").fetchone()
        server.enforce_specialized_write_permission("notifications.read", actor, {})

    def test_unknown_specialized_write_operation_fails_closed(self):
        for role in permissions.ROLE_PERMISSIONS:
            with self.subTest(role=role):
                with self.assertRaises(DomainError) as denied:
                    server.enforce_specialized_write_permission(
                        "future.unmapped.specialized.write", {"id": "actor", "role": role}, {},
                    )
                self.assertEqual(denied.exception.status, 403)

        # The named shared dispatcher owns its own operation-level permission map.
        server.enforce_specialized_write_permission("write_api", {"id": "actor", "role": "adult"}, {})

    def test_every_non_public_api_route_uses_a_server_authentication_guard(self):
        public_routes = {
            ("GET", "/api/health"),
            ("GET", "/api/setup-state"),
            ("GET", "/api/me"),
            ("POST", "/api/setup"),
            ("POST", "/api/login"),
            ("POST", "/api/invitations/redeem"),
        }
        protected_routes = []
        for route in server.app.routes:
            path = getattr(route, "path", "")
            if not path.startswith("/api/"):
                continue
            for method in set(getattr(route, "methods", ()) or ()) & {"GET", "POST", "PUT", "PATCH", "DELETE"}:
                if (method, path) in public_routes:
                    continue
                endpoint = route.endpoint
                names = set(getattr(getattr(endpoint, "__code__", None), "co_names", ()))
                guarded = endpoint in {server.read_api, server.write_api} or bool(
                    names & {"authorized", "require_permission", "domain_write", "_subscription_write_context"}
                )
                self.assertTrue(guarded, f"{method} {path} ({route.name}) has no visible auth guard")
                protected_routes.append((method, path))

        self.assertGreater(len(protected_routes), 50)

    def test_every_direct_api_read_handler_has_an_explicit_role_gate(self):
        public = {("GET", "/api/health"), ("GET", "/api/setup-state"), ("GET", "/api/me")}
        direct_reads = []
        for route in server.app.routes:
            path = getattr(route, "path", "")
            if not path.startswith("/api/") or route.endpoint is server.read_api:
                continue
            if "GET" not in (getattr(route, "methods", ()) or ()) or ("GET", path) in public:
                continue
            names = set(getattr(getattr(route.endpoint, "__code__", None), "co_names", ()))
            self.assertIn("require_permission", names, f"GET {path} ({route.name}) has no explicit role gate")
            direct_reads.append(("GET", path))
        self.assertGreater(len(direct_reads), 35)

    def test_every_direct_api_read_route_has_runtime_scope_test_inventory(self):
        direct_read_names = {
            route.name
            for route in server.app.routes
            if getattr(route, "path", "").startswith("/api/")
            and route.endpoint is not server.read_api
            and "GET" in (getattr(route, "methods", ()) or ())
            and ("GET", route.path) not in {
                ("GET", "/api/health"), ("GET", "/api/setup-state"), ("GET", "/api/me"),
            }
        }
        self.assertEqual(direct_read_names, set(DIRECT_READ_SCOPE_TESTS))

        runtime_test_path = Path(__file__).with_name("test_runtime.py")
        runtime_tree = ast.parse(runtime_test_path.read_text(encoding="utf-8"))
        runtime_test_class = next(
            node for node in runtime_tree.body if isinstance(node, ast.ClassDef) and node.name == "RuntimeTest"
        )
        runtime_test_names = {
            node.name for node in runtime_test_class.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_")
        }
        assigned_tests = {
            name for test_names in DIRECT_READ_SCOPE_TESTS.values() for name in test_names
        }
        self.assertTrue(all(DIRECT_READ_SCOPE_TESTS.values()))
        self.assertTrue(assigned_tests)
        self.assertLessEqual(assigned_tests, runtime_test_names)

    def test_scoped_read_route_inventories_include_a_second_household_case(self):
        runtime_test_path = Path(__file__).with_name("test_runtime.py")
        runtime_source = runtime_test_path.read_text(encoding="utf-8")
        runtime_tree = ast.parse(runtime_source)
        runtime_class = next(
            node for node in runtime_tree.body if isinstance(node, ast.ClassDef) and node.name == "RuntimeTest"
        )
        runtime_tests = {
            node.name: node for node in runtime_class.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_")
        }

        def test_has_second_household(name):
            source = ast.get_source_segment(runtime_source, runtime_tests[name]) or ""
            return bool(re.search(r"\bsetup_foreign_owner\s*\(|INSERT\s+INTO\s+households", source, re.IGNORECASE))

        def has_live_foreign_scope_case(route_path, methods, test_names):
            return any(
                test_has_second_household(name) and any(
                    method in methods
                    and _scope_route_matches_http_path(route_path, requested_path)
                    for method, requested_path in _scope_test_foreign_http_requests(
                        runtime_tests[name], name)
                )
                for name in test_names
            )

        routes_by_name = {}
        for route in server.app.routes:
            routes_by_name.setdefault(route.name, []).append(route)

        for route_name, test_names in DIRECT_READ_SCOPE_TESTS.items():
            if route_name == "maintenance_templates_read":  # Inert shared templates contain no household records.
                continue
            for route in routes_by_name[route_name]:
                self.assertTrue(
                    has_live_foreign_scope_case(route.path, {"GET"}, test_names),
                    f"GET {route.path} ({route_name}) has no mapped second-household scope case",
                )

        for route_path, test_names in READ_API_SCOPE_TESTS.items():
            self.assertTrue(
                has_live_foreign_scope_case(route_path, {"GET"}, test_names),
                f"GET {route_path} has no mapped second-household scope case",
            )

        for route_name, test_names in DIRECT_POST_READ_SCOPE_TESTS.items():
            for route in routes_by_name[route_name]:
                self.assertTrue(
                    has_live_foreign_scope_case(route.path, {"POST"}, test_names),
                    f"POST {route.path} ({route_name}) has no mapped second-household scope case",
                )

    def test_every_shared_read_dispatch_path_has_live_scope_coverage(self):
        public_paths = {"/api/health", "/api/setup-state"}
        shared_paths = {
            route.path for route in server.app.routes
            if getattr(route, "path", "").startswith("/api/")
            and route.endpoint is server.read_api
            and "GET" in (getattr(route, "methods", ()) or ())
            and route.path not in public_paths
        }
        self.assertEqual(shared_paths, set(READ_API_SCOPE_TESTS))

        runtime_path = Path(__file__).with_name("test_runtime.py")
        runtime_tree = ast.parse(runtime_path.read_text(encoding="utf-8"))
        runtime_class = next(
            node for node in runtime_tree.body if isinstance(node, ast.ClassDef) and node.name == "RuntimeTest"
        )
        runtime_tests = {
            node.name: node for node in runtime_class.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_")
        }
        for path, names in READ_API_SCOPE_TESTS.items():
            self.assertTrue(names, f"{path} has no scope-test mapping")
            for name in names:
                self.assertIn(name, runtime_tests, f"{path} points to missing test {name}")
            self.assertTrue(
                any(
                    method == "GET" and requested_path.split("?", 1)[0] == path
                    for name in names
                    for method, requested_path in _scope_test_http_requests(runtime_tests[name])
                ),
                f"{path} has no live HTTP request in its mapped scope test",
            )

    def test_scope_inventories_reference_live_http_paths(self):
        runtime_test_path = Path(__file__).with_name("test_runtime.py")
        runtime_source = runtime_test_path.read_text(encoding="utf-8")
        runtime_tree = ast.parse(runtime_source)
        runtime_test_class = next(
            node for node in runtime_tree.body if isinstance(node, ast.ClassDef) and node.name == "RuntimeTest"
        )
        runtime_test_nodes = {
            node.name: node
            for node in runtime_test_class.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_")
        }
        routes_by_name = {}
        for route in server.app.routes:
            routes_by_name.setdefault(route.name, []).append(route)

        inventories = (
            ({"GET"}, DIRECT_READ_SCOPE_TESTS),
            ({"POST"}, DIRECT_POST_READ_SCOPE_TESTS),
            ({"POST", "PUT", "PATCH", "DELETE"}, DIRECT_HANDLER_SCOPE_TESTS),
            ({"POST", "PUT", "PATCH", "DELETE"}, DIRECT_TARGET_WRITE_SCOPE_TESTS),
        )
        for methods, inventory in inventories:
            for name, test_names in inventory.items():
                matching_routes = [
                    route for route in routes_by_name.get(name, [])
                    if set(getattr(route, "methods", ()) or ()) & methods
                ]
                self.assertTrue(matching_routes, f"scope inventory route {name} is not registered")
                for route in matching_routes:
                    linked_tests = [
                        test_name for test_name in test_names
                        if any(
                            method in methods and _scope_route_matches_http_path(route.path, path)
                            for method, path in _scope_test_http_requests(runtime_test_nodes[test_name])
                        )
                    ]
                    self.assertTrue(linked_tests,
                                    f"{name} ({route.path}) has no mapped live test referencing its HTTP path")
                    if inventory in (DIRECT_HANDLER_SCOPE_TESTS, DIRECT_TARGET_WRITE_SCOPE_TESTS):
                        foreign_linked_tests = [
                            test_name for test_name in test_names
                            if any(
                                method in methods and _scope_route_matches_http_path(route.path, path)
                                for method, path in _scope_test_foreign_http_requests(
                                    runtime_test_nodes[test_name], test_name
                                )
                            )
                        ]
                        self.assertTrue(
                            foreign_linked_tests,
                            f"{name} ({route.path}) has no mapped live HTTP request from a second-household client",
                        )

        for (method, path), test_names in DISPATCHED_WRITE_SCOPE_TESTS.items():
            matching_routes = [
                route for route_group in routes_by_name.values() for route in route_group
                if method in (getattr(route, "methods", ()) or ())
                and _scope_route_matches_http_path(path, route.path)
            ]
            self.assertTrue(matching_routes, f"dispatcher scope path {method} {path} is not registered")
            for route in matching_routes:
                self.assertTrue(
                    any(
                        request_method == method and _scope_route_matches_http_path(route.path, request_path)
                        for test_name in test_names
                        for request_method, request_path in _scope_test_http_requests(
                            runtime_test_nodes[test_name]
                        )
                    ),
                    f"{method} {route.path} has no mapped live dispatcher scope request",
                )
                self.assertTrue(
                    any(
                        request_method == method and _scope_route_matches_http_path(route.path, request_path)
                        for test_name in test_names
                        for request_method, request_path in _scope_test_foreign_http_requests(
                            runtime_test_nodes[test_name], test_name
                        )
                    ),
                    f"{method} {route.path} has no mapped request from a second-household client",
                )

    def test_every_write_dispatcher_route_has_scope_coverage_or_auth_flow_exception(self):
        write_methods = {"POST", "PUT", "PATCH", "DELETE"}
        dispatcher_routes = {
            (method, route.path)
            for route in server.app.routes
            if getattr(route, "path", "").startswith("/api/") and route.endpoint is server.write_api
            for method in (getattr(route, "methods", ()) or ())
            if method in write_methods
        }
        targeted_routes = {
            (method, route.path)
            for route in server.app.routes
            if route.endpoint is server.write_api and route.name in DIRECT_TARGET_WRITE_SCOPE_TESTS
            for method in (getattr(route, "methods", ()) or ())
            if method in write_methods
        }
        reviewed = set(DISPATCHED_WRITE_SCOPE_TESTS) | targeted_routes | AUTHENTICATION_FLOW_WRITE_API_EXCEPTIONS
        self.assertEqual(dispatcher_routes, reviewed)

    def test_every_domain_write_route_has_second_household_http_coverage(self):
        write_methods = {"POST", "PUT", "PATCH", "DELETE"}
        runtime_path = Path(__file__).with_name("test_runtime.py")
        runtime_tree = ast.parse(runtime_path.read_text(encoding="utf-8"))
        runtime_class = next(
            node for node in runtime_tree.body if isinstance(node, ast.ClassDef) and node.name == "RuntimeTest"
        )
        runtime_tests = {
            node.name: node for node in runtime_class.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_")
        }
        routes_by_name = {}
        for route in server.app.routes:
            routes_by_name.setdefault(route.name, []).append(route)

        for name, test_names in DOMAIN_WRITE_SCOPE_TESTS.items():
            matching_routes = [
                route for route in routes_by_name.get(name, [])
                if set(getattr(route, "methods", ()) or ()) & write_methods
            ]
            self.assertTrue(matching_routes, f"domain scope inventory route {name} is not registered")
            self.assertTrue(test_names, f"domain scope inventory route {name} has no mapped live test")
            for test_name in test_names:
                self.assertIn(test_name, runtime_tests, f"{name} points to missing test {test_name}")
            for route in matching_routes:
                self.assertTrue(
                    any(
                        method in write_methods and _scope_route_matches_http_path(route.path, request_path)
                        for test_name in test_names
                        for method, request_path in _scope_test_foreign_http_requests(
                            runtime_tests[test_name], test_name
                        )
                    ),
                    f"{name} ({route.path}) has no mapped live request from a second-household client",
                )

    def test_every_direct_api_post_read_route_has_runtime_scope_test_inventory(self):
        direct_post_read_names = {
            route.name
            for route in server.app.routes
            if getattr(route, "path", "").startswith("/api/")
            and "POST" in (getattr(route, "methods", ()) or ())
            and route.endpoint in {
                server.budget_archive_search, server.documents_search, server.photos_search,
            }
        }
        self.assertEqual(direct_post_read_names, {
            "budget_archive_search", "documents_search", "photos_search",
        })
        self.assertEqual(direct_post_read_names, set(DIRECT_POST_READ_SCOPE_TESTS))

        runtime_test_path = Path(__file__).with_name("test_runtime.py")
        runtime_tree = ast.parse(runtime_test_path.read_text(encoding="utf-8"))
        runtime_test_class = next(
            node for node in runtime_tree.body if isinstance(node, ast.ClassDef) and node.name == "RuntimeTest"
        )
        runtime_test_names = {
            node.name for node in runtime_test_class.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_")
        }
        assigned_tests = {
            name for test_names in DIRECT_POST_READ_SCOPE_TESTS.values() for name in test_names
        }
        self.assertTrue(all(DIRECT_POST_READ_SCOPE_TESTS.values()))
        self.assertLessEqual(assigned_tests, runtime_test_names)

    def test_every_direct_mutation_handler_has_runtime_scope_test_inventory(self):
        dispatcher_handlers = {
            server.write_api,
            server.shopping_write,
            server.calendar_write,
            server.chores_write,
            server.rewards_write,
            server.meals_write,
            server.six_write,
            server.budget_write,
            server.devotional_write,
            server.emergency_write,
            server.document_write,
            server.photo_write,
            server.property_care_write,
            server.inventory_write,
            server.announcements_write,
            server.habits_write,
            server.allowance_write,
        }
        read_handlers = {server.budget_archive_search, server.documents_search, server.photos_search}
        direct_mutation_names = {
            route.name
            for route in server.app.routes
            if getattr(route, "path", "").startswith("/api/")
            and route.endpoint not in dispatcher_handlers
            and route.endpoint not in read_handlers
            and set(getattr(route, "methods", ()) or ()) & {"POST", "PUT", "PATCH", "DELETE"}
        }
        self.assertEqual(direct_mutation_names, set(DIRECT_HANDLER_SCOPE_TESTS))

        runtime_test_path = Path(__file__).with_name("test_runtime.py")
        runtime_tree = ast.parse(runtime_test_path.read_text(encoding="utf-8"))
        runtime_test_class = next(
            node for node in runtime_tree.body if isinstance(node, ast.ClassDef) and node.name == "RuntimeTest"
        )
        runtime_test_names = {
            node.name for node in runtime_test_class.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_")
        }
        assigned_tests = {
            name for test_names in DIRECT_HANDLER_SCOPE_TESTS.values() for name in test_names
        }
        self.assertTrue(all(DIRECT_HANDLER_SCOPE_TESTS.values()))
        self.assertLessEqual(assigned_tests, runtime_test_names)

    def test_every_targeted_devotional_write_has_runtime_household_scope_coverage(self):
        target_write_names = {
            route.name
            for route in server.app.routes
            if getattr(route, "path", "").startswith("/api/devotional")
            and route.endpoint is server.devotional_write
            and route.name not in {"devotional.create", "devotional.plan.create", "prayer.create"}
        }
        self.assertEqual(target_write_names, {
            name for name in DIRECT_TARGET_WRITE_SCOPE_TESTS if name.startswith(("devotional.", "prayer."))
        })

        runtime_test_path = Path(__file__).with_name("test_runtime.py")
        runtime_tree = ast.parse(runtime_test_path.read_text(encoding="utf-8"))
        runtime_test_class = next(
            node for node in runtime_tree.body if isinstance(node, ast.ClassDef) and node.name == "RuntimeTest"
        )
        runtime_test_names = {
            node.name for node in runtime_test_class.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_")
        }
        assigned_tests = {
            name for test_names in DIRECT_TARGET_WRITE_SCOPE_TESTS.values() for name in test_names
        }
        self.assertTrue(all(DIRECT_TARGET_WRITE_SCOPE_TESTS.values()))
        self.assertLessEqual(assigned_tests, runtime_test_names)

    def test_every_targeted_six_write_has_runtime_household_scope_coverage(self):
        target_write_names = {
            route.name
            for route in server.app.routes
            if getattr(route, "path", "").startswith("/api/six/")
            and route.endpoint is server.six_write
        }
        self.assertEqual(target_write_names, {
            name for name in DIRECT_TARGET_WRITE_SCOPE_TESTS if name.startswith("six.")
        })

    def test_targeted_recipe_favorite_write_has_runtime_household_scope_coverage(self):
        target_write_names = {
            route.name
            for route in server.app.routes
            if route.endpoint is server.meals_write
            and getattr(route, "path", "") == "/api/recipes/{target}/favorite"
        }
        self.assertEqual(target_write_names, {"recipe.favorite"})
        self.assertEqual(target_write_names, {
            name for name in DIRECT_TARGET_WRITE_SCOPE_TESTS if name == "recipe.favorite"
        })

    def test_meal_grocery_generation_write_has_runtime_household_scope_coverage(self):
        target_write_names = {
            route.name
            for route in server.app.routes
            if route.endpoint is server.meals_write
            and getattr(route, "path", "") == "/api/meals/groceries"
        }
        self.assertEqual(target_write_names, {"meal.groceries"})
        self.assertEqual(target_write_names, {
            name for name in DIRECT_TARGET_WRITE_SCOPE_TESTS if name == "meal.groceries"
        })

    def test_every_targeted_account_admin_write_has_runtime_household_scope_coverage(self):
        targeted_paths = {
            "/api/members/profile", "/api/members/status", "/api/members/password/reset",
            "/api/sessions/revoke", "/api/invitations/{invitation_id}", "/api/profiles/switch",
        }
        target_write_names = {
            route.name
            for route in server.app.routes
            if route.endpoint is server.write_api and getattr(route, "path", "") in targeted_paths
        }
        self.assertEqual(target_write_names, {
            name for name in DIRECT_TARGET_WRITE_SCOPE_TESTS
            if name in {
                "members.profile.update", "members.status.update", "members.password.reset",
                "sessions.revoke", "invitations.revoke", "profiles.switch",
            }
        })

    def test_every_shared_domain_write_route_has_a_permission_mapping(self):
        shared_writers = {
            server.shopping_write,
            server.calendar_write,
            server.chores_write,
            server.rewards_write,
            server.meals_write,
            server.six_write,
            server.budget_write,
            server.devotional_write,
            server.emergency_write,
            server.document_write,
            server.photo_write,
            server.property_care_write,
            server.inventory_write,
            server.announcements_write,
            server.habits_write,
            server.allowance_write,
        }
        operations = {
            route.name
            for route in server.app.routes
            if route.endpoint in shared_writers
        }

        self.assertTrue(operations)
        self.assertEqual(
            {operation for operation in operations if server.write_permission(operation, "adult") is None},
            set(),
        )

    def test_unmapped_domain_write_is_denied_for_every_role(self):
        for role in permissions.ROLE_PERMISSIONS:
            with self.subTest(role=role), self.assertRaises(DomainError) as denied:
                server.enforce_domain_write_permission("future.unmapped.operation", role)
            self.assertEqual(denied.exception.status, 403)

    def test_known_write_permission_is_enforced(self):
        server.enforce_domain_write_permission("calendar.create", "adult")
        with self.assertRaises(DomainError) as denied:
            server.enforce_domain_write_permission("calendar.create", "child")
        self.assertEqual(denied.exception.status, 403)

    def test_shopping_list_management_is_adult_only_but_items_remain_child_writable(self):
        self.assertEqual(server.write_permission("shopping.item.create", "child"), "shopping.write")
        self.assertTrue(permissions.allowed("child", "shopping.write"))
        self.assertEqual(server.write_permission("shopping.list.create", "child"), "shopping.lists.manage")
        for role in ("owner", "admin", "adult"):
            self.assertTrue(permissions.allowed(role, "shopping.lists.manage"), role)
        for role in ("child", "display"):
            self.assertFalse(permissions.allowed(role, "shopping.lists.manage"), role)

    def test_calendar_subscription_routes_are_authenticated_and_use_calendar_permissions(self):
        expected = {
            ("GET", "/api/calendar/subscriptions"),
            ("POST", "/api/calendar/subscriptions"),
            ("POST", "/api/calendar/subscriptions/discover"),
            ("POST", "/api/calendar/subscriptions/{subscription_id}/sync"),
            ("GET", "/api/calendar/subscriptions/{subscription_id}/conflicts"),
            ("POST", "/api/calendar/subscriptions/{subscription_id}/conflicts/{job_id}/resolve"),
            ("DELETE", "/api/calendar/subscriptions/{subscription_id}"),
        }
        actual = {
            (method, route.path)
            for route in server.app.routes
            for method in set(getattr(route, "methods", ()) or ())
            if (method, route.path) in expected
        }
        self.assertEqual(actual, expected)
        self.assertEqual(server.write_permission("calendar.subscription.create", "adult"), "calendar.write")
        self.assertEqual(server.write_permission("calendar.subscription.discover", "adult"), "calendar.write")
        self.assertEqual(server.write_permission("calendar.subscription.sync", "adult"), "calendar.write")
        self.assertEqual(server.write_permission("calendar.subscription.delete", "adult"), "calendar.write")
        conflicts_get = next(route.endpoint for route in server.app.routes
            if route.path == "/api/calendar/subscriptions/{subscription_id}/conflicts" and "GET" in route.methods)
        self.assertIn("require_permission", conflicts_get.__code__.co_names)
        self.assertIn("authorized", conflicts_get.__code__.co_names)
        conflicts_resolve = next(route.endpoint for route in server.app.routes
            if route.path == "/api/calendar/subscriptions/{subscription_id}/conflicts/{job_id}/resolve"
            and "POST" in route.methods)
        self.assertIn("require_permission", conflicts_resolve.__code__.co_names)
        self.assertIn("authorized", conflicts_resolve.__code__.co_names)
        self.assertTrue(permissions.allowed("adult", "calendar.write"))
        self.assertFalse(permissions.allowed("child", "calendar.write"))
        self.assertFalse(permissions.allowed("display", "calendar.write"))

    def test_caldav_discovery_handler_returns_private_non_cached_calendar_choices(self):
        fields = {"url": "https://calendar.example/", "username": "adult@example.test",
                  "appPassword": "private-value"}
        calendars = [{"name": "Family", "url": "https://calendar.example/calendars/family/"}]

        async def write_context(_request):
            return None, fields, {"id": "adult-id", "household_id": "home-id", "role": "adult"}

        async def immediate_threadpool(callback):
            return callback()

        with patch.object(server, "_subscription_write_context", write_context), \
                patch.object(server, "_require_calendar_subscription_feature") as require_enabled, \
                patch.object(server.calendar_subscriptions, "discover_caldav_calendars", return_value=calendars) as discover, \
                patch.object(server, "run_in_threadpool", immediate_threadpool):
            response = asyncio.run(server.calendar_subscription_discover(object()))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.body), {"calendars": calendars})
        self.assertEqual(response.headers.get("cache-control"), "private, no-store")
        self.assertEqual(response.headers.get("pragma"), "no-cache")
        self.assertNotIn("private-value", response.body.decode())
        require_enabled.assert_called_once_with("caldav")
        discover.assert_called_once_with(fields["url"], fields["username"], fields["appPassword"])


if __name__ == "__main__":
    unittest.main()
