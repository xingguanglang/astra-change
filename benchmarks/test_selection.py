"""Compile and run only the bundled, content-pinned C# reward example on Windows."""
import hashlib
import json
from math import comb
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT))

from astra.compiler import _environment, _folder, _run, _trusted
from astra.graph import Graph, qualified
from astra.index import build
from astra.prioritize import prioritize


API = "Api/RewardController.cs"
BAG = "Domain/Inventory.cs"
REWARD = "Domain/Reward.cs"
SERVICE = "Services/RewardService.cs"
SUITE = "Tests/RewardTests.cs"
# Hash the actual UTF-8 bytes passed to both the graph and the compiler, after
# normalizing BOM/line endings. Never compile a modified local checkout.
PINS = {
    API: "55a892477d91d2c495c932ca46a2c2d0fb690a69aa918ceb719eef7db76f7def",
    BAG: "36e42a71cdce3f796a4622554c3b76a0600efb196724a33dad2c5549d1b3cbdc",
    REWARD: "ca3bf2ec05887f9dd77ce876524945f987bf921b7be0d095cc68d73f400fffea",
    SERVICE: "b738cbbd547f4e7418e87f2dd451faac27c886e20ad13a6d91d83a63cdd1332a",
    SUITE: "3072cb297e0cb2b0a7db5bc0b37f383d5dc55019e2a28fa1c202164e4e52fd2f",
}
MUTATIONS = (
    ("guest", API, "actorId <= 0", "actorId < 0"),
    ("duplicate", SERVICE, "claimed.Add(reward.Id);", "claimed.Remove(reward.Id);"),
    ("ownership", SERVICE, "ClaimStatus.Forbidden", "ClaimStatus.NotFound"),
    ("batch_owner", SERVICE, "reward.OwnerId == actorId", "reward.OwnerId > 0"),
    ("exact_fit", BAG, "amount > capacity - Count", "amount >= capacity - Count"),
    ("overflow", BAG, "amount > capacity - Count", "amount > capacity"),
    ("missing", SERVICE, "ClaimStatus.NotFound", "ClaimStatus.Forbidden"),
    ("quantity", BAG, "Count += amount;", "Count += 1;"),
    ("zero_id", REWARD, "id <= 0", "id < 0"),
)
PREFIX = "Astra.Rewards.RewardTests."
TESTS = (
    "BothEndpointsRequireAuthentication",
    "ClaimAllIsIdempotentAfterSingleClaim",
    "ClaimAllOnlyReturnsOwnedRewards",
    "ClaimAllSkipsOversizedRewardWithoutConsumingIt",
    "ConcurrentClaimAndClaimAllGrantExactlyOnce",
    "SingleClaimKeepsExistingBehavior",
)
BUDGETS = (1, 2, 3)
UNIT_MS = 1000
DRIVER = """
using System;
using Astra.Rewards;
public static class TestSelectionDriver {
    private static void Run(Action test) {
        try { test(); }
        catch (Exception) { Console.WriteLine("FAIL " + test.Method.Name); return; }
        Console.WriteLine("PASS " + test.Method.Name);
    }
    public static void Main() {
""" + "".join("        Run(RewardTests." + t + ");\n" for t in TESTS) + """
    }
}
"""


def _fixture():
    sources = {}
    for path, expected in PINS.items():
        file = _trusted(ROOT / "examples/rewards" / path)
        raw = file.read_text(encoding="utf-8-sig").encode()
        if hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError(f"Bundled source changed, refusing to compile: {path}")
        sources[path] = raw
    return sources


def _graph(sources):
    graph = Graph(build(sources))
    tests = sorted(qualified(s) for s in graph.nodes.values() if s["test"])
    if graph.snap.stats()["errors"] or tests != [PREFIX + t for t in TESTS]:
        raise ValueError("Parse error or test manifest mismatch")
    return graph


