"""Offline checks on every platform, with a real in-memory C# parse."""
from importlib.metadata import PackageNotFoundError
import json
from pathlib import Path
import tomllib
import unittest
from unittest.mock import patch

from astra import doctor


class DoctorTests(unittest.TestCase):
    def setUp(self):
        self.pins = doctor._PINS.copy()
        self.enterContext(patch.object(doctor.metadata, "version", side_effect=self.version))
        self.git = self.enterContext(patch.object(doctor.shutil, "which", return_value="private-host"))
        self.roslyn = self.enterContext(patch("astra.compiler.probe", return_value="private-host"))

    def version(self, name):
        if name not in self.pins:
            raise PackageNotFoundError(name)
        return self.pins[name]

    def test_expected_versions_match_packaging(self):
        project = tomllib.loads(Path(__file__).with_name("pyproject.toml").read_text("utf8"))["project"]
        specs = list(project["dependencies"])
        for extra in ("tokens", "mcp"):
            specs.extend(project["optional-dependencies"][extra])
        self.assertEqual({f"{k}=={v}" for k, v in self.pins.items()}, set(specs))

    def test_real_parser_bilingual_render_and_safe_json(self):
        with patch.object(doctor.sys, "platform", "win32"):
            data = doctor.collect()
        self.assertTrue(doctor.success(data))
        self.assertEqual(data["checks"]["parser"]["status"], "ok")
        self.assertEqual(data["checks"]["roslyn"]["status"], "ok")
        self.roslyn.assert_called_once_with()
        self.git.assert_called_once_with("git")
        self.assertNotIn("private-host", json.dumps(data))
        for lang, label in (("zh", "核心检查通过"), ("en", "Core checks passed")):
            report = doctor.render(data, lang)
            self.assertIn(label, report)
            self.assertIn("tiktoken", report)
            self.assertIn("Roslyn 4.14", report)
            self.assertNotIn("private-host", report)
        self.assertEqual(doctor.render(data), doctor.render(data, "en"))
        with self.assertRaises(ValueError):
            doctor.render(data, "unknown")

    def test_missing_extras_and_non_windows_do_not_block(self):
        del self.pins["mcp"], self.pins["tiktoken"]
        self.git.return_value = None
        with patch.object(doctor.sys, "platform", "linux"):
            data = doctor.collect()
        self.roslyn.assert_not_called()
        self.assertTrue(doctor.success(data))
        for name in ("git", "mcp", "tiktoken"):
            self.assertEqual(data["checks"][name]["status"], "missing")
        self.assertEqual(data["checks"]["roslyn"]["status"], "unsupported")

    def test_required_version_checks(self):
        with patch.object(doctor.sys, "version_info", (3, 11, 9)):
            self.assertFalse(doctor.success(doctor.collect()))
        self.pins["tree-sitter"] = "0.1.0"
        del self.pins["tree-sitter-c-sharp"]
        data = doctor.collect()
        self.assertFalse(doctor.success(data))
        self.assertEqual(data["checks"]["tree-sitter"]["status"], "mismatch")
        self.assertIn("expected 0.27.0", doctor.render(data))
        self.assertEqual(data["checks"]["tree-sitter-c-sharp"]["status"], "missing")

    def test_probe_errors_do_not_disclose_arbitrary_text(self):
        self.pins["mcp"] = "1.30.0+private-host"
        self.roslyn.side_effect = ValueError("private-host")
        with patch.object(doctor.sys, "platform", "win32"):
            data = doctor.collect()
        self.assertTrue(doctor.success(data))
        self.assertEqual(data["checks"]["roslyn"]["status"], "unavailable")
        self.assertNotIn("private-host", json.dumps(data))
        with patch.object(doctor, "_parse_sample", side_effect=ImportError("private-host")):
            failed = doctor.collect()
        self.assertFalse(doctor.success(failed))
        self.assertNotIn("private-host", json.dumps(failed))

    def test_an_empty_tree_cannot_pass_the_smoke_test(self):
        with patch("astra.csharp.analyze", return_value={"error": False, "symbols": []}):
            self.assertFalse(doctor.success(doctor.collect()))


if __name__ == "__main__":
    unittest.main()
