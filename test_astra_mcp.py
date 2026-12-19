"""Local stdio and boundary tests for the optional FastMCP integration."""

import asyncio
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
import re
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
    from astra.mcp_server import MAX_CHARS, create_server


PROJECT = Path(__file__).resolve().parent
SAMPLE = PROJECT / "examples" / "rewards"


@unittest.skipUnless(HAVE_MCP, "requires optional mcp==1.30.0")
class TestMCP(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.repo = self.base / "source"
        self.repo.mkdir()
        self.file = self.repo / "Sample.cs"
        self.file.write_text("class Account { public void Claim() { Pay(); } }", encoding="utf8")
        self.config = self.repo / "astra.toml"
        cache = patch("astra.mcp_server.cache_path", return_value=self.base / "ast.db")
        cache.start()
        self.addCleanup(cache.stop)
        self.server = create_server(self.repo)

    async def test_reject_paths_and_invalid_parameters(self):
        for tool, request in [
            ("read_symbol", {"key": "../Sample.cs"}),
            ("plan_change", {"repo": str(SAMPLE), "query": "Claim"}),
            ("plan_change", {"query": "Claim", "budget": MAX_CHARS+1}),
            ("plan_change", {"query": "Claim", "budget": "4000"}),
            ("plan_change", {"query": "Claim", "budget": True}),
            ("plan_change", {"query": " "}),
            ("plan_change", {"query": "X"*1001}),
            ("read_symbol", {"key": "1"*16, "budget": 0}),
            ("review_change", {"previous": "../Sample.cs"}),
            ("review_change", {"previous": "1"*24, "repo": str(SAMPLE)}),
            ("review_change", {"previous": "1"*24, "budget": "256"}),
            ("review_change", {"previous": "1"*24, "budget": MAX_CHARS+1}),
            ("check_architecture", {"path": "../"}),
            ("run", {"command": "echo"}),
        ]:
            with self.subTest(tool=tool, request=request), self.assertRaises(ValueError):
                await self.server.call_tool(tool, request)
        self.assertFalse((self.base / "ast.db").exists())

    async def test_refresh_symbol_and_policy(self):
        content = await self.server.call_tool("plan_change", {"query": "Claim"})
        key = re.search(r"Account\.Claim .*?@([0-9a-f]{16})", content[0].text)[1]
        body = await self.server.call_tool("read_symbol", {"key": key})
        self.assertIn("Pay();", body[0].text)
        self.file.write_text("class Account { public void Claim() { Save(); } }", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "plan_change"):
            await self.server.call_tool("read_symbol", {"key": key})
        missing = await self.server.call_tool("check_architecture", {})
        self.assertIn("astra.no_rules", missing[0].text)
        self.config.write_text('[[rules]]\nid="check"\nkind="require_guard"\n'
                               'type="Account"\nmethods=["*"]\nguard="Authenticate"\n',
                               encoding="utf8")
        output = await self.server.call_tool("check_architecture", {})
        self.assertIn("Authenticate", output[0].text)
        self.assertEqual(set(self.repo.iterdir()), {self.config, self.file})

    async def test_reuse_graph_but_refresh_policy(self):
        await self.server.call_tool("plan_change", {"query": "Claim"})
        self.config.write_text('[[rules]]\nid="gate"\nkind="require_guard"\ntype="Account"\n'
                               'methods=["*"]\nguard="Verify"\n', encoding="utf8")
        with patch("astra.mcp_server.build", side_effect=RuntimeError("rebuilt unchanged graph")):
            response = await self.server.call_tool("check_architecture", {})
            self.assertIn("Verify", response[0].text)

    async def test_conditional_read_refreshes_on_source_or_policy_change(self):
        request = {"query": "Claim", "budget": 1300}
        async def content():
            return (await self.server.call_tool("plan_change", request))[0].text
        first = await content()
        self.assertLessEqual(len(first), request["budget"])
        request["previous"] = first.splitlines()[0].split("=")[1]
        repeated = await content()
        self.assertLess(len(repeated), len(first))
        self.assertIn("未变", repeated)
        self.config.write_text('[[rules]]\nid="gate"\nkind="require_guard"\ntype="Account"\n'
                               'methods=["*"]\nguard="Verify"\n', encoding="utf8")
        updated = await content()
        self.assertIn("Account.Claim", updated)
        self.assertNotIn("未变", updated)
        self.config.unlink()
        (self.repo / "Extra.cs").write_text("class Unrelated { }")
        self.assertNotIn("未变", await content())

    async def test_review_retains_only_two_recent_distinct_plans(self):
        async def plan(query, previous=""):
            reply = await self.server.call_tool("plan_change", dict(query=query, previous=previous))
            return reply[0].text.splitlines()[0].split("=")[1]

        async def review(revision):
            return (await self.server.call_tool("review_change", {"previous": revision}))[0].text

        for previous in ("", "f"*24):
            with self.assertRaisesRegex(ValueError, "plan_change"):
                await review(previous)
        a = await plan("Claim")
        b = await plan("Pay")
        self.assertEqual(a, await plan("Claim", a))
        self.assertIn("0 个声明变化", await review(b))
        self.file.write_text("class Account { public void Claim() { Save(); } }", encoding="utf8")
        c = await plan("Claim")
        with self.assertRaisesRegex(ValueError, "过期"):
            await review(b)
        self.assertIn("1 个声明变化", await review(a))
        self.assertIn("0 个声明变化", await review(c))
        self.assertEqual(await review(a), await review(a))
        with self.assertRaisesRegex(ValueError, "plan_change"):
            await create_server(self.repo).call_tool("review_change", {"previous": c})

    async def test_review_compares_old_policy_even_with_unchanged_sources(self):
        self.config.write_text('[[rules]]\nid="gate"\nkind="require_guard"\ntype="Account"\n'
                               'methods=["*"]\nguard="Verify"\n', encoding="utf8")
        first = await self.server.call_tool("plan_change", {"query": "Claim"})
        revision = first[0].text.splitlines()[0].split("=")[1]
        self.config.write_text('rules = []', encoding="utf8")
        with patch("astra.index.git", side_effect=AssertionError("no git")):
            result = await self.server.call_tool("review_change", {"previous": revision})
        text = result[0].text
        for expected in ("0 个 C# 文件改动", "astra.toml 规则变化", "astra.policy_changed",
                         "astra.no_rules", "[gate]", "Verify"):
            self.assertIn(expected, text)

    async def test_review_excludes_disabled_cases_and_marks_coverage_gaps(self):
        tests = self.repo / "Tests.cs"
        tests.write_text("class Tests { [Fact] void Run() { new Account().Claim(); } }")
        response = await self.server.call_tool("plan_change", {"query": "Claim"})
        revision = response[0].text.splitlines()[0].split("=")[1]
        tests.write_text('[Ignore] class Tests { [Fact] void Run() { new Account().Claim(); } }')
        self.file.write_text("class Account { public void Claim() { Save(); } }")
        result = await self.server.call_tool("review_change", {"previous": revision})
        text = result[0].text
        for expected in ("astra.missing_test", "受影响测试 0 项", "静态未触达", "Account.Claim"):
            self.assertIn(expected, text)
        self.assertNotIn("复测 Tests.Run", text)

    async def test_small_review_keeps_both_ends_of_a_long_chain(self):
        source = "namespace Product." + "Billing."*12 + """Core;
            class Account { public void Claim() { Pay(); } }
            class Suite { [Fact] void Test() { Account account = new Account(); account.Claim(); } }
        """
        self.file.write_text(source)
        response = await self.server.call_tool("plan_change", {"query": "Claim"})
        revision = response[0].text.splitlines()[0].split("=")[1]
        self.file.write_text(source.replace("Pay();", "Save();"))
        result = await self.server.call_tool("review_change", dict(previous=revision, budget=256))
        text = result[0].text
        self.assertLessEqual(len(text), 256)
        self.assertRegex(text, r"Account\.Claim → .*Suite\.Test")

    async def test_symlink_policy_rejected(self):
        outside = self.base / "external.toml"
        outside.write_text("rules = []", encoding="utf8")
        try:
            self.config.symlink_to(outside)
        except OSError:
            # Some Windows accounts cannot create links. Exercise the same check.
            with patch.object(Path, "is_symlink", autospec=True,
                              side_effect=lambda p: p.name == "astra.toml"):
                with self.assertRaisesRegex(ValueError, "astra.toml"):
                    await self.server.call_tool("check_architecture", {})
        else:
            with self.assertRaisesRegex(ValueError, "astra.toml"):
                await self.server.call_tool("check_architecture", {})

    async def test_clips_large_results(self):
        code = "class Account { public void Claim() {" + "Pay();" * 100 + "} }"
        self.file.write_text(code, encoding="utf8")
        plan = await self.server.call_tool("plan_change", {"query": "Claim"})
        key = re.search(r"Account\.Claim .*?@([0-9a-f]{16})", plan[0].text)[1]
        body = await self.server.call_tool("read_symbol", {"key": key, "budget": 256})
        self.assertEqual(len(body[0].text), 256)
        self.assertIn("未显示完", body[0].text)
        self.config.write_text('[[rules]]\nid="a"\nkind="forbid_type"\n'
                               'type="Pay"\nscope="**"\nmessage="' + "长"*MAX_CHARS + '"',
                               encoding="utf8")
        checks = await self.server.call_tool("check_architecture", {})
        self.assertEqual(len(checks[0].text), MAX_CHARS)
        self.assertIn("未显示完", checks[0].text)

    async def test_real_stdio_session(self):
        params = StdioServerParameters(
            command=sys.executable,
            args=["-B", "-m", "astra.mcp_server", str(SAMPLE)],
            cwd=PROJECT,
            env={"LOCALAPPDATA": str(self.base), "XDG_CACHE_HOME": str(self.base)},
        )
        async with asyncio.timeout(30), stdio_client(params) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()
                tools = (await session.list_tools()).tools
                self.assertEqual({t.name for t in tools},
                                 {"plan_change", "read_symbol", "check_architecture",
                                  "affected_tests", "review_change"})
                for tool in tools:
                    self.assertTrue(tool.annotations.readOnlyHint)
                    self.assertFalse(tool.inputSchema["additionalProperties"])
                result = await session.call_tool(
                    "plan_change", {"query": "RewardController.Claim 奖励", "budget": 2200})
                self.assertFalse(result.isError, result.content)
                text = result.content[0].text
                self.assertLessEqual(len(text), 2200)
                key = re.search(r"RewardController\.Claim .*?(@[0-9a-f]{16})", text)[1]
                body = await session.call_tool("read_symbol", {"key": key})
                self.assertFalse(body.isError, body.content)
                self.assertIn("EnsureAuthenticated();", body.content[0].text)
                tests = await session.call_tool("affected_tests", {"key": key})
                self.assertIn("SingleClaimKeepsExistingBehavior", tests.content[0].text)
                checks = await session.call_tool("check_architecture", {})
                self.assertFalse(checks.isError)
                self.assertIn("0 项问题", checks.content[0].text)
                invalid = await session.call_tool("check_architecture", {"repo": "."})
                self.assertTrue(invalid.isError)

    async def test_stdio_review_after_real_workspace_edit(self):
        code = """class Account {
    public void Claim() { Verify(); }
    void Verify() {}
}
class Suite {
    [Fact] void Test() { Account account = new Account(); account.Claim(); }
}"""
        self.file.write_text(code, encoding="utf8")
        self.config.write_text('[[rules]]\nid="gate"\nkind="require_guard"\ntype="Account"\n'
                               'methods=["Claim"]\nguard="Verify"\nmessage="' + "长"*1000 + '"',
                               encoding="utf8")
        params = StdioServerParameters(
            command=sys.executable, args=["-B", "-m", "astra.mcp_server", str(self.repo)],
            cwd=PROJECT, env={"LOCALAPPDATA": str(self.base), "XDG_CACHE_HOME": str(self.base)})
        async with asyncio.timeout(30), stdio_client(params) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()
                empty = await session.call_tool("review_change", {"previous": ""})
                self.assertTrue(empty.isError)
                self.assertIn("plan_change", empty.content[0].text)
                first = await session.call_tool("plan_change", {"query": "Account.Claim"})
                previous = first.content[0].text.splitlines()[0].split("=")[1]
                changed = code.replace("Verify();", "").replace("void Verify", "void Extra() {} void Verify")
                self.file.write_text(changed, encoding="utf8")
                for budget in (256, 4000):
                    response = await session.call_tool("review_change", dict(previous=previous, budget=budget))
                    self.assertFalse(response.isError, response.content)
                    text = response.content[0].text
                    self.assertLessEqual(len(text), budget)
                    for expected in ("阻断 1 项", "[gate]", "Account.Claim → Suite.Test",
                                     "静态未触达", "Account.Extra", "Sample.cs"):
                        self.assertIn(expected, text)
                self.assertIn("修改 Account.Claim", text)
                self.assertIn("新增 Account.Extra", text)
                self.assertEqual(self.file.read_text(encoding="utf8"), changed)
                self.assertEqual(set(self.repo.iterdir()), {self.file, self.config})


if __name__ == "__main__":
    unittest.main()
