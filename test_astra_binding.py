"""On all platforms verify the join. On Windows exercise real C# overloads."""
from pathlib import Path
import unittest

from astra.graph import Graph
from astra.index import build, working_sources
from astra.policy import check
from astra.graph import call_sites as _sites, binding_shifts


SRC = {
    "Ledger.cs": """
namespace Rewards {
    public class Ledger {
        public void Pay(int amount) { }
        public void Pay(string item) { }
    }
}""",
    "RewardTests.cs": """
namespace Rewards {
    public class TestAttribute : System.Attribute {}
    class RewardTests {
        [Test] void Coins() { /* 金币🪙 */ var ledger = new Ledger(); ledger.Pay(4); }
        [Test] void Item() { var ledger = new Ledger(); ledger.Pay("key"); }
    }
}"""
}
BASE = Path(__file__).parent


def snapshot(sources):
    return build({p: raw.encode() for p, raw in sources.items()})


def coin_tests(graph):
    key = next(k for k, s in graph.nodes.items() if "Pay(int" in s["signature"])
    return {x["name"].split(".")[-1] for x in graph.tests([key])[0]}


class BindingTests(unittest.TestCase):
    def test_chain_spans_and_ambiguous_ids(self):
        a = dict(path="C.cs", start=5, end=10, target_id="M:C.Open")
        b = dict(a, end=18, target_id="M:C.Close")
        self.assertEqual(len(_sites([a, b])), 2)
        self.assertEqual(_sites([a, a, dict(b, target_id=None)]), {})

    def test_single_branch_rebinding_is_not_an_interaction(self):
        hashes = {k: {"C.cs": "same"} for k in ("left", "right", "combined")}
        a = dict(path="C.cs", line=1, start=5, end=10, target_id="M:C.Open")
        b = dict(a, target_id="M:D.Open")
        sites = dict(left=_sites([a]), right=_sites([b]), combined=_sites([a]))
        self.assertEqual(binding_shifts(hashes, sites), ([], 1))
        # Both sides have the caller but we cannot infer one side's target.
        sites["left"] = {}
        self.assertEqual(binding_shifts(hashes, sites), ([], 0))
        # Make the caller unique to the right branch. Only its old target counts.
        hashes["left"]["C.cs"] = "other"
        rows, count = binding_shifts(hashes, sites)
        self.assertEqual(count, 1)
        self.assertEqual(rows[0]["previous"], {"right": "M:D.Open"})
        self.assertEqual(rows[0]["target"], "M:C.Open")

    def test_join_does_not_mutate_the_shared_syntax_tree(self):
        s = snapshot(SRC)
        self.assertEqual(coin_tests(Graph(s)), {"Coins", "Item"})
        bindings = []
        for argument, declaration in [(b"4", b"int"), (b'"key"', b"string")]:
            expr = b"ledger.Pay(" + argument + b")"
            start = SRC["RewardTests.cs"].encode().index(expr)
            bindings.append(dict(name="Pay", type="Rewards.Ledger", path="RewardTests.cs",
                                 start=start, end=start + len(expr),
                                 target_path="Ledger.cs", target_start=SRC["Ledger.cs"].encode().index(
                                     b"public void Pay(" + declaration)))
        graph = Graph(s, dict(bindings=bindings, unbound=0, external=0, errors=0))
        self.assertEqual(coin_tests(graph), {"Coins"})
        self.assertEqual(graph.stats()["compiler_edges"], 2)
        self.assertEqual(coin_tests(Graph(s)), {"Coins", "Item"})

    def test_invalid_compilation_is_not_treated_as_verified(self):
        with self.assertRaisesRegex(ValueError, "CS0246"):
            Graph(snapshot(SRC), dict(errors=1, diagnostics=["CS0246 missing"]))

class RealBindings(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from astra.compiler import probe
        try:
            probe()
        except ValueError as exc:
            raise unittest.SkipTest(str(exc)) from exc

    def test_compiler_binding_of_overload_partial_alias_and_emoji(self):
        from astra.compiler import analyze
        sources = dict(SRC)
        sources["Controller.cs"] = """
        namespace Rewards {
            partial class Controller {
                Ledger _ledger = new Ledger();
                public void Process() { Get().Pay(5); }
            }
        }
        """
        sources["Fields.cs"] = """
        namespace Rewards {
            partial class Controller { Ledger Get() => _ledger; }
        }
        """
        data = analyze(sources)
        plain = snapshot(sources)
        graph = Graph(plain, data)
        self.assertEqual(coin_tests(graph), {"Coins"})
        self.assertGreaterEqual(graph.compiler["matched"], 4)
        p = {"rules": [dict(id="writer", kind="restrict_call", type="Ledger",
                            method="Pay", allow=["RewardTests.cs"])]}
        self.assertEqual(check(plain.files, p), [])
        self.assertEqual([x["path"] for x in check(graph.snap.files, p)], ["Controller.cs"])

    def test_bundled_reward_fixture(self):
        from astra.compiler import analyze
        s = build(working_sources(BASE / "examples/rewards"))
        graph = Graph(s, analyze(s.sources))
        self.assertGreater(graph.compiler["matched"], 10)
        grant = next(k for k, sym in graph.nodes.items() if sym["name"] == "ClaimLocked")
        self.assertEqual(len(graph.tests([grant])[0]), 6)

    def test_overload_shift_real_git_without_checkout(self):
        from astra.pair import audit
        from tools.demo_pair import fixture
        with fixture() as (root, a, b):
            self.assertEqual(audit(root, a, b)["status"], "clean")
            result = audit(root, a, b, use_compiler=True)
            self.assertFalse((root / "Checkout.cs").exists())
        self.assertEqual(result["status"], "interaction")
        self.assertEqual(result["compiler"]["compared_sites"], 2)
        issue, = result["findings"]["combined"]
        self.assertEqual(issue["rule"], "astra.binding_shift")
        self.assertEqual((issue["path"], issue["line"]), ("Checkout.cs", 10))
        self.assertIn("System.Int64", issue["previous"]["right"])
        self.assertIn("System.Int32", issue["target"])

    def test_constructor_and_method_at_same_start(self):
        from astra.compiler import analyze
        sources = {"C.cs": """class C {
           public C() {}
           public C F(int v) => this;
           public C F(string s) => this;
           C Test() => new C().F(1).F("s");
        }"""}
        graph = Graph(snapshot(sources), analyze(sources))
        self.assertEqual(graph.compiler["matched"], 3)
        self.assertEqual(len(graph.typed_edges), 3)
