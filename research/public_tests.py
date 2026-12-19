"""Offline, production-only replay of the 36 commits pinned by public_replay.py."""
import argparse
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT))

from astra.graph import Graph, impact
from astra.index import SKIP, build, git, git_snapshot
from astra.prioritize import DEFAULT_MS, prioritize
from benchmarks.public_replay import REPOS, SIZE, repository


def role(path):
    parts = path.lower().split("/")
    if any(d in SKIP for d in path.split("/")[:-1]):
        return "other"
    if any(d in {"samples", "examples", "benchmarks"} or d.endswith(".benchmarks")
           for d in parts[:-1]):
        return "other"
    if any(d in {"test", "tests"} or d.endswith(".tests") for d in parts[:-1]):
        return "test"
    return "production" if parts[0] == "src" and not any("test" in p for p in parts) else "other"


def changes(repo, parent, commit):
    """Read paths and object IDs only. Do not load test bodies from the later commit."""
    data = git(repo, "diff", "--no-renames", "--no-ext-diff", "--no-textconv",
               "--raw", "--abbrev=40", "-z", parent, commit, "--", "*.cs").split(b"\0")[:-1]
    for meta, raw in zip(data[::2], data[1::2], strict=True):
        old, new, _, blob, status = meta.decode().split()
        if (status not in {"A", "D", "M"} or old not in {":000000", ":100644", ":100755"}
                or new not in {"000000", "100644", "100755"}):
            raise ValueError("Unexpected Git file type")
        yield raw.decode(), status, blob


def replay(repo, commit, cache, previous, extensions=False):
    actual, parent = git(repo, "rev-list", "-n", "1", "--parents", commit).decode().split()
    if actual != commit:
        raise ValueError("Unexpected revision")
    _, _, original = git_snapshot(repo, parent)
    before = Graph(build(original, cache, previous=previous), extensions=extensions)
    updates = list(changes(repo, parent, commit))
    raw = original.copy()
    for path, status, blob in updates:
        if role(path) != "production":
            continue
        if status == "D":
            del raw[path]
        else:
            raw[path] = git(repo, "cat-file", "blob", blob)
    after = Graph(build(raw, cache, previous=before.snap), extensions=extensions)
    # Fail closed if a path heuristic accidentally lets a discovered test enter the edit.
    old_tests = {s["path"] for s in before.nodes.values() if s["test"]}
    new_tests = {s["path"] for s in after.nodes.values() if s["test"]}
    if old_tests != new_tests or any(raw[p] != original[p] for p in old_tests):
        raise ValueError(f"Test isolation failed for {commit}")
    delta = impact(before, after)
    plan = prioritize(before, after, budget_ms=3 * DEFAULT_MS)
    top = plan["selected"]
    pool = top + plan["deferred"]
    if len(top) != min(3, len(pool)) or len(pool) != plan["candidates"]:
        raise ValueError("Unexpected equal-cost queue")

    # Only now score the held-out labels. No labels, query text or durations enter the plan.
    proxy = {p for p, status, _ in updates if status == "M" and role(p) == "test" and p in original}
    top_paths = {t["path"] for t in top}
    paths = {t["path"] for t in pool}
    row = dict(
        commit=commit, parent=parent, files=len(original), changed_production=delta["files"],
        changed_declarations=len(delta["changes"]), affected=delta["affected"],
        tests_before=before.stats()["test_methods"], parse_errors_before=before.stats()["errors"],
        parse_errors_after=after.stats()["errors"], impact_tests=len(delta["tests"]),
        skipped=plan["skipped"], candidates=len(pool), candidate_files=sorted(paths),
        first_three=[dict(name=t["name"], path=t["path"], line=t["line"]) for t in top],
        modified_old_test_files=sorted(proxy), discovered_proxy_files=sorted(proxy & old_tests),
        first_three_hit=bool(proxy & top_paths) if proxy else None,
        all_candidates_hit=bool(proxy & paths) if proxy else None,
    )
    if extensions:
        row.update(extension_edges=len(after.extension_edges),
                   first_three_via_extension=sum(bool(t.get("extension_candidate")) for t in top))
    return row, before.snap


def summary(rows):
    labeled = [r for r in rows if r["modified_old_test_files"]]
    return dict(
        commits=len(rows), with_production_edit=sum(bool(r["changed_production"]) for r in rows),
        with_impact_tests=sum(bool(r["impact_tests"]) for r in rows),
        with_candidates=sum(bool(r["candidates"]) for r in rows),
        total_candidates=sum(r["candidates"] for r in rows),
        labeled=len(labeled), unlabeled=len(rows) - len(labeled),
        labeled_with_discovered_tests=sum(bool(r["discovered_proxy_files"]) for r in labeled),
        labeled_with_candidates=sum(bool(r["candidates"]) for r in labeled),
        first_three_hits=sum(r["first_three_hit"] for r in labeled),
        all_candidates_hits=sum(r["all_candidates_hit"] for r in labeled),
        parent_file_versions=sum(r["files"] for r in rows),
        parse_errors_before=sum(len(r["parse_errors_before"]) for r in rows),
        parse_errors_after=sum(len(r["parse_errors_after"]) for r in rows),
        commits_with_parse_errors=sum(bool(r["parse_errors_before"] or r["parse_errors_after"]) for r in rows),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--extensions", action="store_true")
    args = parser.parse_args()
    pins = json.loads((ROOT / "benchmarks/summary.json").read_text(encoding="utf-8"))
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="")
    projects = {}
    combined = []
    with TemporaryDirectory(prefix="astra-tests-") as tmp, patch.dict(os.environ, env, clear=True):
        cache = Path(tmp) / "syntax.sqlite3"
        for name, tip in REPOS.items():
            repo = repository(name, tip, fetch=False)
            commits = pins[name]["commits"]
            if pins[name]["revision"] != tip or len(commits) != SIZE or len(set(commits)) != SIZE:
                raise ValueError("Expected the fixed public replay commits")
            rows, previous = [], None
            for commit in commits:
                row, previous = replay(repo, commit, cache, previous, args.extensions)
                rows.append(row)
            projects[name] = dict(revision=tip, summary=summary(rows), cases=rows)
            combined.extend(rows)
            print(name, summary(rows), flush=True)
    report = dict(summary=summary(combined), projects=projects)
    path = ROOT / "results" / ("extension_tests.json" if args.extensions else "public_tests.json")
    if (path.parent.is_symlink() or path.parent.is_junction() or path.is_symlink()
            or (path.exists() and path.stat().st_nlink != 1)):
        raise ValueError("Refusing linked output paths.")
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("Total", report["summary"])


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as exc:
        sys.exit(f"public_tests: {exc}")
