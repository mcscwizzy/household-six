"""Authenticated optional Streamable HTTP transport checks for private MCP."""
from pathlib import Path
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from app import assistant, database, mcp_rate_limits, private_mcp, property_care, shopping
from app.mutations import statement


class McpHttpRateLimitTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "household.sqlite3"
        database.migrate(self.path)

    def tearDown(self):
        self.directory.cleanup()

    def test_scoped_key_is_counted_and_window_resets(self):
        with mock.patch.object(mcp_rate_limits, "_now", side_effect=[100.0, 101.0, 160.1]):
            self.assertTrue(mcp_rate_limits.allow(self.path, "grant-1", limit=2, window_seconds=60))
            self.assertTrue(mcp_rate_limits.allow(self.path, "grant-1", limit=2, window_seconds=60))
            self.assertTrue(mcp_rate_limits.allow(self.path, "grant-1", limit=2, window_seconds=60))
        with database.LegacyConnection(self.path) as connection:
            self.assertEqual(connection.execute("SELECT request_count FROM mcp_http_rate_limits").fetchone()[0], 1)

    def test_rate_limit_keys_are_not_stored_in_plain_text(self):
        raw_key = "grant-that-must-not-be-stored"
        self.assertTrue(mcp_rate_limits.allow(self.path, raw_key, limit=2, window_seconds=60))
        with database.LegacyConnection(self.path) as connection:
            stored = connection.execute("SELECT bucket_hash FROM mcp_http_rate_limits").fetchone()[0]
        self.assertNotIn(raw_key, stored)
        self.assertEqual(len(stored), 64)


