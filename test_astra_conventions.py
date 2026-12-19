"""Offline checks for manual, evidence-backed C# rule suggestions."""
from pathlib import Path
import unittest

from astra.conventions import infer, render_toml
from astra.graph import Graph
from astra.index import build, working_sources
from astra.policy import check, parse_policy


def project(*sources):
    return Graph(build({f"{i}.cs": code.encode() for i, code in enumerate(sources)}))


FIRST = """namespace Game;
partial class Controller {
    private void EnsureReady() {}
    public void Buy() {
        EnsureReady();
        Send();
    }
}"""
SECOND = """namespace Game;
partial class Controller {
    public void Sell() { this.EnsureReady(); }
}"""


class ConventionTests(unittest.TestCase):
    def test_rewards_example_round_trip(self):
        repo = Path(__file__).parent / "examples" / "rewards"
        graph = Graph(build(working_sources(repo)))
        suggestions = infer(graph)
        self.assertEqual(len(suggestions), 1)
        rule = suggestions[0]["rule"]
        self.assertEqual(rule["type"], "Astra.Rewards.RewardController")
        self.assertEqual(rule["guard"], "RewardController.EnsureAuthenticated")
        self.assertEqual(rule["methods"], ["*"])
        self.assertTrue(rule["first"])
        self.assertEqual({e["name"] for e in suggestions[0]["evidence"]}, {"Claim", "ClaimAll"})
        parsed = parse_policy(render_toml(suggestions))
        self.assertEqual(parsed["rules"], [rule])
        self.assertEqual(check(graph.snap.files, parsed), [])

    def test_partial_class_and_future_entry(self):
        before = project(FIRST, SECOND)
        suggestions = infer(before)
        self.assertEqual(suggestions[0]["evidence"], [
            dict(path="0.cs", line=5, name="Buy"), dict(path="1.cs", line=3, name="Sell")])
        self.assertEqual(infer(before, 3), [])
        with self.assertRaises(ValueError):
            infer(before, 1)
        extra = "namespace Game; partial class Controller { public void Buy(int n) { Send(); } }"
        after = project(FIRST, SECOND, extra)
        self.assertEqual(infer(after), [])
        self.assertEqual(len(check(after.snap.files, parse_policy(render_toml(suggestions)))), 1)
        self.assertEqual(infer(project(FIRST, SECOND.replace("Sell()", "Buy(int n)"))), [])

    def test_only_direct_known_unique_targets(self):
        auth = "class Auth { public static void Validate() {} }"
        client = "class Client { public void A(){Auth.Validate();} public void B(){Auth.Validate();} }"
        self.assertEqual(infer(project(client, auth))[0]["rule"]["guard"], "Auth.Validate")
        for inputs in [
            (client,), (client, auth, "namespace Other; " + auth),
            (client, auth.replace("Validate()", "Validate(int i)")),
            (client, auth, "class Incomplete {"),
            (FIRST, SECOND, "namespace Game; partial class Controller { void EnsureReady(int i){} }"),
            (FIRST, SECOND.replace("this.EnsureReady();", "if (false) this.EnsureReady();")),
            (FIRST, SECOND.replace("this.EnsureReady();", "Wrap(this.EnsureReady());")),
            (client.replace("Validate", "Log"), auth.replace("Validate", "Log")),
            (client.replace("Auth", "Debug"), auth.replace("Auth", "Debug")),
            (client.replace("Auth", "Console"), auth.replace("Auth", "Console")),
            (client, auth.replace("Validate() {}", "Validate() { Debug.Log(42); }")),
            (client.replace("Client", "ClientTests"), auth),
            (client.replace("public void A", "[Test] public void A"), auth),
            ("[TestFixture] " + client, auth),
        ]:
            with self.subTest(inputs=inputs):
                self.assertEqual(infer(project(*inputs)), [])

    def test_comment_paths_cannot_add_rules(self):
        self.assertEqual(parse_policy(render_toml([])), {"rules": []})
        suggestions = infer(project(FIRST, SECOND))
        suggestions[0]["evidence"][0]["path"] = 'odd\n[[rules]]\nid = "extra"\r'
        self.assertEqual(parse_policy(render_toml(suggestions))["rules"], [suggestions[0]["rule"]])


if __name__ == "__main__":
    unittest.main()
