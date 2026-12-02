"""Fail-closed checks for routes using the shared domain-write dispatcher."""
import unittest

from app import permissions, server
from app.mutations import DomainError


class DomainWriteAuthorizationTest(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
