"""Optional integration test for the real MCP stdio protocol and scoped grants."""
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import uuid

from app import assistant, calendar_service, chores, database, inventory, meals, private_mcp, property_care, shopping
from app.mutations import statement


class McpProposalServiceTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "household.sqlite3"
        database.migrate(self.path)
        self.engine = database.engine(self.path)
        self.owner = {"id": "owner", "household_id": "home", "role": "owner", "timezone": "America/Chicago"}
        with self.engine.begin() as connection:
            for household in ("home", "foreign"):
                statement(connection, "INSERT INTO households(id,name) VALUES(:id,:id)", id=household)
            for household, name, role in (("home", "owner", "owner"), ("home", "kid", "child"),
                                          ("foreign", "outsider", "adult")):
                statement(connection, """INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                    VALUES(:id,:h,:id,'unused',:display,:role)""", id=name, h=household, display=name.title(), role=role)

    def tearDown(self):
        self.engine.dispose()
        self.directory.cleanup()

    def confirm(self, proposal):
        return assistant.write(self.engine, self.owner, "six.decision", proposal, {
            "mutationId": str(uuid.uuid4()), "expectedVersion": 1, "confirm": True,
        })

    def test_calendar_proposal_is_pending_and_requires_explicit_confirmation(self):
        _, token = private_mcp.issue(self.engine, "owner", {"calendar"}, {"calendar"})

        result = private_mcp.proposed_event(
            self.engine, token, "Family night", "2035-04-05T18:00", "2035-04-05T19:00",
        )

        self.assertEqual(result["status"], "awaiting_confirmation")
        self.assertEqual(len(assistant.list_jobs(self.engine, self.owner)["jobs"]), 1)
        self.assertEqual(calendar_service.load(self.engine, self.owner, "2035-04-05", "2035-04-06")["events"], [])
        self.confirm(result["proposal"])
        events = calendar_service.load(self.engine, self.owner, "2035-04-05", "2035-04-06")["events"]
        self.assertEqual([event["title"] for event in events], ["Family night"])

    def test_chore_proposal_resolves_only_active_members_in_granted_household(self):
        _, token = private_mcp.issue(self.engine, "owner", {"chores"}, {"chore"})

        with self.assertRaises(private_mcp.DomainError):
            private_mcp.proposed_chore(self.engine, token, "Set the table", "2035-04-05", assignee="Outsider")
        self.assertEqual(chores.load(self.engine, self.owner, "2035-04-05")["templates"], [])

        result = private_mcp.proposed_chore(self.engine, token, "Set the table", "2035-04-05", assignee="Kid")
        self.assertEqual(result["status"], "awaiting_confirmation")
        self.assertEqual(chores.load(self.engine, self.owner, "2035-04-05")["templates"], [])
        self.confirm(result["proposal"])
        templates = chores.load(self.engine, self.owner, "2035-04-05")["templates"]
        self.assertEqual(templates[0]["title"], "Set the table")
        self.assertEqual([member["member_id"] for member in templates[0]["assignees"]], ["kid"])

    def test_proposal_capability_must_match_the_requested_action(self):
        _, token = private_mcp.issue(self.engine, "owner", {"calendar"})
        with self.assertRaises(private_mcp.DomainError):
            private_mcp.proposed_event(self.engine, token, "Family night", "2035-04-05", "2035-04-06", all_day=True)

    def test_meal_read_scope_does_not_include_recipe_library_or_shopping_lists(self):
        _, token = private_mcp.issue(self.engine, "owner", {"meals"})

        data = private_mcp.read_section(self.engine, token, "meals")

        self.assertEqual(set(data), {"weekStart", "weekEnd", "date", "meals"})

    def test_shopping_lists_reader_returns_every_household_list_and_scopes_items(self):
        _, token = private_mcp.issue(self.engine, "owner", {"shopping"})
        list_status, custom_list, _ = shopping.write(self.engine, self.owner, "shopping.list.create", None, {
            "mutationId": str(uuid.uuid4()), "name": "Hardware store",
        })
        self.assertEqual(list_status, 201)
        shopping.write(self.engine, self.owner, "shopping.item.create", "default", {
            "mutationId": str(uuid.uuid4()), "title": "Apples", "quantity": "3", "category": "Produce",
        })
        shopping.write(self.engine, self.owner, "shopping.item.create", custom_list["id"], {
            "mutationId": str(uuid.uuid4()), "title": "Light bulbs", "quantity": "2", "category": "",
        })
        with self.engine.begin() as connection:
            statement(connection, """INSERT INTO items
                (id,household_id,kind,title,shopping_list_id,created_by)
                VALUES('private-item','foreign','shopping','Private item',NULL,'outsider')""")

        result = private_mcp.read_shopping_lists(self.engine, token)

        self.assertEqual([entry["name"] for entry in result["lists"]], ["Groceries", "Hardware store"])
        self.assertEqual([item["title"] for item in result["lists"][0]["items"]], ["Apples"])
        self.assertEqual([item["title"] for item in result["lists"][1]["items"]], ["Light bulbs"])
        with self.assertRaises(private_mcp.DomainError):
            private_mcp.read_shopping_lists(self.engine, private_mcp.issue(self.engine, "owner", {"calendar"})[1])

    def test_grocery_batch_proposal_stays_pending_until_confirmation(self):
        _, token = private_mcp.issue(self.engine, "owner", {"shopping"}, {"grocery"})

        proposal = private_mcp.proposed_groceries(self.engine, token, [
            {"title": "Apples", "quantity": "4", "category": "Produce"},
            {"title": "Oats", "quantity": "1 bag", "category": "Pantry"},
        ])

        self.assertEqual(proposal["status"], "awaiting_confirmation")
        self.assertEqual(shopping.load(self.engine, self.owner, "default")["items"], [])
        self.confirm(proposal["proposal"])
        items = shopping.load(self.engine, self.owner, "default")["items"]
        self.assertEqual([(item["title"], item["quantity"], item["category"]) for item in items], [
            ("Oats", "1 bag", "Pantry"), ("Apples", "4", "Produce"),
        ])

    def test_grocery_batch_proposal_rejects_invalid_lists_and_missing_capability(self):
        _, shopping_token = private_mcp.issue(self.engine, "owner", {"shopping"})
        _, proposal_token = private_mcp.issue(self.engine, "owner", {"shopping"}, {"grocery"})

        with self.assertRaises(private_mcp.DomainError):
            private_mcp.proposed_groceries(self.engine, shopping_token, [{"title": "Apples"}])
        for items in ([], [{"title": "   "}], [{"title": "Apples", "household_id": "foreign"}],
                      [{"title": f"Item {index}"} for index in range(11)]):
            with self.assertRaises(private_mcp.DomainError):
                private_mcp.proposed_groceries(self.engine, proposal_token, items)
        self.assertEqual(assistant.list_jobs(self.engine, self.owner)["jobs"], [])

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "requires the optional MCP SDK")
    def test_stdio_server_registers_all_lists_tool_only_for_shopping_scope(self):
        _, token = private_mcp.issue(self.engine, "owner", {"shopping"}, {"grocery"})
        server = private_mcp.create_server(self.engine, token)

        tool = server._tool_manager.get_tool("household_shopping_lists")
        result = tool.fn()

        self.assertEqual([entry["name"] for entry in result["lists"]], ["Groceries"])
        single_tool = server._tool_manager.get_tool("propose_grocery")
        single = single_tool.fn(title="Pears", quantity="4")
        self.assertEqual(single["status"], "awaiting_confirmation")
        grocery_tool = server._tool_manager.get_tool("propose_groceries")
        proposal = grocery_tool.fn(items_json='[{"title":"Apples"},{"title":"Oats","quantity":"1 bag"}]')
        self.assertEqual(proposal["status"], "awaiting_confirmation")
        self.assertEqual(shopping.load(self.engine, self.owner, "default")["items"], [])

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "requires the optional MCP SDK")
    def test_stdio_server_registers_confirmation_only_maintenance_proposal(self):
        _, token = private_mcp.issue(self.engine, "owner", {"maintenance"}, {"maintenance"})
        server = private_mcp.create_server(self.engine, token)

        tool = server._tool_manager.get_tool("propose_maintenance")
        result = tool.fn(title="Check smoke alarms", due_on="2035-04-05", category="safety")

        self.assertEqual(result["status"], "awaiting_confirmation")
        self.assertEqual(property_care.load(self.engine, self.owner)["schedules"], [])

    def test_meal_proposal_stays_pending_until_adult_confirmation(self):
        _, token = private_mcp.issue(self.engine, "owner", {"meals"}, {"meal"})

        proposal = private_mcp.proposed_meal(
            self.engine, token, "Taco night", "2035-04-05", "dinner", servings=4,
        )

        self.assertEqual(proposal["status"], "awaiting_confirmation")
        self.assertEqual(meals.plan(self.engine, self.owner)["meals"], [])
        self.confirm(proposal["proposal"])
        self.assertEqual([meal["title"] for meal in meals.plan(self.engine, self.owner, "2035-04-05")["meals"]],
                         ["Taco night"])

    def test_recipe_proposal_stays_pending_until_adult_confirmation(self):
        _, token = private_mcp.issue(self.engine, "owner", {"recipes"}, {"recipe"})

        proposal = private_mcp.proposed_recipe(
            self.engine, token, "Banana pancakes", 4,
            [{"name": "Bananas", "quantity": "", "unit": "", "category": ""}],
            instructions="Mash and cook.",
        )

        self.assertEqual(proposal["status"], "awaiting_confirmation")
        self.assertEqual(meals.recipes(self.engine, self.owner)["recipes"], [])
        self.confirm(proposal["proposal"])
        recipes = meals.recipes(self.engine, self.owner)["recipes"]
        self.assertEqual((recipes[0]["title"], recipes[0]["ingredients"][0]["quantity"]),
                         ("Banana pancakes", ""))

    def test_inventory_proposal_stays_pending_until_adult_confirmation(self):
        _, token = private_mcp.issue(self.engine, "owner", {"inventory"}, {"inventory"})

        proposal = private_mcp.proposed_inventory(
            self.engine, token, "Rice", "pantry", "2", unit="bags", threshold="1",
        )

        self.assertEqual(proposal["status"], "awaiting_confirmation")
        self.assertEqual(inventory.load(self.engine, self.owner, "")["items"], [])
        self.confirm(proposal["proposal"])
        self.assertEqual([item["title"] for item in inventory.load(self.engine, self.owner, "")["items"]], ["Rice"])

    def test_maintenance_proposal_stays_pending_until_adult_confirmation(self):
        _, token = private_mcp.issue(self.engine, "owner", {"maintenance"}, {"maintenance"})

        proposal = private_mcp.proposed_maintenance(
            self.engine, token, "Replace HVAC filter", "2035-04-05", category="hvac",
            frequency="quarterly", assigned_to="Kid", estimated_cost_cents=1800,
        )

        self.assertEqual(proposal["status"], "awaiting_confirmation")
        self.assertEqual(property_care.load(self.engine, self.owner)["schedules"], [])
        self.confirm(proposal["proposal"])
        schedules = property_care.load(self.engine, self.owner)["schedules"]
        self.assertEqual((schedules[0]["title"], schedules[0]["frequency"], schedules[0]["assignedTo"]),
                         ("Replace HVAC filter", "quarterly", "kid"))

    def test_maintenance_proposal_requires_capability_and_household_member_assignment(self):
        _, read_only_token = private_mcp.issue(self.engine, "owner", {"maintenance"})
        _, proposal_token = private_mcp.issue(self.engine, "owner", {"maintenance"}, {"maintenance"})

        with self.assertRaises(private_mcp.DomainError):
            private_mcp.proposed_maintenance(self.engine, read_only_token, "Filter", "2035-04-05")
        for changes in ({"due_on": "2035-02-30"}, {"assigned_to": "Outsider"},
                        {"frequency": "whenever"}, {"estimated_cost_cents": True}):
            with self.subTest(changes=changes):
                with self.assertRaises(private_mcp.DomainError):
                    due_on = changes.pop("due_on", "2035-04-05")
                    private_mcp.proposed_maintenance(
                        self.engine, proposal_token, "Filter", due_on, **changes,
                    )
        self.assertEqual(assistant.list_jobs(self.engine, self.owner)["jobs"], [])


