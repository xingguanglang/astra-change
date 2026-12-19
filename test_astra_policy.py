import tempfile
import unittest
from pathlib import Path

from astra.csharp import analyze
from astra.policy import check, load_policy, parse_policy


FORBID = """
[[rules]]
id = "ui-no-domain"
kind = "forbid_type"
scope = "Assets/UI/**/*.cs"
type = "Inventory"
message = "界面只使用只读模型"
"""
RESTRICT = """
[[rules]]
id = "grant"
kind = "restrict_call"
type = "Inventory"
method = "Grant"
allow = ["Assets/Service/**", "Tests/Test?.cs"]
"""
GUARD = """
[[rules]]
id = "auth"
kind = "require_guard"
type = "RewardService"
methods = ["Claim", "ClaimAll"]
guard = "Auth.Ensure"
"""
PUBLIC = GUARD.replace('["Claim", "ClaimAll"]', '["*"]')
FIRST = PUBLIC + "first = true\n"


def inspect_files(config, files):
    return check({p: analyze(p, text) for p, text in files.items()}, parse_policy(config))


class PolicyTests(unittest.TestCase):
    def test_load_and_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            self.assertEqual(load_policy(repo), {"rules": []})
            self.assertEqual(check({}, load_policy(repo))[0]["rule"], "astra.no_rules")
            (repo / "astra.toml").write_text(GUARD, encoding="utf-8-sig")
            self.assertEqual(load_policy(repo), parse_policy(GUARD))

    def test_reject_bad_configuration(self):
        for config in [
            "ruels = []", "[rules]", "rules = [1]", "[[rules]",
            FORBID + "scopes = []", FORBID + FORBID, FORBID + "guard = 'Check'",
            FORBID.replace("Inventory", "A.B"), FORBID.replace("forbid_type", "forbid"),
            FORBID.replace("ui-no-domain", "astra.no_rules"),
            RESTRICT.replace('"Grant"', "42"), RESTRICT.replace('method = "Grant"', ""),
            GUARD.replace('["Claim", "ClaimAll"]', '"Claim"'),
            GUARD.replace('["Claim", "ClaimAll"]', "[]"),
            GUARD.replace('"ClaimAll"', '""'), GUARD.replace('"ClaimAll"', '"Claim"'),
            GUARD.replace("Auth.Ensure", "Auth..Ensure"), GUARD.replace('"auth"', "true"),
            GUARD.replace('"ClaimAll"', '"*"'), PUBLIC.replace('["*"]', '"*"'),
            PUBLIC + 'first = "true"', PUBLIC + "first = 1", FORBID + "first = true",
        ]:
            with self.subTest(config=config), self.assertRaises(ValueError):
                parse_policy(config)
        for pattern in ["", "../Assets/**", "Assets/**.cs", "Assets//UI", "/UI/*", "C:/UI"]:
            with self.subTest(pattern=pattern), self.assertRaises(ValueError):
                parse_policy(FORBID.replace("Assets/UI/**/*.cs", pattern))

    def test_forbid_rooted_path_and_syntax_only(self):
        code = "class UI { Inventory state; }"
        files = {p: code for p in ["Assets/UI/A.cs", "Assets/UI/A/B.cs",
                                    "X/Assets/UI/A.cs", "Assets/UI2/X.cs"]}
        files["Assets/UI/C.cs"] = 'class C { string s = "Inventory"; /* Inventory */ }'
        results = inspect_files(FORBID, files)
        self.assertEqual([r["path"] for r in results], ["Assets/UI/A.cs", "Assets/UI/A/B.cs"])
        for finding in results:
            self.assertEqual(finding["rule"], "ui-no-domain")
            self.assertIn("界面只使用只读模型", finding["message"])

    def test_authorized_receivers(self):
        code = """class Client {
    void Update(Inventory account, Other alt) {
        account.Grant(1);
        alt.Grant(1);
        Inventory.Grant(2);
    }
}"""
        paths = ["Assets/Service/X.cs", "Assets/Service/Sub/X.cs", "Tests/Test1.cs",
                 "Tests/Test11.cs", "Tests/Sub/Test1.cs", "Assets/Service2/X.cs"]
        results = inspect_files(RESTRICT, dict.fromkeys(paths, code))
        self.assertEqual([(r["path"], r["line"]) for r in results],
                         [(p, n) for p in sorted(paths[3:]) for n in [3, 5]])

    def test_parse_error(self):
        results = inspect_files(FORBID, {"Assets/UI/X.cs": "class Broken {"})
        self.assertEqual([r["rule"] for r in results], ["astra.parse_error"])

    def test_guard_every_overload_and_qualified_receiver(self):
        code = """namespace Game;
class RewardService {
    void Claim() => Auth.Ensure();
    void Claim(int n) => Other.Ensure();
    void ClaimAll() { /* Auth.Ensure(); */ }
}"""
        for target in ["RewardService", "Game.RewardService"]:
            results = inspect_files(GUARD.replace("RewardService", target), {"a.cs": code})
            self.assertEqual([(r["path"], r["line"]) for r in results],
                             [("a.cs", 4), ("a.cs", 5)])

    def test_guard_partial_type_in_two_files_and_scope(self):
        files = {
            "Api/A.cs": "partial class RewardService { void Claim() => Ensure(); }",
            "Api/B.cs": "partial class RewardService { void ClaimAll() => this.Ensure(); }",
        }
        config = GUARD.replace("Auth.Ensure", "Ensure")
        self.assertEqual(inspect_files(config, files), [])
        results = inspect_files(config + 'scope = "Api/A.cs"', files)
        self.assertEqual([(r["path"], r["rule"]) for r in results], [("astra.toml", "auth")])
        self.assertIn("ClaimAll", results[0]["message"])
        self.assertEqual(len(inspect_files(config, {})), 2)

    def test_public_wildcard_enforces_new_methods(self):
        code = """class RewardService {
    public RewardService() {}
    public int Count { get; set; }
    public void Claim() { /* session */ Auth.Ensure(); }
    private void Internal() {}
    internal void Detail() {}
    public void ClaimGift() { Send(); }
    public void Claim(int n) { Auth.Ensure(); }
}"""
        results = inspect_files(FIRST, {"Service.cs": code})
        self.assertEqual([(r["rule"], r["line"]) for r in results], [("auth", 7)])
        self.assertIn("RewardService.ClaimGift", results[0]["message"])

    def test_public_wildcard_requires_at_least_one_entry(self):
        results = inspect_files(PUBLIC, {"X.cs": "class RewardService { void Claim() {} }"})
        self.assertEqual([r["path"] for r in results], ["astra.toml"])
        self.assertIn("无法验证", results[0]["message"])

    def test_first_is_strict_and_opt_in(self):
        for body in ["Write(); Auth.Ensure();", "if (false) Auth.Ensure();",
                     "Wrap(Auth.Ensure());", "void Unused() { Auth.Ensure(); }"]:
            with self.subTest(body=body):
                files = {"X.cs": "class RewardService { public void Claim() {" + body + "} }"}
                self.assertEqual(inspect_files(PUBLIC, files), [])
                self.assertEqual(inspect_files(PUBLIC + "first = false", files), [])
                results = inspect_files(FIRST, files)
                self.assertEqual([r["rule"] for r in results], ["auth"])
                self.assertIn("首条语句", results[0]["message"])

    def test_reward_example_catches_future_entry(self):
        repo = Path(__file__).parent / "examples" / "rewards"
        path = "Api/RewardController.cs"
        source = (repo / path).read_text(encoding="utf-8-sig")
        policy = load_policy(repo)
        self.assertEqual(check({path: analyze(path, source)}, policy), [])
        source = source.replace("private void EnsureAuthenticated()",
                                "public void ClaimNew() { Send(); EnsureAuthenticated(); }\n"
                                "private void EnsureAuthenticated()")
        results = check({path: analyze(path, source)}, policy)
        self.assertEqual([r["rule"] for r in results], ["login-check"])
        self.assertIn("ClaimNew", results[0]["message"])

    def test_call_on_self(self):
        code = "namespace Game; class Inventory { void Run() { Grant(); this.Grant(); } }"
        results = inspect_files(RESTRICT, {"X.cs": code})
        self.assertEqual([r["rule"] for r in results], ["grant", "grant"])


if __name__ == "__main__":
    unittest.main()
