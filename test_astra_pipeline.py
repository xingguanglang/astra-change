"""Exercise public CLIs together against synthetic CI files and a real local Git history."""
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from astra.cli import write_output
from tools.demo_pair import fixture, _commit, LEFT, RIGHT, BASE


class Pipelines(unittest.TestCase):
    def cli(self, *args, code=0):
        run = subprocess.run([sys.executable, "-B", "-m", "astra", *args], capture_output=True)
        self.assertEqual(run.returncode, code, run.stderr.decode())
        self.assertNotIn(b"Traceback", run.stderr)
        return json.loads(run.stdout) if run.stdout else None

    def test_ordinary_files_only(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "summary.json"
            write_output(path, ".json", "original")
            write_output(path, ".json", "replacement")
            with self.assertRaises(ValueError):
                write_output(path, ".html", "different")
            hardlink = Path(d) / "also.json"
            hardlink.hardlink_to(path)
            with self.assertRaises(ValueError):
                write_output(path, ".json", "new")
            self.assertEqual(hardlink.read_text(), "replacement")

    def test_coverlet_trx_queue_and_stale_data(self):
        with fixture() as (root, _, _):
            cases = """class Tests {
    [Fact] void Slow() { Checkout.Settle(500); }
    [Fact] void Dynamic() { ExecuteByName(); }
}"""
            files = {**BASE, "Cases.cs": cases}
            baseline = _commit(root, files, "runner")
            for name, content in files.items():
                (root / name).write_text(content.replace("cents / 100", "cents / 110"), encoding="utf-8")
            report, trx = root / "saved.json", root / "history.trx"
            report.write_text(json.dumps({"A.dll":{"/ci/src/Ledger.cs":{
                "Ledger":{"Fee":{"Lines":{"5":1}}}}}}))
            trx.write_text("""<TestRun><TestDefinitions><UnitTest id="x">
<TestMethod className="Tests" name="Dynamic"/></UnitTest></TestDefinitions><Results>
<UnitTestResult testId="x" duration="00:00:00.042" outcome="Passed"/></Results></TestRun>""")
            coverage = root / "coverage.json"
            times = root / "timings.json"
            cmd = ("coverage",root,"--base",baseline,"--source-root","/ci/src",
                   "--report","Tests.Dynamic",report,"--out",coverage)
            self.cli(*cmd)
            self.cli(*cmd, "--report","Tests.Slow",report,code=2)
            self.cli("timings",trx,"--out",times)
            plan = ("test-plan",root,"--base",baseline,"--budget-ms","50",
                    "--coverage",coverage,"--durations",times,"--json","--no-cache")
            data = self.cli(*plan)
            self.assertEqual(data["selected"][0]["name"], "Tests.Dynamic")
            self.assertEqual(data["used_ms"], 42)
            self.assertEqual(data["historical_lines"], 1)
            stale = json.loads(coverage.read_bytes())
            stale["hashes"].pop("Cases.cs")
            coverage.write_text(json.dumps(stale))
            self.cli(*plan,code=2)

    def test_existing_code_rebinds_after_adding_overload(self):
        from astra.compiler import probe
        try:
            probe()
        except ValueError as exc:
            self.skipTest(str(exc))
        with fixture() as (root, _, b):
            for name, value in {**RIGHT,"Ledger.cs":LEFT["Ledger.cs"]}.items():
                (root / name).write_text(value, encoding="utf-8")
            sarif = root / "report.sarif"
            data = self.cli("check", root, "--base", b, "--no-cache", "--roslyn",
                            "--sarif",sarif,"--json",code=1)
            self.assertEqual(data["compared_sites"], 2)
            row, = json.loads(sarif.read_bytes())["runs"][0]["results"]
            self.assertEqual(row["ruleId"], "astra.binding_shift")
            self.assertEqual(row["locations"][0]["physicalLocation"]["region"]["startLine"],10)
