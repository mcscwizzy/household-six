"""Fail-closed checks for routes using the shared domain-write dispatcher."""
import unittest

from app import permissions, server
from app.mutations import DomainError


class DomainWriteAuthorizationTest(unittest.TestCase):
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
            ("POST", "/api/calendar/subscriptions/{subscription_id}/sync"),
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
        self.assertEqual(server.write_permission("calendar.subscription.sync", "adult"), "calendar.write")
        self.assertEqual(server.write_permission("calendar.subscription.delete", "adult"), "calendar.write")
        self.assertTrue(permissions.allowed("adult", "calendar.write"))
        self.assertFalse(permissions.allowed("child", "calendar.write"))
        self.assertFalse(permissions.allowed("display", "calendar.write"))


if __name__ == "__main__":
    unittest.main()