def _plans(base):
    """Freeze all rankings before any test process starts."""
    before = _graph(base)
    costs = {PREFIX + t: UNIT_MS for t in TESTS}
    cases = []
    for name, path, old, new in MUTATIONS:
        if path == SUITE or base[path].count(old.encode()) != 1:
            raise ValueError(f"Invalid mutation site: {name}")
        sources = {**base, path: base[path].replace(old.encode(), new.encode())}
        after = _graph(sources)
        batches = []
        for k in BUDGETS:
            plan = prioritize(before, after, budget_ms=k * UNIT_MS, durations=costs)
            chosen = [test["name"].removeprefix(PREFIX) for test in plan["selected"]]
            if len(chosen) != k or len(set(chosen)) != k or not set(chosen) <= set(TESTS):
                raise ValueError(f"Invalid test plan: {name}")
            batches.append(dict(k=k, selected=chosen, alphabetical=list(TESTS[:k]),
                                candidates=plan["candidates"], changes=plan["changes"],
                                gains=[t["gain"] for t in plan["selected"]]))
        cases.append((sources, dict(name=name, path=path, old=old, new=new, batches=batches)))
    return cases


def _execute(sources):
    framework = _folder(0x24) / "Microsoft.NET/Framework64/v4.0.30319"
    compiler = _trusted(framework / "csc.exe")
    refs = [_trusted(framework / (lib + ".dll")) for lib in ("mscorlib", "System", "System.Core")]
    with tempfile.TemporaryDirectory(prefix="astra-selection-", dir=_trusted(_folder(0x1C))) as d:
        work = Path(d)
        env = _environment(work)
        files = []
        for path in PINS:
            name = Path(path).name
            (work / name).write_bytes(sources[path])
            files.append(name)
        (work / "Driver.cs").write_bytes(DRIVER.encode())
        exe = work / "RewardProbe.exe"
        _run([str(compiler), "-noconfig", "-nostdlib+", "-nologo", "-langversion:5",
              "-warnaserror+", "-codepage:65001", "-target:exe", "-main:TestSelectionDriver",
              "-out:" + str(exe), *("-r:" + str(p) for p in refs), "Driver.cs", *files], work, env)
        output = _run([str(exe)], work, env).decode("ascii").splitlines()
    outcomes = {}
    for line, test in zip(output, TESTS, strict=True):
        if line not in ("PASS " + test, "FAIL " + test):
            raise ValueError(f"Missing or unexpected test output: {test}")
        outcomes[test] = line.split()[0]
    return outcomes


def _score(cases):
    summary = []
    for i, k in enumerate(BUDGETS):
        rows = []
        for case in cases:
            batch = case["batches"][i]
            failing = {t for t, status in case["outcomes"].items() if status == "FAIL"}
            batch["hit"] = bool(failing.intersection(batch["selected"]))
            batch["alphabetical_hit"] = bool(failing.intersection(batch["alphabetical"]))
            batch["random_probability"] = 1 - comb(len(TESTS) - len(failing), k) / comb(len(TESTS), k)
            rows.append(batch)
        summary.append(dict(k=k, astra_hits=sum(r["hit"] for r in rows),
                            alphabetical_hits=sum(r["alphabetical_hit"] for r in rows),
                            random_expected_hits=sum(r["random_probability"] for r in rows)))
    return summary


def main():
    if os.name != "nt" or len(sys.argv) != 1:
        raise ValueError("Run on Windows with .NET Framework, without arguments.")
    base = _fixture()
    plans = _plans(base)
    baseline = _execute(base)
    if "FAIL" in baseline.values():
        raise ValueError("The unmodified reward suite must pass.")
    cases = []
    for sources, case in plans:
        case["outcomes"] = _execute(sources)
        cases.append(case)
    result = dict(fixture_sha256=PINS, test_class=PREFIX[:-1], baseline=baseline,
                  unit_ms=UNIT_MS, measured_latency=False, mutants=len(cases),
                  full_hits=sum("FAIL" in c["outcomes"].values() for c in cases),
                  summary=_score(cases), cases=cases)
    dest = _trusted(ROOT / "results/test_selection.json")
    dest.parent.mkdir(exist_ok=True)
    dest.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("mutants", "full_hits", "summary")}, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        sys.exit(f"test_selection: {error}")
