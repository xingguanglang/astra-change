"""End-to-end checks of Astra's local analysis, Git baseline, CLI and change plan."""
from importlib.util import find_spec
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from astra.cli import read_policy, resolve, review
from astra.graph import Graph, impact, public_losses
from astra.index import build, working_sources
from astra.planner import counter, plan
from demo import API, EXAMPLE, QUERY, SERVICE, cases

POLICY = """[[rules]]
id = "entry"
kind = "require_guard"
type = "Controller"
methods = ["*"]
guard = "Check"
first = true
"""
SERVICE_SRC = b"namespace G; public class Service { public int Add(int x) => x+1; }"
CALLER = b"""namespace G;
public class Controller {
    private Service s;
    private void Check() {}
    public int Post(int x) { Check(); return s.Add(x); }
}
"""
TEST = b"""namespace G;
class Tests {
    [Fact] public void Legacy() { var c = new Controller(); c.Post(1); }
}
"""


def sample():
    return {"Service.cs": SERVICE_SRC, "Api/Controller.cs": CALLER, "Tests.cs": TEST}


class ProjectTest(unittest.TestCase):
    def test_incremental_and_content_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "ast.db"
            sources = sample()
            first = Graph(build(sources, db))
            self.assertEqual(first.stats()["parsed"], 3)
            self.assertEqual(build(sources, db).hits, 3)
            old_key = resolve(first, "G.Service.Add")
            sources["Service.cs"] = SERVICE_SRC.replace(b"x+1", b"x+2")
            second = Graph(build(sources, db))
            self.assertEqual(second.stats()["parsed"], 1)
            with self.assertRaises(ValueError):
                resolve(second, old_key)
            self.assertEqual(resolve(first, "G.Controller.Post"), resolve(second, "G.Controller.Post"))
            del sources["Service.cs"]
            self.assertEqual(build(sources, db).stats()["files"], 2)

    def test_old_and_new_path(self):
        src = sample()
        before = Graph(build(src))
        src["Service.cs"] = SERVICE_SRC.replace(b"x+1", b"x+2")
        after = Graph(build(src))
        self.assertEqual(public_losses(before, after), [])
        delta = impact(before, after)
        self.assertEqual([c["name"] for c in delta["changes"]], ["G.Service.Add"])
        self.assertEqual(delta["tests"][0]["chain"], ["G.Service.Add", "G.Controller.Post",
                                                      "G.Tests.Legacy"])
        del src["Service.cs"]
        deleted = Graph(build(src))
        self.assertTrue(public_losses(before, deleted))
        self.assertTrue(impact(before, deleted)["tests"][0]["from_base"])
        self.assertEqual(impact(before, before)["files"], [])

    def test_overloads_and_recursion(self):
        graph = Graph(build({"Methods.cs": b"""class C {
            void A() { B(); } void B() { A(); }
            void A(int x) {} [Fact] void T() { A(); }
        }"""}))
        with self.assertRaises(ValueError):
            resolve(graph, "C.A")
        tests, count = graph.tests([resolve(graph, "C.B")])
        self.assertEqual(count, 3)
        self.assertEqual(tests[0]["chain"], ["C.B", "C.A", "C.T"])

    def test_feature_demo(self):
        data = cases()
        policy = read_policy(EXAMPLE)
        base = Graph(build(data["baseline"]))
        complete = Graph(build(data["integrated"]))
        self.assertNotIn("ClaimAll", "\n".join(base.snap.sources.values()))
        mixed = plan(base, policy, QUERY, 4000, mode="hybrid")
        self.assertLessEqual(mixed["cost"], 4000)
        self.assertIn("RewardService.Claim", mixed["text"])
        self.assertIn("全文检索片段", mixed["text"])
        self.assertIn("login-check", mixed["text"])
        self.assertTrue(mixed["visible"])
        self.assertFalse(review(complete, policy, base, policy)["violations"])
        bypass = review(Graph(build(data["bypass"])), policy, base, policy)
        self.assertEqual({x["rule"] for x in bypass["violations"]},
                         {"login-check", "single-writer", "api-boundary"})
        self.assertTrue(all(x["path"] == API for x in bypass["violations"]))
        behavior = review(Graph(build(data["duplicate"])), policy, complete, policy)
        self.assertFalse(behavior["violations"])
        self.assertEqual(behavior["impact"]["files"], [SERVICE])
        self.assertEqual(len(behavior["impact"]["tests"]), 6)

    def test_api_alias_and_optional_arguments(self):
        src = {"A.cs": b"""using Coin=Game.Currency;
            public class Pay {
                public Coin Grant(int n=1) => new Coin(n);
                [Fact] public void Retry() { Grant(); }
            }"""}
        graph = Graph(build(src))
        self.assertEqual(len(graph.tests([resolve(graph, "Pay.Grant")])[0]), 1)
        changed = Graph(build({"A.cs": src["A.cs"].replace(b"Game.", b"Client.")}))
        self.assertEqual(len(public_losses(graph, changed)), 1)

    def test_overloaded_test_paths_and_missing_test(self):
        start = b"class Suite { void Save() {} }"
        end = b"""class Suite {
            void Save() {}
            [Theory] void Persist(int n) { Save(); }
            [Theory] void Persist(float n) { Save(); }
        }"""
        base = Graph(build({"Tests.cs": start}))
        new = Graph(build({"Tests.cs": end}))
        self.assertEqual(len(impact(base, new)["tests"]), 2)
        skip = Graph(build({"Tests.cs": end.replace(b"[Theory]", b"[Theory,Ignore]", 1)}))
        rule_ids = [r["rule"] for r in review(skip, {}, new)["violations"]]
        self.assertEqual(rule_ids.count("astra.missing_test"), 1)

    def test_hybrid_uses_whole_file_when_no_symbol_matches(self):
        graph = Graph(build({"A.cs": b"using System.Text; class C { void F() {} }"}))
        packet = plan(graph, {}, "System.Text", 1200, mode="hybrid")
        self.assertIn("using System.Text;", packet["text"])
        self.assertFalse(packet["anchors"])

    @unittest.skipUnless(find_spec("tiktoken"), "tiktoken extra is not installed")
    def test_literal_special_tokens_and_budget(self):
        graph = Graph(build(working_sources(EXAMPLE)))
        for unit in ("chars", "o200k_base"):
            for mode in ("symbols", "hybrid"):
                packet = plan(graph, read_policy(EXAMPLE), "领取奖励 <|endoftext|>", 1400,
                              unit, mode=mode)
                self.assertEqual(counter(unit)(packet["text"]), packet["cost"])
                self.assertLessEqual(packet["cost"], 1400)
        with self.assertRaises(ValueError):
            plan(graph, {}, "奖励", 15)
        with self.assertRaises(ValueError):
            plan(graph, {}, "XYZZYQWERTY123456789", 5000)

    def test_ignore_output_dirs_and_explicit_parser_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "obj").mkdir()
            (repo / "obj" / "Noise.cs").write_bytes(b"class Noise {}")
            (repo / "Bad.cs").write_bytes(b"class Bad {")
            actual = working_sources(repo)
            self.assertEqual(set(actual), {"Bad.cs"})
            result = review(Graph(build(actual)), {"rules": []})
            self.assertEqual({i["rule"] for i in result["violations"]},
                             {"astra.parse_error", "astra.no_rules"})


