"""Replay the bundled reward feature in memory. Only --run-tests executes the fixture."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from astra.cli import read_policy, review
from astra.demo_page import render as demo_page
from astra.graph import Graph
from astra.index import build, working_sources
from astra.planner import counter, plan
from astra.report import render

ROOT = Path(__file__).resolve().parent
EXAMPLE = ROOT / "examples" / "rewards"
QUERY = "新增一键领取奖励，保持单领接口，重复请求不能重复发奖"
API = "Api/RewardController.cs"
SERVICE = "Services/RewardService.cs"
TESTS = "Tests/RewardTests.cs"


def prior_sources(final):
    """Reconstruct the single-claim fixture only. No future declarations in the query."""
    sources = dict(final)
    processed = build(final)
    for path in (API, SERVICE, TESTS):
        delete = set()
        for s in processed.files[path]["symbols"]:
            if s["kind"] != "method":
                continue
            if s["name"] == "ClaimAll" or (s["test"] and s["name"] not in {
                    "SingleClaimKeepsExistingBehavior", "BothEndpointsRequireAuthentication"}):
                delete.update(range(s["line"]-1, s["end"]+1))
        lines = processed.sources[path].split("\n")
        text = "\n".join(line for i, line in enumerate(lines, 1)
                         if i not in delete and "guest.ClaimAll()" not in line)
        sources[path] = text.replace("或一键领取", "").replace("单领和批量领取共用", "单领").encode()
    sources["Domain/Reward.cs"] = final["Domain/Reward.cs"].replace(
        "单领和一键领取共用".encode(), "单领".encode())
    if any(b"ClaimAll" in text for text in sources.values()):
        raise ValueError("The baseline must not contain the proposed feature")
    return sources


def variant(final, path, original, replacement):
    source = final[path].decode("utf-8-sig").replace("\r\n", "\n")
    if source.count(original) != 1:
        raise ValueError(f"Fixture drift in {path}")
    return {**final, path: source.replace(original, replacement).encode()}


def cases():
    final = working_sources(EXAMPLE)
    baseline = prior_sources(final)
    bypass = variant(final, API, "EnsureAuthenticated();\n            return service.ClaimAll",
                     "new Inventory(1).TryAdd(1);\n            return service.ClaimAll")
    # The structure stays intact. Only executing the idempotency test exposes the bug.
    duplicate = variant(final, SERVICE, "claimed.Add(reward.Id);", "// Missing state update")
    return dict(baseline=baseline, bypass=bypass, duplicate=duplicate, integrated=final)


def run_fixture(files):
    """Only the public example is copied, compiled and run in a temporary directory."""
    host = shutil.which("powershell.exe") or shutil.which("pwsh")
    if not host:
        raise ValueError("This demo needs Windows PowerShell and .NET Framework csc.")
    with tempfile.TemporaryDirectory(prefix="astra-rewards-") as folder:
        root = Path(folder)
        for path, raw in files.items():
            p = root / path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(raw)
        script = root / "run-tests.ps1"
        shutil.copyfile(EXAMPLE / script.name, script)
        p = subprocess.run([host, "-NoProfile", "-NonInteractive", "-File", str(script)],
                           capture_output=True, timeout=50, errors="replace", text=True)
        if p.returncode and "FAIL " not in p.stderr:
            raise RuntimeError("Fixture could not run\n" + p.stdout + p.stderr)
        return [line for line in (p.stdout + "\n" + p.stderr).splitlines()
                if line.startswith(("PASS ", "FAIL "))]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "results" / "demo")
    parser.add_argument("--run-tests", action="store_true",
                        help="Compile and run the four local C# sample variants on Windows")
    parser.add_argument("--tokens", action="store_true", help="Count with o200k_base")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    policy = read_policy(EXAMPLE)
    inputs = cases()
    before = Graph(build(inputs["baseline"]))
    unit = "o200k_base" if args.tokens else "chars"
    packet = plan(before, policy, QUERY, 1200 if args.tokens else 4000, unit)
    (args.out / "before.md").write_text(packet["text"], encoding="utf-8", newline="\n")
    evidence = dict(query=QUERY, unit=unit, context=packet["cost"],
                    raw=counter(unit)("\n".join(before.snap.sources.values())), runs={})
    for name, files in inputs.items():
        graph = Graph(build(files))
        check = review(graph, policy, before, policy, "single-claim")
        ids = sorted({issue["rule"] for issue in check["violations"]})
        expected = ["api-boundary", "login-check", "single-writer"] if name == "bypass" else []
        if ids != expected:
            raise RuntimeError(f"{name} unexpected rule outcome {ids}")
        row = dict(findings=ids, tests=None, frozen=None)
        if args.run_tests:
            row["tests"] = run_fixture(files)
            failing = [t for t in row["tests"] if t.startswith("FAIL ")]
            wanted = {"bypass": "FAIL BothEndpointsRequireAuthentication",
                      "duplicate": "FAIL SingleClaimKeepsExistingBehavior"}.get(name)
            if failing != ([wanted] if wanted else []) or (
                    not wanted and len(row["tests"]) != graph.stats()["test_methods"]):
                raise RuntimeError(f"{name} unexpected execution result {row['tests']}")
            # Recompile the unmodified pre-feature tests against each new implementation.
            old_tests = inputs["baseline"][TESTS]
            row["frozen"] = (row["tests"] if name == "baseline"
                             else run_fixture({**files, TESTS: old_tests}))
            row["frozen_sha256"] = sha256(old_tests).hexdigest()
            expected_old = (["FAIL SingleClaimKeepsExistingBehavior"] if name == "duplicate"
                            else ["PASS SingleClaimKeepsExistingBehavior", "PASS BothEndpointsRequireAuthentication"])
            if sorted(row["frozen"]) != sorted(expected_old):
                raise RuntimeError(f"{name} unexpected baseline result {row['frozen']}")
        (args.out / (name + ".html")).write_text(render(check), encoding="utf-8")
        evidence["runs"][name] = row
        print(name, json.dumps(row, ensure_ascii=False))
    (args.out / "evidence.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    (args.out / "index.html").write_text(demo_page(evidence, packet["text"]), encoding="utf-8")
    print(f"Before feature: {evidence['context']} / {evidence['raw']} {unit} "
          "(packet / all fixture sources, excluding follow-ups)")


if __name__ == "__main__":
    main()
