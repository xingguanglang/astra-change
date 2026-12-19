"""Old, measured per-test line evidence stays separate from static reach."""
from copy import deepcopy
import unittest

from astra.graph import Graph
from astra.index import build
from astra.prioritize import prioritize

SRC = """class Account {
    public int Rate(int x) {
        if (x == 0)
            return 12;
        return x;
    }
}
class Cases {
    [Fact] void A() { new Account().Rate(8); }
    [Fact] void B() { new Account().Rate(0); }
    [Fact] void Indirect() { InvokeByName(); }
}"""


def graph(text):
    return Graph(build({"Account.cs": text.encode()}))


class ObservedTests(unittest.TestCase):
    def setUp(self):
        self.a = graph(SRC)
        self.b = graph(SRC.replace("return 12;", "return 17;"))
        self.raw = dict(schema=1, hashes=self.a.snap.hashes,
                        tests={"Cases.A": {"Account.cs": [3, 5]},
                               "Cases.B": {"Account.cs": [3, 4, 4]}})

    def test_separate_historical_evidence_from_static(self):
        plan = prioritize(self.a, self.b, budget_ms=1000, coverage=self.raw)
        item, = plan["selected"]
        self.assertEqual(item["name"], "Cases.B")
        self.assertEqual(item["observed"], [{"path":"Account.cs","line":4}])
        self.assertEqual(item["observed_gain"], 1)
        self.assertEqual(plan["historical_lines"], 1)
        self.assertTrue(plan["full_regression"])

    def test_observed_test_can_surface_despite_missing_static_link(self):
        self.raw["tests"] = {"Cases.Indirect":{"Account.cs":[4]}}
        plan = prioritize(self.a, self.b, budget_ms=10, coverage=self.raw,
                          durations={"Cases.Indirect":10})
        item, = plan["selected"]
        self.assertEqual(item["name"], "Cases.Indirect")
        self.assertEqual((item["chain"], item["covers"]), ([], []))
        self.assertEqual(plan["covered_changes"], 0)
        self.assertEqual(plan["historical_lines"], 1)

    def test_never_use_future_lines_changed_tests_or_ignored_tests(self):
        after = graph(SRC.replace("return 12;", "return 17;")
                        .replace("Rate(0);", "Rate(10);"))
        plan = prioritize(self.a, after, budget_ms=3000, coverage=self.raw)
        self.assertEqual(plan["historical_lines"], 0)
        self.assertEqual(plan["unmatched_tests"], 1)
        insert_only = graph(SRC.replace("return 12;", "return 12;\n        if(x==7) return -1;"))
        plan = prioritize(self.a, insert_only, budget_ms=3000, coverage=self.raw)
        self.assertEqual(plan["historical_lines"], 0)
        hidden = graph(SRC.replace("class Cases", "[Ignore] class Cases")
                       .replace("return 12;", "return 17;"))
        plan = prioritize(self.a, hidden, budget_ms=3000, coverage=self.raw)
        self.assertEqual(plan["selected"], [])

    def test_fail_on_wrong_version_or_invalid_witness_data(self):
        for bad in [dict(schema=True), dict(schema=2), dict(hashes={}), dict(tests=[]),
                    dict(tests={"Cases.A":{"Other.cs":[5]}}),
                    *[dict(tests={"Cases.B":{"Account.cs":[n]}}) for n in (0,-1,True,100,"4")]]:
            data = {**deepcopy(self.raw), **bad}
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                prioritize(self.a, self.b, budget_ms=1000, coverage=data)
