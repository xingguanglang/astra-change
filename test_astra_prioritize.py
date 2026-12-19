"""Static test scheduling on in-memory C# snapshots. No C# code is executed."""
import json
import unittest

from astra.graph import Graph, impact
from astra.index import build
from astra.prioritize import prioritize


def graph(source):
    return Graph(build({"App.cs": source.encode()}))


def names(plan, group="selected"):
    return [t["name"] for t in plan[group]]


def changes(plan, row):
    return [plan["changes"][i]["name"] for i in row["covers"]]


SOURCE = """namespace N;
class C {
    int A() => 1; int B() => 1; int CValue() => 1;
    [Fact] void AOnly() { A(); }
    [Fact] void Both() { A(); B(); }
    [Fact] void Other() { CValue(); }
    [Fact] void All() { A(); B(); CValue(); }
    [Fact] void Untouched() {}
}"""


class PrioritizeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.a, cls.b = graph(SOURCE), graph(SOURCE.replace("=> 1", "=> 2"))
        cls.times = {"N.C.AOnly": 3, "N.C.Both": 4, "N.C.Other": 3, "N.C.All": 8}

    def test_marginal_gain_not_shortest_witness(self):
        plan = prioritize(self.a, self.b, budget_ms=7, durations=self.times)
        self.assertEqual(names(plan), ["N.C.Both", "N.C.Other"])
        self.assertEqual(changes(plan, plan["selected"][0]), ["N.C.A", "N.C.B"])
        self.assertEqual([t["gain"] for t in plan["selected"]], [2, 1])
        self.assertEqual(plan["used_ms"], 7)
        self.assertEqual(plan["covered_changes"], 3)
        self.assertEqual(plan["uncovered"], [])
        self.assertEqual(set(names(plan) + names(plan, "deferred")),
                         {t["name"] for t in impact(self.a, self.b)["tests"]})
        self.assertTrue(plan["full_regression"])
        self.assertEqual(plan, json.loads(json.dumps(plan)))

    def test_budget_limits_and_determinism(self):
        for limit, count in [(0, 0), (2, 0), (3, 1), (10**100, 4)]:
            with self.subTest(limit=limit):
                plan = prioritize(self.a, self.b, budget_ms=limit, durations=self.times)
                self.assertEqual(len(names(plan)), count)
                self.assertLessEqual(plan["used_ms"], limit)
                self.assertEqual(len(plan["deferred"]), 4-count)
                self.assertEqual(plan, prioritize(self.a, self.b, budget_ms=limit,
                                                  durations=dict(reversed(self.times.items()))))

    def test_old_graph_removal_new_graph_insertion_and_recursion(self):
        src = """class C {
            void Old() {} void Caller() { Old(); Loop(); } void Loop() { Caller(); }
            [Fact] void Recursive() { Loop(); }
        }"""
        plan = prioritize(graph(src), graph(src.replace("Old", "New")), budget_ms=1000)
        self.assertEqual(names(plan), ["C.Recursive"])
        self.assertCountEqual(changes(plan, plan["selected"][0]), ["C.Old", "C.New", "C.Caller"])
        self.assertEqual(plan["covered_changes"], 3)

    def test_old_witness_still_live_but_removed_test_gone(self):
        src = "class C { void A() {} [Fact] void Live() { A(); } [Fact] void Gone() { A(); } }"
        dst = "class C { [Fact] void Live() { A(); } }"
        plan = prioritize(graph(src), graph(dst), budget_ms=1000)
        self.assertEqual(names(plan), ["C.Live"])
        self.assertTrue(plan["selected"][0]["from_base"])
        self.assertEqual(changes(plan, plan["selected"][0]), ["C.A"])

    def test_signature_key_and_ambiguous_or_unknown_timings(self):
        src = """class C { int A() => 0;
            [Theory] void T(int i) { A(); } [Theory] void T(string s) { A(); }
            [Fact] void T2() { A(); }
        }"""
        plan = prioritize(graph(src), graph(src.replace("=> 0", "=> 1")), budget_ms=6,
                          durations={"C.T": 1, "C.T|void T(int i)": 6, "Bogus": 1})
        self.assertEqual(names(plan), ["C.T"])
        self.assertEqual(plan["selected"][0]["signature"], "void T(int i)")
        self.assertFalse(plan["selected"][0]["estimated"])
        self.assertEqual(plan["estimated"], 2)
        self.assertTrue(all(t["estimated"] and t["duration_ms"] == 1000 for t in plan["deferred"]))
        self.assertIn("1000", " ".join(plan["reasons"]))

    def test_changed_test_tie_break_and_test_only_fallback(self):
        src = "class C { int Run() => 0; [Fact] void A() { Run(); } [Fact] void Z() {} }"
        dst = src.replace("=> 0", "=> 1").replace("Z() {}", "Z() { Run(); }")
        plan = prioritize(graph(src), graph(dst), budget_ms=1000)
        self.assertEqual(names(plan), ["C.Z"])
        self.assertTrue(plan["selected"][0]["changed"])
        self.assertEqual(plan["total_changes"], 1)
        added = graph(src + "class NewTests { [Test] void Fresh() {} }")
        plan = prioritize(graph(src), added, budget_ms=1000)
        self.assertEqual(names(plan), ["NewTests.Fresh"])
        self.assertEqual(plan["total_changes"], 0)
        self.assertEqual(plan["selected"][0]["gain"], 0)

    def test_disabled_methods_classes_and_mixed_parameterized_cases(self):
        src = """class C {
            public static int Run() => 0;
            [Fact, Ignore] void A() { Run(); }
            [Test, Explicit] void B() { Run(); }
            [Test, Skip] void C1() { Run(); }
            [Fact(Skip = "later")] void D() { Run(); }
            [TestCase(1, Ignore = "no"), TestCase(2)] void E(int i) { Run(); }
            [TestCase(1, Explicit = true)] void F(int i) { Run(); }
            [Fact] void G() { /* Skip = true */ Run(); }
        }
        [Ignore] partial class Suite {}
        partial class Suite { [UnityTest] void H() { C.Run(); } }"""
        plan = prioritize(graph(src), graph(src.replace("=> 0", "=> 1")), budget_ms=99999)
        self.assertEqual(names(plan), ["C.E", "C.G"])
        self.assertEqual(plan["skipped"], 6)

    def test_no_evidence_and_no_changes(self):
        plan = prioritize(self.a, self.a, budget_ms=10000)
        self.assertEqual(plan["candidates"], 0)
        self.assertEqual(plan["uncovered"], [])
        plan = prioritize(graph("class X {}"), graph("class X { void A(){} }"), budget_ms=1)
        self.assertEqual(plan["total_changes"], 1)
        self.assertEqual(plan["uncovered"], [0])
        self.assertEqual(plan["used_ms"], 0)
        self.assertIn("全量", " ".join(plan["reasons"]))

    def test_validation_rejects_bool_floats_and_empty_keys(self):
        for value in [None, True, -1, 1.5, "12"]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                prioritize(self.a, self.b, budget_ms=value)
        for value in [[], {1: 2}, {" ": 2}, {"X": True}, {"X": -1}, {"X": 0}, {"X": 1.0}]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                prioritize(self.a, self.b, budget_ms=1, durations=value)


if __name__ == "__main__":
    unittest.main()
