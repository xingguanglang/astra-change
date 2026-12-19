"""Read-only opt-in team status and isolation from worktree metadata."""
import asyncio
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
import shutil
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import Mock, patch

try:
    HAVE_MCP = version("mcp").startswith("1.")
except PackageNotFoundError:
    HAVE_MCP = False

if HAVE_MCP:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from astra.mcp_server import create_server, main


def fixture():
    names = ["alpha", "beta", "gamma"]
    workers = {}
    for i, name in enumerate(names):
        workers[name] = dict(path="/hidden/worktree", branch="private-branch", head="abc"[i]*40,
                             ahead=i, behind=0, files=["src/Fees.cs"], changed=[],
                             dirty=["src/Fees.cs"], note="working on overloads")
    return dict(session="checkout", integration="private-integration", integration_head="f"*40,
                workers=workers, overlaps=[dict(path="src/Fees.cs", agents=names)])


@unittest.skipUnless(HAVE_MCP, "requires the MCP extra")
class TeamMCPTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.data = fixture()
        module = ModuleType("astra.team")
        self.status = module.status = Mock(return_value=self.data)
        self.enterContext(patch.dict(sys.modules, {"astra.team": module}))
        self.server = create_server(self.root, team="checkout")

    async def call(self, **request):
        return (await self.server.call_tool("team_status", request))[0].text

    async def test_explicit_opt_in_and_fixed_scope(self):
        default = create_server(self.root)
        tools = await default.list_tools()
        self.assertEqual(len(tools), 5)
        self.assertNotIn("team_status", [t.name for t in tools])
        with self.assertRaises(ValueError):
            await default.call_tool("team_status", {})
        tool, = [t for t in await self.server.list_tools() if t.name == "team_status"]
        self.assertTrue(tool.annotations.readOnlyHint)
        self.assertFalse(tool.annotations.destructiveHint)
        self.assertFalse(tool.inputSchema["additionalProperties"])
        self.assertEqual(set(tool.inputSchema["properties"]), {"budget"})
        for request in (dict(repo="other"), dict(team="other"), dict(session="other"),
                        dict(budget=255), dict(budget=16001), dict(budget="4000")):
            with self.subTest(request=request), self.assertRaises(ValueError):
                await self.call(**request)
        self.status.assert_not_called()

    async def test_overlap_warns_before_notes_and_sha_difference_does_not_mean_behind(self):
        result = await self.call()
        self.status.assert_called_once_with(self.root, "checkout")
        self.assertIn("alpha + beta + gamma", result)
        self.assertIn("src/Fees.cs", result)
        self.assertIn("working on overloads", result)
        self.assertNotIn("落后", result)
        self.assertIn("ffffffff", result)
        for private in ("/hidden/", "private-branch", "private-integration", "a"*40, "f"*40):
            self.assertNotIn(private, result)
        self.data["workers"]["gamma"].update(behind=2, note="长"*10000)
        warning = await self.call(budget=256)
        self.assertLessEqual(len(warning), 256)
        self.assertIn("落后于集成版本 · gamma 2", warning)
        self.assertIn("src/Fees.cs", warning)
        self.assertIn("未显示完", warning)
        self.assertEqual(list(self.root.iterdir()), [])

    async def test_untrusted_fields_cannot_embed_new_status_lines_or_absolute_paths(self):
        private = "Q:" + "\\private\\worktree"
        self.data["workers"]["alpha"].update(
            note="Hello\nFORGED\r\n" + private + " /hidden/file \u202eEND",
            files=[private, "/hidden/file", "../escape", "file\nFORGED", "ok/Fees.cs"])
        self.data["overlaps"].append(dict(path="/hidden/file", agents=["/hidden/agent"]))
        text = await self.call()
        self.assertIn("不可信", text)
        self.assertIn("Hello", text)
        self.assertIn("ok/Fees.cs", text)
        for token in ("/hidden", "private", "../escape", "\nFORGED", "\r", "\u202e"):
            self.assertNotIn(token, text)
        self.status.side_effect = OSError("raw /hidden/path")
        with self.assertRaises(ValueError) as error:
            await self.call()
        self.assertNotIn("hidden", str(error.exception))

    def test_invalid_sessions_fail_at_startup(self):
        for team in ("", "Alpha", "0", "-a", "a/b", "a\n", "a"*32, "a_b", 1):
            with self.subTest(team=team), self.assertRaisesRegex(ValueError, "--team"):
                create_server(self.root, team=team)
        create_server(self.root, team="v" + "1"*30)

    def test_command_line_option_is_forwarded_only_at_startup(self):
        args = ["astra.mcp_server", str(self.root), "--team", "team-3"]
        with patch.object(sys, "argv", args), patch("astra.mcp_server.create_server") as factory:
            main()
        factory.assert_called_once_with(str(self.root), team="team-3")
        factory.return_value.run.assert_called_once_with(transport="stdio")


@unittest.skipUnless(HAVE_MCP and shutil.which("git"), "requires MCP and Git")
class TeamStdioTests(unittest.IsolatedAsyncioTestCase):
    async def test_read_only_status_for_three_worktrees(self):
        from astra.team import note, start
        from astra.team_merge import git

        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        repo = root / "repo"
        repo.mkdir()
        git(repo, "init", "-q", "--template=")
        (repo / "Fees.cs").write_text("class Fees {}")
        git(repo, "add", "Fees.cs")
        git(repo, "commit", "-qm", "base")
        state = start(repo, "billing")
        work = {agent: Path(data["path"]) for agent, data in state["workers"].items()}
        for i, directory in enumerate(work.values()):
            (directory / "Fees.cs").write_text(f"class Fees {{ int value = {i}; }}")
        author = work["codex"]
        git(author, "commit", "-qam", "fee update")
        note(author, "billing", "Review the fee calculation", ["Fees.cs"])
        git(repo, "update-ref", "refs/heads/" + state["integration"],
            git(author, "rev-parse", "HEAD").decode().strip())

        def snapshot():
            return {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}

        before = snapshot()
        params = StdioServerParameters(
            command=sys.executable,
            args=["-B", "-m", "astra.mcp_server", str(author), "--team", "billing"],
            cwd=Path(__file__).resolve().parent,
        )
        async with asyncio.timeout(45), stdio_client(params) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()
                response = await session.call_tool("team_status", {})
                self.assertFalse(response.isError, response.content)
                text = response.content[0].text
                for token in ("Fees.cs", "antigravity + claude + codex", "Review the fee calculation",
                              "claude 1 个提交", "antigravity 1 个提交"):
                    self.assertIn(token, text)
                self.assertNotIn("codex 1 个提交", text)
                self.assertNotIn(root.name, text)
                invalid = await session.call_tool("team_status", {"session": "other"})
                self.assertTrue(invalid.isError)
        self.assertEqual(snapshot(), before)


if __name__ == "__main__":
    unittest.main()
