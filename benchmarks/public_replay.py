"""Fixed-title replay for three public C# repositories. No checkout or builds.

Run from the release root: python benchmarks/public_replay.py --fetch
Without --fetch the replay uses only the existing local bare repositories.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from astra.graph import Graph
from astra.index import build, git, git_snapshot
from astra.planner import plan, rank, source_rank
from skeleton import make_context

REPOS = {
    "ardalis/GuardClauses": "7a5cbc075fe80066682359b2d086ad3b86864c44",
    "Humanizr/Humanizer": "2af006adb52d9697a00e5efee4a9a29a3b558a84",
    "FluentValidation/FluentValidation": "5903fa65863ec66dabf10646b9c09b33130a03e8"
}
DATA = ROOT / "results" / "public"
SIZE = 12
BUDGET = 4000
MODES = ("windows", "symbols", "hybrid")


def repository(name, tip, fetch):
    path = DATA / name.split("/")[-1]
    if fetch:
        if not path.exists():
            subprocess.run(["git", "init", "--quiet", "--bare", str(path)], check=True)
        subprocess.run(["git", "-C", str(path), "fetch", "--no-tags", "--depth=140",
                        f"https://github.com/{name}.git", tip], check=True, timeout=120)
    if not path.is_dir():
        raise ValueError("Run once with --fetch to acquire the frozen source snapshots.")
    return path


def changed(repo, parent, commit):
    """Nonblank old-side lines in modified (not new/deleted/renamed) C# files."""
    patch = git(repo, "-c", "core.quotePath=false", "diff", "--no-prefix",
                "--no-color", "-U0", "--inter-hunk-context=0", "--no-ext-diff",
                "--no-textconv", "--no-renames", "--diff-filter=M", parent, commit,
                "--", "*.cs").decode("utf-8", "replace")
    hits = set()
    for block in re.split(r"^diff --git ", patch, flags=re.M)[1:]:
        head = re.search(r"^--- (.+)$", block, flags=re.M)
        if not head:
            continue
        path = head[1].rstrip("\t")
        parts = [x.lower() for x in path.split("/")]
        if any("test" in p or p in {"benchmarks", "samples", "examples"} for p in parts):
            continue
        for hunk in re.split(r"(?m)^@@ ", block)[1:]:
            m = re.match(r"-(\d+)(?:,(\d+))? \+\d+(?:,\d+)? @@[^\n]*\n", hunk)
            if not m:
                continue
            old = re.findall(r"^-(.*)", hunk[m.end():], re.M)
            if len(old) != int(m[2] or 1):
                raise ValueError("Unexpected diff layout")
            hits.update((path, n) for n, s in enumerate(old, int(m[1])) if s.strip())
    return hits


def tasks(repo, tip):
    log = git(repo, "log", "--first-parent", "-n", "120", "--format=%H%x09%P%x09%s", tip)
    count = 0
    for entry in log.decode().splitlines():
        commit, parents, title = entry.split("\t", 2)
        if len(parents.split()) != 1:
            continue
        query = re.sub(r"\s*\(#\d+\)\s*$", "", title).strip()
        if not query:
            continue
        truth = changed(repo, parents, commit)
        if truth:
            yield parents, commit, query, truth
            count += 1
            if count == SIZE:
                return


def replay(repo, parent, commit, query, truth):
    _, _, raw = git_snapshot(repo, parent)
    snap = build(raw, DATA / "cache.sqlite3")
    graph = Graph(snap)
    baseline = source_rank(graph, query)
    candidates = [graph.nodes[key]["path"] for key, _, _ in rank(graph, query)]
    ranked = list(dict.fromkeys(candidates))[:5]
    windows = make_context({p: snap.sources[p] for p in baseline}, query, BUDGET, "windows")
    texts = {"windows": (windows.text, windows.lines)}
    errors = {}
    for mode in MODES[1:]:
        try:
            packet = plan(graph, {"rules": []}, query, BUDGET, mode=mode, paths=baseline)
            texts[mode] = packet["text"], packet["visible"]
        except ValueError as exc:
            errors[mode] = str(exc)
            texts[mode] = "", set()
    targets = {p for p, _ in truth}
    record = {"commit": commit, "parent": parent, "title": query,
              "changed": sorted(targets), "eligible_lines": len(truth),
              "source_top5": baseline, "symbol_top5": ranked, "files": len(raw),
              "source_hit": int(not targets.isdisjoint(baseline)),
              "symbol_hit": int(not targets.isdisjoint(ranked)),
              "parse_errors": len(snap.stats()["errors"]), "errors": errors}
    for mode, (text, lines) in texts.items():
        if len(text) > BUDGET:
            raise ValueError("Presentation budget exceeded")
        record[mode] = {"chars": len(text), "lines": len(truth & lines),
                        "hit": int(not truth.isdisjoint(lines))}
    return record


def summary(rows):
    return {
        "cases": len(rows),
        "source_top5_hits": sum(r["source_hit"] for r in rows),
        "symbol_top5_hits": sum(r["symbol_hit"] for r in rows),
        "old_line_hits": {m: sum(r[m]["hit"] for r in rows) for m in MODES},
        "file_versions": sum(r["files"] for r in rows),
        "parse_errors": sum(r["parse_errors"] for r in rows),
        "packing_errors": sum(len(r["errors"]) for r in rows),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="Fetch the three pinned Git histories")
    parser.add_argument("--repo", choices=REPOS, help="Restrict replay to one project")
    args = parser.parse_args()
    os.environ.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
    DATA.mkdir(parents=True, exist_ok=True)
    all_rows, digest = [], {}
    for name, tip in REPOS.items():
        if args.repo and name != args.repo:
            continue
        folder = repository(name, tip, args.fetch)
        start = time.monotonic()
        rows = []
        for case in tasks(folder, tip):
            row = replay(folder, *case)
            rows.append(row)
            print(name, len(rows), row["commit"][:9], flush=True)
        report = dict(repo=name, revision=tip, budget_chars=BUDGET, summary=summary(rows), cases=rows)
        file = DATA / (name.split("/")[-1] + ".json")
        file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        digest[name] = {"revision": tip, "summary": summary(rows),
                        "commits": [r["commit"] for r in rows]}
        all_rows.extend(rows)
        print(name, round(time.monotonic()-start, 2), report["summary"], flush=True)
    if not args.repo:
        (DATA / "summary.json").write_text(
            json.dumps(digest, indent=2) + "\n", encoding="utf-8", newline="\n")
    print("Total", summary(all_rows))


if __name__ == "__main__":
    main()
