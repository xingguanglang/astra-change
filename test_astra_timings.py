"""Synthetic VSTest reports. No .NET installation or test runner required."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from astra.timings import from_trx


NS = "http://microsoft.com/schemas/VisualStudio/TeamTest/2010"


def definition(key, method="Claim", owner="Demo.Tests"):
    return (f'<UnitTest name="display" id="{key}"><Execution id="run-{key}" />'
            f'<TestMethod className="{owner}" name="{method}" /></UnitTest>')


def result(key, duration, outcome="Passed", children=""):
    attr = f' duration="{duration}"' if duration is not None else ""
    return (f'<UnitTestResult testId="{key}" testName="DoNotGuess" outcome="{outcome}"{attr}>'
            f'{children}</UnitTestResult>')


def report(rows, defs=None, ns=NS):
    defs = definition("a") if defs is None else defs
    return (f'<TestRun xmlns="{ns}"><Results>{rows}</Results>'
            f'<TestDefinitions>{defs}</TestDefinitions></TestRun>')


class TimingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.count = 0

    def trx(self, xml):
        self.count += 1
        path = self.root / f"run{self.count}.trx"
        path.write_bytes(xml.encode() if isinstance(xml, str) else xml)
        return path

    def test_group_cases_before_taking_median(self):
        defs = definition("a", "Claim(1)") + definition("b", "Claim(2)") + definition("c", "Once")
        first = report(result("A", "00:00:00.0014") + result("b", "00:00:00.0014", "Failed")
                       + result("c", "00:00:01"), defs)
        second = report(result("a", "00:00:00.0052"), ns="")
        third = report(result("a", "00:00:01", "Timeout"))
        paths = list(map(self.trx, (first, second, third)))
        self.assertEqual(from_trx(paths), {"Demo.Tests.Claim": 5, "Demo.Tests.Once": 1000})
        self.assertEqual(from_trx(paths[:2]), {"Demo.Tests.Claim": 4, "Demo.Tests.Once": 1000})
        self.assertEqual(from_trx(paths[:1])["Demo.Tests.Claim"], 3)

    def test_leaf_results_only_and_skip_incomplete_samples(self):
        rows = result("a", "00:00:00.050") + result("a", "00:00:00.040")
        nested = result("a", "00:00:00.100", children=f"<InnerResults>{rows}</InnerResults>")
        for outcome in ("NotExecuted", "Skipped", "NotRunnable", "Aborted", "Unknown"):
            nested += result("a", "00:00:01", outcome)
        incomplete = result("a", "00:00:00.002") + result("a", None)
        self.assertEqual(from_trx([self.trx(report(nested)), self.trx(report(incomplete))]),
                         {"Demo.Tests.Claim": 90})

    def test_prefixed_vstest_namespace_and_millisecond_tie(self):
        xml = f"""<v:TestRun xmlns:v="{NS}">
          <v:Results>
            <v:UnitTestResult testId="a" outcome="Passed" duration="00:00:00.002" />
          </v:Results>
          <v:TestDefinitions><v:UnitTest id="a">
            <v:TestMethod className="Demo.Tests" name="Claim" />
          </v:UnitTest></v:TestDefinitions>
        </v:TestRun>"""
        other = report(result("a", "00:00:00.003"))
        self.assertEqual(from_trx([self.trx(xml), self.trx(other)]), {"Demo.Tests.Claim": 3})

    def test_timespan_precision_and_method_identity(self):
        defs = (definition("a", "Buy(&quot;a&amp;b&quot;)", "Shop.Outer+Inner, Shop, Version=1.0.0.0")
                + definition("b", "Day") + definition("c", "Zero") + definition("d", "极短"))
        rows = (result("a", "00:00:00.0015000") + result("b", "1.01:02:03.0004999")
                + result("c", "00:00:00") + result("d", "00:00:00.0000001"))
        self.assertEqual(from_trx([self.trx(report(rows, defs).encode("utf-16"))]), {
            "Shop.Outer.Inner.Buy": 2, "Demo.Tests.Day": 90123000,
            "Demo.Tests.Zero": 1, "Demo.Tests.极短": 1,
        })

    def test_missing_duplicate_and_ambiguous_ids_never_guess_from_display_name(self):
        defs = (definition("a") + definition("A", "Other") + definition("a") +
                '<UnitTest id="b"><TestMethod className="A" name="One"/>'
                '<TestMethod className="B" name="Two"/></UnitTest>' +
                definition("c", owner="") + definition("d", "Can't parse this"))
        rows = "".join(result(key, "00:00:01") for key in ("a", "b", "c", "d", "unknown"))
        self.assertEqual(from_trx([self.trx(report(rows, defs))]), {})
        self.assertEqual(from_trx([self.trx(report("", ""))]), {})

    def test_invalid_timespans(self):
        for value in ("", "-00:00:01", "00:60:00", "24:00:00", "00:00:00.12345678", "1e30",
                      "10675199.02:48:05.4775808"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                from_trx([self.trx(report(result("a", value)))])

    def test_unsafe_and_invalid_xml(self):
        bad = [
            "<TestRun>", "<Other/>", "<TestRun><Results/><Results/></TestRun>",
            "<!DOCTYPE TestRun><TestRun/>",
            '<!DOCTYPE TestRun [<!ENTITY x "bad">]><TestRun>&x;</TestRun>',
            '<!DOCTYPE TestRun SYSTEM "untrusted.dtd"><TestRun/>',
            "<TestRun>&undeclared;</TestRun>", "<TestRun>" * 65 + "</TestRun>" * 65,
        ]
        for xml in bad:
            for encoding in ("utf-8", "utf-16"):
                with self.subTest(xml=xml[:40], encoding=encoding), self.assertRaises(ValueError):
                    from_trx([self.trx(xml.encode(encoding))])

    def test_bounded_file_reads(self):
        first, second = self.trx(report("")), self.trx(report(""))
        for paths in ([], [first] * 257, [self.root], [self.root / "missing.trx"]):
            with self.assertRaises(ValueError):
                from_trx(paths)
        with patch("astra.timings._MAX_FILE", 10), self.assertRaises(ValueError):
            from_trx([first])
        with patch("astra.timings._MAX_TOTAL", first.stat().st_size), self.assertRaises(ValueError):
            from_trx([first, second])


if __name__ == "__main__":
    unittest.main()
