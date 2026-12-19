"""No Unity runtime, compiler, network, or external source files required."""
import json
import unittest

from astra.csharp import analyze
from astra.policy import check


class CSharpTests(unittest.TestCase):
    def parse(self, text):
        result = analyze("Game.cs", text)
        self.assertFalse(result["error"])
        self.assertEqual(json.loads(json.dumps(result)), result)
        return result["symbols"]

    def test_partial_overloads_fields_docs_and_tests(self):
        code = """namespace Game.Core;
public partial class 奖励 {
    int coins; // unrelated
    /// Claim rewards
    /// <returns>Points</returns>
    [NUnit.Framework.TestCaseAttribute(42), Category("Play")]
    public int Claim(int amount) {
        _inv?.Grant<int>(amount, 1);
        return amount;
    }
    int Claim() => Claim(5);
}
partial class 奖励 {
    private readonly Game.Inventory<Item>? _inv;
}
"""
        symbols = self.parse(code.replace("\n", "\r\n"))
        self.assertEqual(symbols[0]["owner"], "Game.Core")
        a, b = [x for x in symbols if x["name"] == "Claim"]
        self.assertEqual(a["owner"], "Game.Core.奖励")
        self.assertEqual((a["line"], a["end"]), (6, 10))
        self.assertEqual(a["attributes"], ["TestCase", "Category"])
        self.assertTrue(a["test"] and a["public"])
        self.assertIn("Claim rewards", a["docs"])
        self.assertNotIn("unrelated", a["docs"])
        self.assertEqual(a["signature"], "public int Claim(int amount)")
        start = code.replace("\n", "\r\n").encode().index(b".Grant<int>")
        self.assertEqual(a["calls"], [dict(name="Grant", receiver="Inventory", line=8, arity=2,
                                         start=start, end=start + len(b".Grant<int>(amount, 1)"))])
        self.assertEqual((b["arity"], a["arity"]), (0, 1))
        self.assertFalse(b["test"] or b["public"])
        self.assertEqual(b["signature"], "int Claim()")
        self.assertEqual(b["calls"][0]["receiver"], "")

    def test_local_scope_receiver_inference_and_noncode(self):
        symbols = self.parse('''namespace Game {
class Shop {
    Inventory bag;
    Wallet Wallet { get => Load(); set => Save(value); }
    public Shop() { Init(); }
    public void Pay(Ledger bag, params string[] text) {
        // Fake.Deleted();
        var msg = "Noise.Ignore()";
        bag.Record(); this.bag.Spend(2); Wallet.Deposit(3);
        { var local = new Game.Cart<int>(); local.Checkout(); }
        Game.Platform.Events.Send(); unknown.Skip(); nameof(NoCall);
    }
}
}''')
        self.assertEqual(symbols[2]["signature"], "Wallet Wallet { get; set; }")
        self.assertEqual(symbols[3]["kind"], "constructor")
        method = symbols[-1]
        self.assertEqual(method["arity"], 2)
        by_name = {c["name"]: c["receiver"] for c in method["calls"]}
        self.assertEqual(by_name, dict(Record="Ledger", Spend="Inventory", Deposit="Wallet",
                                       Cart="Cart", Checkout="Cart", Send="Events", Skip="unknown"))
        self.assertFalse({"Noise", "Ignore", "Fake", "Deleted"} & set(method["refs"]))
        self.assertIn("Cart", method["refs"])

    def test_preprocessor_nested_interface_and_individual_initializers(self):
        symbols = self.parse("""namespace A { namespace B {
public class Outer {
    int a = One(), b = Two();
#if FEATURE
    [UnityTest] public void Run() => Start();
#else
    void Fallback() {}
#endif
    public interface IShop { void Buy(); }
}
} }""")
        outer, a, b, run, fallback, inner, buy = symbols
        self.assertEqual((a["name"], b["name"]), ("a", "b"))
        self.assertEqual([x["calls"][0]["name"] for x in (a,b)], ["One", "Two"])
        self.assertEqual((run["line"], fallback["line"]), (5, 7))
        self.assertTrue(run["test"] and buy["public"])
        self.assertEqual(buy["owner"], "A.B.Outer.IShop")
        self.assertFalse(outer["calls"] or inner["calls"])

    def test_incomplete_tree(self):
        self.assertEqual(analyze("bad.cs", "class Bad { void M("),
                         {"path": "bad.cs", "error": True, "symbols": []})

    def test_linq_alias_and_unity_coroutine(self):
        code = '''using Bag = Game.Inventory;
namespace Game.Tests;
[TestFixture] class InventoryTests {
    [UnityEngine.TestTools.UnityTestAttribute, Timeout(400)]
    public IEnumerator Play([ValueSource(nameof(Frames))] int frames) {
        var result = from Bag b in bags where b.Valid() select b.Claim();
        var chosen = bags.Where((Bag x) => x.Ok()).ToList();
        if (item is Bag slot) slot.Grant();
        Bag.Clear();
        var x1 = new Bag();
        x1?.Find()?.Load();
        yield return SceneManager.LoadSceneAsync("Ignore.Me");
        yield return new WaitForSeconds(1.0f);
    }
}'''
        method = self.parse(code)[-1]
        self.assertTrue(method["test"])
        self.assertEqual(method["arity"], 1)
        calls = {c["name"]:c["receiver"] for c in method["calls"]}
        for key in ("Valid", "Claim", "Ok", "Grant", "Inventory", "Clear", "Find"):
            self.assertEqual(calls[key], "Inventory")
        self.assertEqual(calls["LoadSceneAsync"], "SceneManager")
        self.assertIn("ToList", calls)
        self.assertNotIn("Ignore", method["refs"])
        self.assertIn("Inventory", method["refs"])

    def test_utf8_byte_ranges_same_line_and_elif(self):
        code = """class 任务 {
#if UNITY_EDITOR
    [Test] void A() {} void B() => Open();
#elif DEBUG
    public int C => 1;
#else
    public int D => 2;
#endif
}"""
        _, a, b, c, d = self.parse(code)
        self.assertEqual([s["line"] for s in (a,b,c,d)], [3,3,5,7])
        for sym, expected in ((a,"[Test] void A() {}"),(b,"void B() => Open();")):
            self.assertEqual(code.encode()[sym["start_byte"]:sym["end_byte"]].decode(), expected)

    def test_no_doc_leakage(self):
        code = """class T {
    /// old

    void First() {} // no
    /* local */ void Second() {}
}"""
        _, first, second = self.parse(code)
        self.assertFalse(first["docs"])
        self.assertEqual(second["docs"], "/* local */")

    def test_first_call_is_exactly_the_outer_statement(self):
        for statement, expected in (
            ("/* why */ Guard();", "Guard"),
            ("// why\n auth.Guard();", "Guard"),
            ("Wrap(Guard());", "Wrap"),
            ("if (false) { Guard(); }", None),
            ("var x = Guard();", None),
            ("auth?.Guard();", None),
            ("new Guard();", None),
            ("Action x = () => Guard();", None),
            ("void Local() { Guard(); }", None),
            ("return Guard();", None),
            ("\n#if DEV\n Guard();\n#endif\n", None),
        ):
            with self.subTest(statement=statement):
                method = self.parse("class X { void M(Auth auth) { " + statement + " } }")[-1]
                self.assertEqual((method["first_call"] or {}).get("name"), expected)
        self.assertIsNone(self.parse("class X { X() { Guard(); } }")[-1]["first_call"])

    def test_unity_version_switches_cover_each_arm_and_deduplicate(self):
        code = """class C {
    void Load() {
        Check();
        var obj =
#if VERSION
            Api.Current<Item>();
#else
            Api.Legacy<Item>();
#endif
        Handle(obj);
    }
"""
        for i in range(3):
            code += f"""    T Get{i}() =>
#if VERSION
        Api.Current<T>();
#else
        Api.Legacy<T>();
#endif
"""
        symbols = self.parse(code + "}")
        self.assertEqual(len(symbols), 9)  # One type, two distinct variants per method.
        for name in ("Load", "Get0", "Get1", "Get2"):
            variants = [s for s in symbols if s["name"] == name]
            self.assertEqual(len(variants), 2)
            self.assertEqual({c["name"] for s in variants for c in s["calls"] if c["receiver"] == "Api"},
                             {"Legacy", "Current"})
            for s in variants:
                self.assertEqual(len({"Legacy", "Current"} & set(s["refs"])), 1)
                self.assertEqual(s["first_call"]["name"] if s["first_call"] else None,
                                 "Check" if name == "Load" else None)
        self.assertEqual({c["line"] for s in symbols if s["name"] == "Load"
                          for c in s["calls"] if c["receiver"] == "Api"}, {6, 8})

    def test_unsupported_branches_fail_closed(self):
        arm = "int Pick() =>\n#if FLAG\n A();\n#else\n B();\n#endif\n"
        repeated = "".join(arm.replace("Pick", f"Pick{n}") for n in range(5))
        self.assertEqual(len(self.parse("class C {\n" + repeated + "}")), 11)
        for case in (
            arm.replace("B();", "B( ;"),
            "".join(arm.replace("Pick", f"Pick{n}").replace("FLAG", f"FLAG{n}") for n in range(5)),
            "#define FLAG\n" + arm,
            arm + "\n#if OTHER\nvoid A() {}\n#else\nvoid B() {}\n#endif\n",
        ):
            with self.subTest(case=case):
                result = analyze("Broken.cs", "class C {\n" + case + "}")
                self.assertTrue(result["error"])
                self.assertFalse(result["symbols"])

    def test_alternate_signatures_and_optional_tests(self):
        source = """class Api {
#if LEGACY || COMPAT
    public void Save(string key)
#else
    public void Save(string? key = null)
#endif
    { Guard(); }
#if TEST
    [Fact] public void Spec() { Save(); }
#endif
    int Read() =>
#if LEGACY || COMPAT
        Old();
#else
        New();
#endif
}"""
        syms = self.parse(source)
        save = [s for s in syms if s["name"] == "Save"]
        self.assertEqual({s["min_arity"] for s in save}, {0, 1})
        self.assertTrue(all(s["first_call"]["name"] == "Guard" for s in save))
        self.assertEqual(sum(s["test"] for s in syms), 1)
        changed = source.replace("Save(string?", "Remove(string?")
        self.assertTrue(analyze("Api.cs", changed)["error"])

    def test_alternate_calls_cannot_lend_a_guard_to_the_other_branch(self):
        code = """class Api {
    public void Save() {
        Begin();
#if DEV
        Guard();
#else
        Skip();
#endif
    }
}"""
        record = analyze("Api.cs", code)
        self.assertFalse(record["error"])
        rule = dict(id="must", kind="require_guard", type="Api", methods=["Save"], guard="Guard")
        self.assertEqual([v["rule"] for v in check({"Api.cs":record}, {"rules":[rule]})], ["must"])
        for source in (code.replace("Begin();", ""),
                       code.replace("#else\n        Skip();", "")):
            alternate = analyze("Api.cs", source)
            self.assertFalse(alternate["error"])
            # A declaration remains searchable even if a conditional guard is not universal.
            for first in (False, True):
                findings = check({"Api.cs": alternate}, {"rules": [dict(rule, first=first)]})
                self.assertIn("must", [issue["rule"] for issue in findings])

    def test_whole_private_method_variants_keep_calls_ranges_and_guards_separate(self):
        source = """namespace App;
class C {
    // 两个完整方法，签名不同
#if MODERN
    private static int Pick(ReadOnlySpan<char> key) { Guard(); return Fast.Read(key); }
#else
    private static int Pick(string key) { Inventory.Write(key); return 0; }
#endif
    public int Read(string key) {
#if MODERN
        return Pick(key.AsSpan());
#else
        return Pick(key);
#endif
    }
    int Other() =>
#if EXTRA
        A();
#else
        B();
#endif
}"""
        symbols = self.parse(source)
        self.assertEqual(len(symbols), 7)  # Type + two records for each method.
        variants = [s for s in symbols if s["name"] == "Pick"]
        self.assertEqual([s["line"] for s in variants], [5, 7])
        self.assertEqual([s["first_call"]["name"] for s in variants], ["Guard", "Write"])
        self.assertEqual([[c["name"] for c in s["calls"]] for s in variants],
                         [["Guard", "Read"], ["Write"]])
        for s in variants:
            self.assertEqual(s["owner"], "App.C")
            self.assertEqual(source.encode()[s["start_byte"]:s["end_byte"]].decode(),
                             source.splitlines()[s["line"] - 1].strip())
        guard = dict(id="guard", kind="require_guard", type="App.C", methods=["Pick"], guard="Guard")
        restricted = dict(id="write", kind="restrict_call", type="Inventory", method="Write",
                          allow=["Domain/**"])
        for first in (False, True):
            rules = {"rules": [dict(guard, first=first), restricted]}
            findings = check({"Game.cs": dict(error=False, symbols=symbols)}, rules)
            self.assertCountEqual([(v["rule"], v["line"]) for v in findings],
                                  [("guard", 7), ("write", 7)])
        guarded = source.replace("Inventory.Write(key);", "Guard(); Inventory.Write(key);")
        self.assertEqual(check({"Game.cs": analyze("Game.cs", guarded)},
                               {"rules": [dict(guard, first=True)]}), [])

    def test_private_pair_requires_whole_matching_declarations(self):
        def sample(a, b):
            # The conditional expression requires actual per-configuration trees.
            return ("class C {\n#if FLAG\n" + a + "\n#else\n" + b + "\n#endif\n"
                    "int M() =>\n#if FLAG\n A();\n#else\n B();\n#endif\n}")

        a = "private int Pick(int key) => A(key);"
        b = "private int Pick(string key) => B(key);"
        self.assertEqual([s["line"] for s in self.parse(sample(a, b)) if s["name"] == "Pick"],
                         [3, 5])
        for left, right in (
            (a, b.replace("Pick", "Other")), (a, b.replace("int Pick", "bool Pick")),
            (a, b.replace("key", "value")), (a, b.replace("string key", "string key, int n")),
            (a, b.replace("private", "private static")), (a, ""),
            (a + " private int field;", b), (a, b + " private int Extra() => 0;"),
            ("private int field;", "private string field;"),
            ("private C() { A(); }", "private C() { B(); }"),
            ("[Test] " + a, "[Test, Ignore] " + b),
            ("[Fact] " + a, "[Fact] " + b),
            (a, b.replace("B(key)", "B(")),
            *((a.replace("private", mod), b.replace("private", mod))
              for mod in ("", "public", "internal", "protected", "private partial")),
        ):
            with self.subTest(left=left, right=right):
                record = analyze("Game.cs", sample(left, right))
                self.assertTrue(record["error"])
                self.assertEqual(record["symbols"], [])

    def test_top_level_and_using_directives_are_checked(self):
        rules = {"rules": [
            dict(id="type", kind="forbid_type", scope="Api/**", type="Inventory"),
            dict(id="call", kind="restrict_call", type="Inventory", method="TryAdd", allow=["Domain/**"]),
        ]}
        for source, line in [
            ("Inventory.TryAdd(1); class ProgramInfo {}", 1),
            ("using I = global::Game.Inventory;\nI.TryAdd(1);", 2),
            ("using static Game.Inventory;\nTryAdd(1);", 2),
            ("namespace Api { using static Game.Inventory;\nclass C { void F(){ TryAdd(1); } } }", 2),
            ("var store = new Game.Inventory();\nstore.TryAdd(1);", 2),
            ("Inventory store = new();\nstore.TryAdd(1);", 2),
        ]:
            with self.subTest(source=source):
                record = analyze("Api/Program.cs", source)
                violations = check({record["path"]:record}, rules)
                self.assertEqual({v["rule"] for v in violations}, {"type", "call"})
                self.assertEqual([v["line"] for v in violations if v["rule"] == "call"], [line])
        for code in ("global using static Game.Inventory;", "global using I = Game.Inventory;"):
            self.assertTrue(analyze("Imports.cs", code)["error"])

    def test_static_import_does_not_prove_a_qualified_guard(self):
        code = """namespace Api { using static Game.Inventory;
            class A { void Pay() { Ensure(); this.Foo(); Other.Bar(); } }
        }
        namespace Other { class B { void Buy() { Skip(); } } }"""
        symbols = self.parse(code)
        imports = [s for s in symbols if s["kind"] == "import"]
        self.assertEqual([c["name"] for c in imports[0]["calls"]], ["Ensure"])
        rule = dict(id="guard", kind="require_guard", type="A", methods=["Pay"], guard="Inventory.Ensure")
        result = check({"Api/A.cs":analyze("Api/A.cs", code)}, {"rules":[rule]})
        self.assertEqual([v["rule"] for v in result], ["guard"])

    def test_optional_variadic_and_alias_signature(self):
        code = """using Stock = global::Domain.Inventory;
using Bucket = System.Collections.Generic.List<Model.Item>;
using Impl = Engine.Worker;
class A {
    public A(int n, int count = 5) {}
    public Bucket Claim(Stock inventory, bool force = false, params int[] slots) {
        Impl.Start(); return null;
    }
    public void Run(params string[] labels) {}
    public void Optional([Optional] object service) {}
    public Stock Current => Impl.Get();
    public Bucket items = Impl.MakeList();
}"""
        syms = {s["name"]: s for s in self.parse(code)}
        for name, spec in (("A", (2,1,False)), ("Claim", (3,1,True)),
                           ("Run", (1,0,True)), ("Optional", (1,0,False))):
            s = syms[name]
            self.assertEqual((s["arity"], s["min_arity"], s["variadic"]), spec)
        aliases = {"Stock":"global::Domain.Inventory", "Bucket":"System.Collections.Generic.List<Model.Item>"}
        self.assertEqual(syms["Claim"]["signature_aliases"], aliases)
        self.assertEqual(syms["items"]["signature_aliases"], {"Bucket":aliases["Bucket"]})
        self.assertEqual(syms["Current"]["signature_aliases"], {"Stock":aliases["Stock"]})


if __name__ == "__main__":
    unittest.main()