@unittest.skipUnless(os.environ.get("HOUSEHOLD_SIX_MCP_LIVE") == "1", "requires the optional MCP SDK")
class PrivateMcpTest(unittest.IsolatedAsyncioTestCase):
    async def test_scoped_reads_and_proposal_confirmation(self):
        from mcp import Client, StdioServerParameters

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "household.sqlite3"
            database.migrate(path)
            engine = database.engine(path)
            owner = {"id": "owner", "household_id": "home", "role": "owner", "timezone": "America/Chicago"}
            foreign = {"id": "neighbor", "household_id": "private", "role": "owner", "timezone": "America/Chicago"}
            with engine.begin() as connection:
                for household, user in (("home", "owner"), ("private", "neighbor")):
                    statement(connection, "INSERT INTO households(id,name) VALUES(:id,:id)", id=household)
                    statement(connection, """INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                        VALUES(:id,:h,:id,'unused',:id,'owner')""", h=household, id=user)
                shopping.add_item(connection, {"household_id": "private", "id": "neighbor"}, "default", "secret",
                                  {"title": "Private", "details": "", "category": "", "quantity": "1"})
            inventory.write(engine, owner, "inventory.create", None, {
                "mutationId": str(uuid.uuid4()), "title": "Home rice", "location": "pantry",
                "quantity": "2", "unit": "bags", "threshold": "1",
            })
            inventory.write(engine, foreign, "inventory.create", None, {
                "mutationId": str(uuid.uuid4()), "title": "Foreign corn", "location": "pantry",
                "quantity": "1", "unit": "can", "threshold": "0",
            })
            property_care.write(engine, owner, "maintenance.create", None, {
                "mutationId": str(uuid.uuid4()), "title": "Home filter", "category": "hvac",
                "dueOn": "2027-01-01", "frequency": "once",
            })
            property_care.write(engine, foreign, "maintenance.create", None, {
                "mutationId": str(uuid.uuid4()), "title": "Foreign roof", "category": "roof",
                "dueOn": "2027-01-01", "frequency": "once",
            })
            property_care.write(engine, owner, "vehicle.create", None, {
                "mutationId": str(uuid.uuid4()), "make": "Honda", "model": "Civic",
                "year": 2021, "fuel": "gasoline",
            })
            meals.write(engine, owner, "recipe.create", None, {
                "mutationId": str(uuid.uuid4()), "title": "Home soup", "details": "", "servings": 2,
                "instructions": "Cook soup.", "ingredients": [{"name": "Rice", "quantity": "1", "unit": "cup"}],
            })
            grant_id, raw = private_mcp.issue(engine, "owner", {"shopping"})
            _, with_proposals = private_mcp.issue(engine, "owner", {"shopping"}, True)
            try:
                _, expanded = private_mcp.issue(engine, "owner", {"inventory", "maintenance", "vehicles", "recipes"})
            except private_mcp.DomainError as error:
                self.fail(f"read-only scopes should be grantable: {error}")

            def settings(token):
                return StdioServerParameters(command=sys.executable, args=["-m", "app.private_mcp", "serve"],
                                             env={"MCP_ENABLED": "true", "MCP_TOKEN": token, "DATA_DIR": directory})

            async with Client(settings(raw)) as client:
                actual = {tool.name for tool in (await client.list_tools()).tools}
                self.assertEqual(actual, {"household_shopping", "household_shopping_lists", "household_summary"})
                response = await client.call_tool("household_shopping")
                self.assertFalse(response.is_error, response.content)
                data = response.structured_content or json.loads(response.content[0].text)
                self.assertEqual(data["items"], [])
                response = await client.call_tool("household_shopping_lists")
                self.assertFalse(response.is_error, response.content)
                data = response.structured_content or json.loads(response.content[0].text)
                self.assertEqual([entry["name"] for entry in data["lists"]], ["Groceries"])
                response = await client.call_tool("household_summary")
                self.assertFalse(response.is_error, response.content)
                summary = response.structured_content or json.loads(response.content[0].text)
                self.assertEqual(set(summary["sections"]), {"shopping"})
                private_mcp.revoke(engine, "owner", grant_id)
                response = await client.call_tool("household_shopping")
                self.assertTrue(response.is_error)

            async with Client(settings(with_proposals)) as client:
                actual = {tool.name for tool in (await client.list_tools()).tools}
                self.assertEqual(actual, {"household_shopping", "household_shopping_lists", "household_summary",
                                          "propose_grocery", "propose_groceries"})
                response = await client.call_tool("propose_grocery", {"title": "Pears", "quantity": "4"})
                self.assertFalse(response.is_error, response.content)
                data = response.structured_content or json.loads(response.content[0].text)
                self.assertEqual(data["status"], "awaiting_confirmation")
                response = await client.call_tool("propose_groceries", {
                    "items_json": json.dumps([{"title": "Apples"}, {"title": "Oats", "quantity": "1 bag"}]),
                })
                self.assertFalse(response.is_error, response.content)
                data = response.structured_content or json.loads(response.content[0].text)
                self.assertEqual(data["status"], "awaiting_confirmation")

            _, action_proposals = private_mcp.issue(
                engine, "owner", {"calendar", "chores"}, {"calendar", "chore"},
            )
            async with Client(settings(action_proposals)) as client:
                actual = {tool.name for tool in (await client.list_tools()).tools}
                self.assertEqual(actual, {
                    "household_calendar", "household_chores", "household_summary", "propose_event", "propose_chore",
                })
                response = await client.call_tool("propose_event", {
                    "title": "Family night", "start": "2035-04-05T18:00", "end": "2035-04-05T19:00",
                })
                self.assertFalse(response.is_error, response.content)
                event_proposal = response.structured_content or json.loads(response.content[0].text)
                self.assertEqual(event_proposal["status"], "awaiting_confirmation")
                response = await client.call_tool("propose_chore", {
                    "title": "Set the table", "start": "2035-04-05", "assignee": "Owner",
                })
                self.assertFalse(response.is_error, response.content)
                chore_proposal = response.structured_content or json.loads(response.content[0].text)
                self.assertEqual(chore_proposal["status"], "awaiting_confirmation")

            async with Client(settings(expanded)) as client:
                actual = {tool.name for tool in (await client.list_tools()).tools}
                self.assertEqual(actual, {
                    "household_inventory", "household_maintenance", "household_vehicles",
                    "household_recipes", "household_summary",
                })
                response = await client.call_tool("household_inventory")
                self.assertFalse(response.is_error, response.content)
                data = response.structured_content or json.loads(response.content[0].text)
                self.assertEqual([item["title"] for item in data["items"]], ["Home rice"])
                response = await client.call_tool("household_maintenance")
                self.assertFalse(response.is_error, response.content)
                data = response.structured_content or json.loads(response.content[0].text)
                self.assertEqual([item["title"] for item in data["schedules"]], ["Home filter"])
                self.assertNotIn("vehicles", data)
                response = await client.call_tool("household_vehicles")
                self.assertFalse(response.is_error, response.content)
                data = response.structured_content or json.loads(response.content[0].text)
                self.assertEqual([item["model"] for item in data["vehicles"]], ["Civic"])
                self.assertNotIn("schedules", data)
                response = await client.call_tool("household_recipes")
                self.assertFalse(response.is_error, response.content)
                data = response.structured_content or json.loads(response.content[0].text)
                self.assertEqual([item["title"] for item in data["recipes"]], ["Home soup"])
            _, domain_proposals = private_mcp.issue(
                engine, "owner", {"meals", "recipes", "inventory"}, {"meal", "recipe", "inventory"},
            )
            async with Client(settings(domain_proposals)) as client:
                actual = {tool.name for tool in (await client.list_tools()).tools}
                self.assertEqual(actual, {
                    "household_meals", "household_recipes", "household_inventory", "household_summary",
                    "propose_meal", "propose_recipe", "propose_inventory",
                })
                calls = [
                    ("propose_meal", {"title": "Taco night", "day": "2035-04-05", "slot": "dinner"}),
                    ("propose_recipe", {"title": "Banana pancakes", "servings": 4,
                     "ingredients_json": json.dumps([{"name": "Bananas", "quantity": "", "unit": "", "category": ""}])}),
                    ("propose_inventory", {"title": "Pears", "location": "pantry", "quantity": "3", "unit": "each"}),
                ]
                for name, args in calls:
                    response = await client.call_tool(name, args)
                    self.assertFalse(response.is_error, response.content)
                    data = response.structured_content or json.loads(response.content[0].text)
                    self.assertEqual(data["status"], "awaiting_confirmation")
            job = assistant.list_jobs(engine, owner)["jobs"][0]
            self.assertEqual(job["state"], "proposal")
            self.assertFalse(shopping.load(engine, owner, "default")["items"])
