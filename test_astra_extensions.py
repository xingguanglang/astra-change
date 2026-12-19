"""Extension candidates only supplement test recommendations when requested."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from astra.graph import Graph
from astra.index import build
from astra.policy import check

LIB = """namespace Demo;
public interface IRules {}
public class Rules {
    public static IRules Current {get;}
}
public static class Extensions {
    public static int Limit(this IRules g, int x, int y = 0) => x+y;
}
"""
TESTS = """namespace Demo;
class Cases {
    [Fact] void A() { Rules.Current.Limit(1); }
    [Fact] void B(IRules arg) { arg.Limit(1,2); }
    [Fact] void C() { Unknown.Current.Limit(1); }
    [Fact] void D() { Rules.Current.Limit(); }
    [Fact] void E() { Rules.Current.Limit(1,2,3); }
}
"""


def sample(lib=LIB, tests=TESTS):
    return build({"Rules.cs": lib.encode(), "Cases.cs": tests.encode()})


def names(g):
    target = next(k for k,s in g.nodes.items() if s["owner"]=="Demo.Extensions")
    return sorted(t["name"] for t in g.tests([target])[0])


class Extensions(unittest.TestCase):
    def test_opt_in_static_property_and_typed_receiver(self):
        s = sample()
        self.assertEqual(names(Graph(s)), [])
        extended = Graph(s, extensions=True)
        self.assertEqual(names(extended), ["Demo.Cases.A","Demo.Cases.B"])
        self.assertEqual(len(extended.extension_edges), 2)
        self.assertEqual(len(extended.typed_edges), 0)
        self.assertEqual(names(Graph(s)), [])
        self.assertFalse(names(Graph(sample(LIB.replace("this IRules","IRules")), extensions=True)))

    def test_skip_ordinary_method_and_ambiguous_property(self):
        own = LIB.replace("interface IRules {}", "interface IRules { int Limit(int a, int b); }")
        self.assertEqual(names(Graph(sample(own), extensions=True)), ["Demo.Cases.A"])
        extra = "namespace Other { class Rules { public static IRules Current {get;} } }"
        snap = build({"Rules.cs":LIB.encode(),"Cases.cs":TESTS.encode(),"Other.cs":extra.encode()})
        self.assertEqual(names(Graph(snap,extensions=True)), ["Demo.Cases.B"])

    def test_arity_and_guard_separation(self):
        params = LIB.replace("int x, int y = 0) => x+y;", "params int[] items) => 0;")
        g = Graph(sample(params),extensions=True)
        self.assertEqual(names(g), ["Demo.Cases.A","Demo.Cases.B","Demo.Cases.D","Demo.Cases.E"])
        rule = dict(id="gate", kind="require_guard", type="Cases", methods=["A"],
                    guard="Extensions.Limit", first=True)
        self.assertEqual([r["rule"] for r in check(g.snap.files, dict(rules=[rule]))], ["gate"])
        with self.assertRaises(ValueError):
            Graph(sample(), dict(errors=0), extensions=True)

    def test_cli_marks_only_estimated_paths(self):
        with TemporaryDirectory() as d:
            root=Path(d)
            (root/"Rules.cs").write_text(LIB)
            (root/"Cases.cs").write_text(TESTS)
            result = json.loads(subprocess.check_output([sys.executable, "-B", "-m", "astra",
                "impact", root, "Demo.Extensions.Limit", "--extensions", "--json", "--no-cache"]))
            self.assertEqual(result["extension_edges"],2)
            self.assertTrue(all(t["extension_candidate"] for t in result["tests"]))
