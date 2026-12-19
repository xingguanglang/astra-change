"""Optional, offline integration tests for the shipped Roslyn helper."""
from contextlib import chdir
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from astra import compiler


class CompilerErrors(unittest.TestCase):
    def test_unsupported_platform(self):
        with patch.object(compiler.os, "name", "posix"):
            with self.assertRaisesRegex(ValueError, "Windows"):
                compiler.analyze({})

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_no_relative_or_missing_override(self):
        with self.assertRaisesRegex(ValueError, "绝对路径"):
            compiler.analyze({}, Path("Roslyn"))
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError, "csc.exe"):
                compiler.analyze({}, Path(temp))


@unittest.skipUnless(os.name == "nt", "requires Visual Studio 2022 on Windows")
class RoslynIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.csc = compiler.probe()
        except ValueError as exc:
            raise unittest.SkipTest(str(exc)) from exc

    def test_timeout_is_actionable_and_cleanup_runs(self):
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("csc", 60)) as run:
            with self.assertRaisesRegex(ValueError, "超时"):
                compiler.analyze({})
        self.assertFalse(run.call_args.kwargs["cwd"].exists())

    def test_real_overload_utf8_and_process_isolation(self):
        target = """// 奖励 🎁
namespace Game;
public static class Inventory {
    public static void Add(string key) {}
    public static void Add(int amount) {}
}
"""
        caller = """using Store = Game.Inventory;
// 入口 🎁
Store.Add(7);
System.Console.WriteLine(7);
throw new System.Exception("Never execute this project");
"""
        sources = {"入口.cs": caller, "Domain/Inventory.cs": target,
                   "Other.cs": "namespace Other; public class Inventory { public void Add(int n) {} }"}
        with tempfile.TemporaryDirectory() as temp, chdir(temp):
            cwd = Path(temp)
            (cwd / "Bindings.cs").write_text("#error wrong helper", encoding="utf-8")
            (cwd / "csc.rsp").write_text("-reference:missing.dll", encoding="utf-8")
            with patch.dict(os.environ, PATH=temp, LIB=temp, TMP=temp, TEMP=temp), \
                    patch.object(subprocess, "run", wraps=subprocess.run) as run:
                result = compiler.analyze(sources)
            self.assertEqual({f.name for f in cwd.iterdir()}, {"Bindings.cs", "csc.rsp"})
        self.assertEqual(result["errors"], 0, result["diagnostics"])
        # Console.WriteLine and the Exception constructor are framework calls.
        self.assertEqual((result["unbound"], result["external"]), (0, 2))
        row, = result["bindings"]
        self.assertEqual((row["type"], row["name"], row["line"]), ("Game.Inventory", "Add", 3))
        self.assertEqual(row["path"], "入口.cs")
        self.assertEqual(row["start"], caller.encode().index(b"Store.Add"))
        self.assertEqual(row["target_path"], "Domain/Inventory.cs")
        self.assertEqual(row["target_start"], target.encode().index(b"public static void Add(int"))
        version, build, helper = run.call_args_list
        for call in (version, build, helper):
            self.assertFalse(call.kwargs.get("shell"))
            self.assertNotIn("LIB", call.kwargs["env"])
            self.assertFalse(call.kwargs["cwd"].is_relative_to(cwd))
            self.assertFalse(call.kwargs["cwd"].exists())
        self.assertEqual(Path(build.args[0][0]), self.csc)
        self.assertIn("-noconfig", build.args[0])
        self.assertIn("-nostdlib+", build.args[0])
        self.assertEqual(build.kwargs["input"], b"")
        files = json.loads(helper.kwargs["input"])["files"]
        self.assertEqual({f["path"]: f["text"] for f in files}, sources)

    def test_diagnostics_are_data_even_if_a_reference_is_unavailable(self):
        result = compiler.analyze({"Use.cs": "class C { void Run() { Missing.Foo(); } }"},
                                  roslyn=self.csc.parent)
        self.assertGreater(result["errors"], 0)
        self.assertIn("Use.cs", result["diagnostics"][0])
        self.assertEqual(result["bindings"], [])
        self.assertGreater(result["unbound"], 0)


if __name__ == "__main__":
    unittest.main()