class GitTest(unittest.TestCase):
    def test_cli_subdirectory_and_tampered_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = root / "Example Space"
            app.mkdir()
            env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
            env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", PYTHONUTF8="1")

            def git(*args):
                return subprocess.check_output(
                    ["git", "-C", str(root), "-c", "user.name=Fixture",
                     "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false",
                     "-c", "core.hooksPath=" + str(root / "no-hooks"), *args],
                    env=env, text=True, encoding="utf-8")

            def cli(*args, code=0):
                res = subprocess.run([sys.executable, "-m", "astra", "check", str(app),
                                      "--base", "HEAD", "--no-cache", "--json", *args],
                                     cwd=Path(__file__).resolve().parent,
                                     env=env, capture_output=True, encoding="utf-8")
                self.assertEqual(res.returncode, code, res.stderr + res.stdout)
                return json.loads(res.stdout) if code != 2 else res.stderr

            for path, content in sample().items():
                file = app / path
                file.parent.mkdir(exist_ok=True)
                file.write_bytes(content)
            (root / "Unrelated.cs").write_bytes(b"class invalid {")
            (app / "astra.toml").write_text(POLICY, encoding="utf8")
            git("init", "-q")
            git("add", ".")
            git("commit", "-qm", "base")
            self.assertEqual(cli()["impact"]["changes"], [])
            (app / "Service.cs").write_bytes(SERVICE_SRC.replace(b"x+1", b"x+2"))
            out = root / "review.html"
            before = git("status", "--porcelain")
            report = cli("--html", str(out))
            self.assertEqual(report["impact"]["tests"][0]["name"], "G.Tests.Legacy")
            self.assertIn("G.Tests.Legacy", out.read_text(encoding="utf-8"))
            self.assertEqual(git("status", "--porcelain", "--", "Example Space"), before)
            (app / "Api/Controller.cs").write_bytes(CALLER.replace(b"Check();", b""))
            (app / "astra.toml").unlink()
            findings = cli(code=1)["violations"]
            self.assertEqual({v["rule"] for v in findings},
                             {"entry", "astra.policy_changed", "astra.no_rules"})
            (app / "astra.toml").write_text("wrong = 1", encoding="utf-8")
            self.assertTrue(cli(code=2))


if __name__ == "__main__":
    unittest.main()
