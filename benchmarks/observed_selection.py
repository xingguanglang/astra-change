"""Collect historical statement hits on the pinned teaching fixture only."""
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT))

from tree_sitter import Parser

from astra.compiler import _environment, _folder, _run, _trusted
from astra.csharp import LANGUAGE
from astra.prioritize import prioritize
from benchmarks.test_selection import (PINS, PREFIX, SUITE, TESTS, UNIT_MS, _execute,
                                       _fixture, _graph, _plans, _score)


PROBE = """
using System;
using System.Collections.Generic;
using Astra.Rewards;
public static class AstraSelectionProbe {
    static readonly SortedSet<string> hits = new SortedSet<string>(StringComparer.Ordinal);
    public static void Hit(string path, int line) {
        lock (hits) { hits.Add(path + " " + line); }
    }
    static void Run(Action test) {
        lock (hits) { hits.Clear(); }
        try { test(); }
        catch (Exception) { Console.WriteLine("FAIL " + test.Method.Name); return; }
        lock (hits) {
            foreach (string hit in hits)
                Console.WriteLine("HIT " + test.Method.Name + " " + hit);
        }
        Console.WriteLine("PASS " + test.Method.Name);
    }
    public static void Main() {
""" + "".join("        Run(RewardTests." + t + ");\n" for t in TESTS) + """
    }
}
"""


def _instrument():
    """Accept no input path or source code. Mark only the four pinned production files."""
    sources = _fixture()
    sites = {}
    statements = {"expression_statement", "local_declaration_statement", "if_statement",
                  "return_statement", "throw_statement", "foreach_statement", "lock_statement"}
    for path, raw in sources.items():
        if path == SUITE:
            continue
        root = Parser(LANGUAGE).parse(raw).root_node
        if root.has_error:
            raise ValueError(f"Unexpected parse error in {path}")
        sites[path] = set()
        stack, edits = [root], []
        while stack:
            node = stack.pop()
            stack.extend(node.named_children)
            if not node.type.endswith("_statement"):
                continue
            if node.type not in statements or node.parent.type not in ("block", "if_statement"):
                raise ValueError(f"Unexpected statement in {path}: {node.type}")
            line = node.start_point.row + 1
            sites[path].add(line)
            marker = f'AstraSelectionProbe.Hit("{path}",{line});'.encode()
            # Keep the original conditional scope of unbraced statements.
            if node.parent.type == "if_statement":
                marker = b"{" + marker
                edits.append((node.end_byte, b"}"))
            edits.append((node.start_byte, marker))
        for offset, insert in sorted(edits, reverse=True):
            raw = raw[:offset] + insert + raw[offset:]
        sources[path] = raw
    return sources, sites


def collect():
    sources, sites = _instrument()
    framework = _folder(0x24) / "Microsoft.NET/Framework64/v4.0.30319"
    compiler = _trusted(framework / "csc.exe")
    refs = [_trusted(framework / (lib + ".dll")) for lib in ("mscorlib", "System", "System.Core")]
    with tempfile.TemporaryDirectory(prefix="astra-observed-", dir=_trusted(_folder(0x1C))) as d:
        work = Path(d)
        env = _environment(work)
        for path in PINS:
            (work / Path(path).name).write_bytes(sources[path])
        (work / "Probe.cs").write_bytes(PROBE.encode())
        exe = work / "Probe.exe"
        _run([str(compiler), "-noconfig", "-nostdlib+", "-nologo", "-langversion:5",
              "-warnaserror+", "-codepage:65001", "-target:exe", "-main:AstraSelectionProbe",
              "-out:" + str(exe), *("-r:" + str(p) for p in refs), "Probe.cs",
              *(Path(p).name for p in PINS)], work, env)
        output = _run([str(exe)], work, env).decode("ascii").splitlines()
    tests = {}
    hits = {}
    for row in output:
        name = TESTS[len(tests)] if len(tests) < len(TESTS) else None
        if name and row == "PASS " + name and hits:
            tests[PREFIX + name] = {path: sorted(lines) for path, lines in sorted(hits.items())}
            hits = {}
            continue
        parts = row.split()
        if len(parts) != 4 or parts[:2] != ["HIT", name]:
            raise ValueError(f"Unexpected test result: {row}")
        path, line = parts[2], int(parts[3])
        if path not in sites or line not in sites[path]:
            raise ValueError(f"Unknown probe site: {row}")
        hits.setdefault(path, set()).add(line)
    if hits or len(tests) != len(TESTS):
        raise ValueError("Expected all six tests to pass on the instrumented baseline.")
    report = dict(schema=1, hashes=PINS, tests=tests)
    print(f"PASS {len(tests)} tests, {sum(map(len, sites.values()))} distinct marked lines.")
    return report


def _save(name, result):
    dest = _trusted(ROOT / "results" / name)
    dest.parent.mkdir(exist_ok=True)
    dest.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _replay(coverage):
    """Reuse the frozen mutations and controls. Read no previous failure data."""
    base = _fixture()
    before = _graph(base)
    plans = _plans(base)
    costs = {PREFIX + t: UNIT_MS for t in TESTS}
    for sources, case in plans:
        after = _graph(sources)
        for batch in case["batches"]:
            k = batch["k"]
            plan = prioritize(before, after, budget_ms=k * UNIT_MS, durations=costs,
                              coverage=coverage)
            chosen = [t["name"].removeprefix(PREFIX) for t in plan["selected"]]
            if (plan["unmatched_tests"] or len(chosen) != k or len(set(chosen)) != k
                    or not set(chosen) <= set(TESTS)):
                raise ValueError(f"Invalid historical test plan: {case['name']}")
            batch["observed"] = chosen
            batch["observed_gains"] = [t["observed_gain"] for t in plan["selected"]]
            batch["old_lines"] = {t["name"].removeprefix(PREFIX): t["observed"]
                                  for t in plan["selected"] + plan["deferred"] if t["observed"]}

    # Only after every list is frozen, execute clean, uninstrumented code.
    baseline = _execute(base)
    if "FAIL" in baseline.values():
        raise ValueError("Unmodified baseline failed.")
    cases = []
    for sources, case in plans:
        outcomes = case["outcomes"] = _execute(sources)
        for batch in case["batches"]:
            batch["observed_hit"] = any(outcomes[t] == "FAIL" for t in batch["observed"])
        cases.append(case)
    summary = _score(cases)
    for i, row in enumerate(summary):
        row["static_hits"] = row.pop("astra_hits")
        row["observed_hits"] = sum(c["batches"][i]["observed_hit"] for c in cases)
    return dict(fixture_sha256=PINS, test_class=PREFIX[:-1], baseline=baseline,
                exploratory=True, unit_ms=UNIT_MS, measured_latency=False, mutants=len(cases),
                full_hits=sum("FAIL" in c["outcomes"].values() for c in cases),
                summary=summary, cases=cases)


def main():
    if os.name != "nt" or sys.argv[1:] not in ([], ["--collect-only"]):
        raise ValueError("Expected Windows .NET Framework. Optional flag: --collect-only.")
    data = collect()
    _save("observed.json", data)
    if len(sys.argv) == 1:
        result = _replay(data)
        _save("observed_selection.json", result)
        print(json.dumps({k: result[k] for k in ("mutants", "full_hits", "summary")}, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        sys.exit(f"observed_selection: {error}")
