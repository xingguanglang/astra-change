"""Exercise baseline test loss through the real C# parser and graph."""
import unittest

from astra.graph import Graph, lost_tests
from astra.index import build


def snapshot(files):
    if isinstance(files, str):
        files = {"Tests.cs": files}
    graph = Graph(build({path: text.encode() for path, text in files.items()}))
    if graph.stats()["errors"]:
        raise AssertionError(graph.stats()["errors"])
    return graph


ACTIVE = """namespace App;
class Cart {
    [Fact] public void Save() {}
}
"""
SKIPPED = ACTIVE.replace("[Fact]", '[Xunit.FactAttribute(Skip = "later")]')


class DisabledTests(unittest.TestCase):
    def test_method_level_skip_is_not_a_deletion(self):
        before = snapshot(ACTIVE)
        for text in (SKIPPED, ACTIVE.replace("[Fact]", "[Test, Explicit]"),
                     ACTIVE.replace("[Fact]", '[TestMethod, Ignore("later")]')):
            with self.subTest(source=text):
                issue, = lost_tests(before, snapshot(text))
                self.assertEqual(issue["rule"], "astra.missing_test")
                self.assertEqual((issue["path"], issue["line"]), ("Tests.cs", 3))
                self.assertTrue(issue["from_base"])
                self.assertIn("已禁用", issue["message"])
                self.assertIn("App.Cart.Save", issue["message"])

    def test_class_level_skip_in_another_partial_disables_nested_tests_only(self):
        files = {
            "Config.cs": "namespace Shop; partial class Suite {}",
            "Suite.cs": """namespace Shop; partial class Suite {
                [Test] void Pay() {}
                class Nested { [Fact] void Retry() {} }
            }""",
            "Other.cs": "namespace Other; class Suite { [Test] void Pay() {} }",
        }
        before = snapshot(files)
        files["Config.cs"] = 'namespace Shop; [NUnit.Framework.Ignore("later")] partial class Suite {}'
        after = snapshot(files)
        self.assertEqual([i["path"] for i in lost_tests(before, after)], ["Suite.cs", "Suite.cs"])
        self.assertEqual(lost_tests(after, before), [])
        self.assertEqual(lost_tests(after, after), [])

    def test_mixed_cases_skip_only_when_last_enabled_case_is_lost(self):
        mixed = """class Suite {
            [TestCase(1, Ignore = "later")]
            [TestCase(2, Explicit = false)]
            void Pay(int amount) {}
            [Fact(Skip = null)] void Pay() { /* Skip */ }
        }"""
        after = snapshot(mixed.replace("Explicit = false", "Explicit = true"))
        issue, = lost_tests(snapshot(mixed), after)
        self.assertIn("Pay(int amount)", issue["message"])
        self.assertIn("已禁用", issue["message"])
        self.assertEqual(lost_tests(after, snapshot(mixed)), [])
        remaining, = lost_tests(after, snapshot("class Suite {}"))
        self.assertIn("Pay()", remaining["message"])

    def test_moving_is_allowed_but_not_moving_and_disabling(self):
        before = snapshot(ACTIVE)
        self.assertEqual(lost_tests(before, snapshot({"Moved.cs": ACTIVE})), [])
        issue, = lost_tests(before, snapshot({"Moved.cs": SKIPPED}))
        self.assertIn("已禁用", issue["message"])
        self.assertEqual(lost_tests(snapshot(SKIPPED), snapshot("class Other {}")), [])

    def test_changed_signature_removed_marker_or_deleted_method(self):
        before = snapshot(ACTIVE)
        for text in (ACTIVE.replace("Save()", "Save(int n)"), ACTIVE.replace("[Fact]", ""),
                     "namespace App; class Cart {}"):
            with self.subTest(source=text):
                issue, = lost_tests(before, snapshot(text))
                self.assertIn("改签名", issue["message"])
                self.assertNotIn("已禁用", issue["message"])

    def test_a_twin_in_another_project_does_not_mask_a_loss(self):
        a, b = "Unit/Cart.cs", "Integration/Cart.cs"
        before = snapshot({a: ACTIVE, b: ACTIVE})
        issue, = lost_tests(before, snapshot({a: SKIPPED, b: ACTIVE}))
        self.assertEqual(issue["path"], a)
        self.assertIn("已禁用", issue["message"])
        self.assertEqual(lost_tests(before, snapshot({a: ACTIVE, "Moved.cs": ACTIVE})), [])
        issue, = lost_tests(snapshot({a: SKIPPED, b: ACTIVE}), snapshot({a: SKIPPED}))
        self.assertEqual(issue["path"], b)
        self.assertNotIn("已禁用", issue["message"])


if __name__ == "__main__":
    unittest.main()
