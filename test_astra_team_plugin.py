"""The standalone team server needs only Git, MCP and the team modules."""
import asyncio
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

try:
    HAVE_MCP = version("mcp").startswith("1.")
except PackageNotFoundError:
    HAVE_MCP = False

if HAVE_MCP:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from astra.team_mcp import create_team_server


@unittest.skipUnless(HAVE_MCP, "requires MCP")
class TeamPluginTests(unittest.IsolatedAsyncioTestCase):
    async def test_probe_checks_standard_read_only_stdio_without_a_model(self):
        from astra.team import start
        from astra.team_merge import git
        from astra.team_connect import _roundtrip
        from tools.package_team import build
        root = self.root / "example"
        root.mkdir()
        git(root, "init", "--quiet", "--template=")
        git(root, "commit", "-qm", "base", "--allow-empty")
        st = start(root, "checks", agents=["writer", "editor"])
        work = st["workers"]["editor"]["path"]
        archive = self.root / "probe.pyz"
        build(archive)
        entry = {"args": ["-I", str(archive), "serve", work, "checks"]}
        self.assertEqual(await _roundtrip(entry, work, "checks"), "ready")
        self.assertEqual(await _roundtrip(entry, work, "wrong"), "status_failed")

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    async def test_one_tool_and_no_overrides(self):
        server = create_team_server(self.root, "docs")
        tool, = await server.list_tools()
        self.assertEqual(tool.name, "team_status")
        self.assertTrue(tool.annotations.readOnlyHint)
        self.assertFalse(tool.annotations.destructiveHint)
        self.assertEqual(set(tool.inputSchema["properties"]), {"budget"})
        self.assertFalse(tool.inputSchema["additionalProperties"])
        with patch("astra.team.status") as status:
            for name, options in (("plan_change", {}), ("check_architecture", {}),
                                  ("team_status", {"session": "other"}),
                                  ("team_status", {"repo": str(self.root)}),
                                  ("team_status", {"budget": str(self.root)})):
                with self.assertRaises(ValueError) as err:
                    await server.call_tool(name, options)
                self.assertNotIn(self.root.name, str(err.exception))
            status.assert_not_called()
            status.side_effect = ValueError(f"Invalid {self.root}")
            with self.assertRaises(ValueError) as err:
                await server.call_tool("team_status", {})
            self.assertNotIn(self.root.name, str(err.exception))
            status.assert_called_once_with(self.root, "docs")

    def test_fixed_session_and_existing_directory_required(self):
        for name in ("", None, "../checkout", "my team"):
            with self.subTest(session=name), self.assertRaises(ValueError):
                create_team_server(self.root, name)
        with self.assertRaises(ValueError):
            create_team_server(self.root / "missing", "docs")

    @unittest.skipUnless(shutil.which("git"), "requires Git")
    async def test_real_stdio_with_parser_and_full_app_imports_blocked(self):
        from astra.team import start
        from astra.team_merge import git

        repo = self.root / "repo"
        repo.mkdir()
        git(repo, "init", "-q", "--template=")
        (repo / "guide.md").write_text("Initial\n")
        git(repo, "add", "guide.md")
        git(repo, "commit", "-qm", "docs")
        state = start(repo, "docs", agents=("writer", "editor"))
        for name, worker in state["workers"].items():
            (Path(worker["path"]) / "guide.md").write_text(name)
        program = """
import sys
for name in ("tree_sitter", "tree_sitter_c_sharp", "skeleton", "retrieval",
             "astra.index", "astra.csharp", "astra.cli", "astra.graph", "astra.planner",
             "astra.policy", "astra.prioritize", "astra.mcp_server"):
    sys.modules[name] = None
from astra.team_entry import main
sys.argv = ["astra-team", "serve", sys.argv[1], "docs"]
raise SystemExit(main())
"""
        params = StdioServerParameters(command=sys.executable, args=["-B", "-c", program, str(repo)],
                                       cwd=Path(__file__).resolve().parent)
        async with asyncio.timeout(45), stdio_client(params) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()
                self.assertEqual([t.name for t in (await session.list_tools()).tools], ["team_status"])
                result = await session.call_tool("team_status", {"budget": 256})
                self.assertFalse(result.isError, result.content)
                text = result.content[0].text
                self.assertIn("guide.md", text)
                self.assertIn("editor + writer", text)
                self.assertLessEqual(len(text), 256)
                self.assertNotIn(self.root.name, text)
                override = await session.call_tool("team_status", {"session": "other"})
                self.assertTrue(override.isError)


if __name__ == "__main__":
    unittest.main()