@unittest.skipUnless(__import__("importlib").util.find_spec("mcp"), "requires the optional MCP SDK")
class McpHttpTransportTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "household.sqlite3"
        database.migrate(self.path)
        self.engine = database.engine(self.path)
        with self.engine.begin() as connection:
            statement(connection, "INSERT INTO households(id,name) VALUES('home','Home')")
            statement(connection, """INSERT INTO users(id,household_id,username,password_hash,display_name,role)
                VALUES('owner','home','owner','unused','Owner','owner')""")

    def tearDown(self):
        self.engine.dispose()
        self.directory.cleanup()

    async def test_streamable_http_requires_bearer_and_rejects_untrusted_origin(self):
        import httpx2 as httpx
        from starlette.applications import Starlette
        from starlette.routing import Route

        _, token = private_mcp.issue(self.engine, "owner", {"calendar"})
        with self.assertRaises(ValueError):
            private_mcp.create_http_application(
                self.engine, allowed_hosts=["*"], allowed_origins=[],
            )
        server, guarded = private_mcp.create_http_application(
            self.engine, allowed_hosts=["testserver"], allowed_origins=["https://trusted.example"],
        )
        root = Starlette(routes=[Route("/mcp", guarded, methods=["GET", "POST", "DELETE"])])
        async with server.session_manager.run():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=root), base_url="http://testserver") as client:
                missing = await client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
                self.assertEqual(missing.status_code, 401)
                blocked = await client.post(
                    "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
                    headers={"Authorization": f"Bearer {token}", "Origin": "https://attacker.example"},
                )
                self.assertEqual(blocked.status_code, 403)
                rejected_host = await client.post(
                    "/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "initialize"},
                    headers={"Authorization": f"Bearer {token}", "Host": "untrusted.example"},
                )
                self.assertEqual(rejected_host.status_code, 421)

    def test_http_tool_checks_scope_against_each_request_bearer(self):
        from types import SimpleNamespace
        from mcp.server.mcpserver.exceptions import ToolError

        _, token = private_mcp.issue(self.engine, "owner", {"calendar"})
        server = private_mcp.create_http_server(self.engine)
        context = SimpleNamespace(headers={"authorization": f"Bearer {token}"})
        calendar_tool = server._tool_manager.get_tool("household_calendar")
        self.assertEqual(calendar_tool.fn(ctx=context)["events"], [])
        shopping_tool = server._tool_manager.get_tool("household_shopping")
        with self.assertRaises(ToolError):
            shopping_tool.fn(ctx=context)
        shopping_lists_tool = server._tool_manager.get_tool("household_shopping_lists")
        with self.assertRaises(ToolError):
            shopping_lists_tool.fn(ctx=context)
        _, shopping_token = private_mcp.issue(self.engine, "owner", {"shopping"})
        context.headers = {"authorization": f"Bearer {shopping_token}"}
        self.assertEqual(shopping_lists_tool.fn(ctx=context)["lists"][0]["name"], "Groceries")
        groceries_tool = server._tool_manager.get_tool("propose_groceries")
        with self.assertRaises(ToolError):
            groceries_tool.fn(items_json='[{"title":"Apples"}]', ctx=context)
        _, proposal_token = private_mcp.issue(self.engine, "owner", {"shopping"}, {"grocery"})
        context.headers = {"authorization": f"Bearer {proposal_token}"}
        proposal = groceries_tool.fn(items_json='[{"title":"Apples"},{"title":"Oats"}]', ctx=context)
        self.assertEqual(proposal["status"], "awaiting_confirmation")
        self.assertEqual(shopping.load(self.engine, {"household_id": "home"}, "default")["items"], [])

    def test_http_maintenance_proposal_requires_capability_and_explicit_confirmation(self):
        from types import SimpleNamespace
        from mcp.server.mcpserver.exceptions import ToolError

        actor = {"id": "owner", "household_id": "home", "role": "owner", "timezone": "America/Chicago"}
        server = private_mcp.create_http_server(self.engine)
        tool = server._tool_manager.get_tool("propose_maintenance")
        _, read_only = private_mcp.issue(self.engine, "owner", {"maintenance"})
        context = SimpleNamespace(headers={"authorization": f"Bearer {read_only}"})
        with self.assertRaises(ToolError):
            tool.fn(title="Replace filter", due_on="2035-04-05", ctx=context)

        _, proposal_token = private_mcp.issue(self.engine, "owner", {"maintenance"}, {"maintenance"})
        context.headers = {"authorization": f"Bearer {proposal_token}"}
        proposal = tool.fn(title="Replace filter", due_on="2035-04-05", category="hvac", ctx=context)
        self.assertEqual(proposal["status"], "awaiting_confirmation")
        self.assertEqual(property_care.load(self.engine, actor)["schedules"], [])

        assistant.write(self.engine, actor, "six.decision", proposal["proposal"], {
            "mutationId": "00000000-0000-4000-8000-000000000001", "expectedVersion": 1, "confirm": True,
        })
        self.assertEqual(property_care.load(self.engine, actor)["schedules"][0]["title"], "Replace filter")

    async def test_revoked_token_is_rejected_on_subsequent_http_request(self):
        import httpx2 as httpx
        from starlette.applications import Starlette
        from starlette.routing import Route

        grant_id, token = private_mcp.issue(self.engine, "owner", {"calendar"})
        server, guarded = private_mcp.create_http_application(
            self.engine, allowed_hosts=["testserver"], allowed_origins=[],
        )
        root = Starlette(routes=[Route("/mcp", guarded, methods=["GET", "POST", "DELETE"])])
        async with server.session_manager.run():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=root), base_url="http://testserver") as client:
                response = await client.post(
                    "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
                    headers={"Authorization": f"Bearer {token}"},
                )
                self.assertNotEqual(response.status_code, 401)
                private_mcp.revoke(self.engine, "owner", grant_id)
                revoked = await client.post(
                    "/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "initialize"},
                    headers={"Authorization": f"Bearer {token}"},
                )
                self.assertEqual(revoked.status_code, 401)

    async def test_http_request_limit_is_enforced_per_grant(self):
        import httpx2 as httpx
        from starlette.applications import Starlette
        from starlette.routing import Route

        _, token = private_mcp.issue(self.engine, "owner", {"calendar"})
        server, guarded = private_mcp.create_http_application(
            self.engine, allowed_hosts=["testserver"], allowed_origins=[], requests_per_minute=10,
        )
        root = Starlette(routes=[Route("/mcp", guarded, methods=["GET", "POST", "DELETE"])])
        async with server.session_manager.run():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=root), base_url="http://testserver") as client:
                for index in range(10):
                    response = await client.post(
                        "/mcp", json={"jsonrpc": "2.0", "id": index + 1, "method": "initialize"},
                        headers={"Authorization": f"Bearer {token}"},
                    )
                    self.assertNotEqual(response.status_code, 429, response.text)
                limited = await client.post(
                    "/mcp", json={"jsonrpc": "2.0", "id": 11, "method": "initialize"},
                    headers={"Authorization": f"Bearer {token}"},
                )
                self.assertEqual(limited.status_code, 429)

    @unittest.skipUnless(os.environ.get("HOUSEHOLD_SIX_MCP_HTTP_LIVE") == "1",
                         "requires a real loopback Uvicorn MCP HTTP server")
    async def test_real_streamable_http_tool_calls_enforce_grant_scopes(self):
        import httpx2 as httpx
        from mcp import ClientSession
        from mcp.client.streamable_http import streamable_http_client
        from mcp.shared.exceptions import MCPError

        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        grant_id, token = private_mcp.issue(self.engine, "owner", {"calendar"})
        log = tempfile.TemporaryFile()
        self.addCleanup(log.close)
        process = subprocess.Popen(
            [sys.executable, str(Path(__file__).with_name("inline_server.py"))],
            env={**os.environ, "BIND_ADDRESS": "127.0.0.1", "APP_PORT": str(port),
                 "DATA_DIR": str(self.path.parent), "APP_URL": base,
                 "MCP_ENABLED": "true", "MCP_HTTP_ENABLED": "true",
                 "MCP_HTTP_ALLOWED_HOSTS": f"127.0.0.1:{port}",
                 "MCP_HTTP_ALLOWED_ORIGINS": base},
            stdout=log, stderr=subprocess.STDOUT,
        )

        def stop_server():
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)

        self.addCleanup(stop_server)
        import urllib.request
        ready = False
        for _ in range(100):
            if process.poll() is not None:
                break
            try:
                with urllib.request.urlopen(base + "/api/health", timeout=1) as response:
                    if response.headers.get("Server") == "uvicorn":
                        ready = True
                        break
            except OSError:
                pass
            time.sleep(0.05)
        if not ready:
            log.seek(0)
            self.fail("Uvicorn did not start the MCP HTTP app: " + log.read().decode()[-4000:])

        async with httpx.AsyncClient(
                headers={"Authorization": f"Bearer {token}"}, timeout=10) as http_client:
            async with streamable_http_client(base + "/mcp", http_client=http_client) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    tools = {tool.name for tool in (await session.list_tools()).tools}
                    self.assertIn("household_calendar", tools)
                    allowed = await session.call_tool("household_calendar", {})
                    self.assertFalse(allowed.is_error, allowed.content)
                    denied = await session.call_tool("household_shopping", {})
                    self.assertTrue(denied.is_error, denied.content)
                    private_mcp.revoke(self.engine, "owner", grant_id)
                    with self.assertRaises(MCPError):
                        await session.call_tool("household_calendar", {})
