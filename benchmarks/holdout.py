"""Flip every previously untouched comparison in the pinned C# rewards fixture."""
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT))

from tree_sitter import Parser

from astra.csharp import LANGUAGE
from astra.prioritize import prioritize
from benchmarks.observed_selection import collect, _save
from benchmarks.test_selection import (API, BAG, BUDGETS, MUTATIONS, PINS, PREFIX,
                                       REWARD, SERVICE, SUITE, TESTS, UNIT_MS,
                                       _execute, _fixture, _graph, _score)


FLIP = {"==": "!=", "!=": "==", ">=": "<", "<=": ">", ">": "<=", "<": ">="}
# This is an assertion on the entire AST enumeration before any C# runs.
# Never silently shrink the set or compile a newly encountered mutation.
EXPECTED = (
    (API, 13, "=="), (BAG, 12, "<"), (BAG, 21, "<="),
    (REWARD, 15, "<="), (REWARD, 16, "<="),
    (SERVICE, 16, "<"), (SERVICE, 17, "=="), (SERVICE, 56, "!="),
)


def _manifest():
    base = _fixture()
    prior = {}
    for name, path, original, _ in MUTATIONS:
        needle = original.encode()
        raw = base[path]
        if raw.count(needle) != 1:
            raise ValueError(f"Ambiguous prior mutation: {name}")
        line = raw.count(b"\n", 0, raw.index(needle)) + 1
        for offset in range(needle.count(b"\n") + 1):
            prior.setdefault((path, line + offset), []).append(name)

    included, excluded = [], []
    for path, raw in sorted(base.items()):
        if path == SUITE:
            continue
        root = Parser(LANGUAGE).parse(raw).root_node
        if root.has_error:
            raise ValueError(f"Unexpected parse error: {path}")
        stack = [root]
        while stack:
            node = stack.pop()
            stack.extend(reversed(node.named_children))
            if node.type != "binary_expression":
                continue
            token = node.child_by_field_name("operator")
            op = token.text.decode()
            if op not in FLIP:
                continue
            line = token.start_point.row + 1
            site = dict(path=path, line=line, start=token.start_byte,
                        expression=node.text.decode(), old=op, new=FLIP[op])
            if (path, line) in prior:
                excluded.append(dict(site, prior=prior[path, line]))
            else:
                included.append(site)
    if tuple((s["path"], s["line"], s["old"]) for s in included) != EXPECTED:
        raise ValueError("AST comparison manifest changed. Refusing to run.")
    previous = [dict(path=p, line=n, names=names) for (p, n), names in sorted(prior.items())]
    return base, previous, excluded, included


def _plans(base, sites, coverage):
    before = _graph(base)
    costs = {PREFIX + test: UNIT_MS for test in TESTS}
    plans = []
    for site in sites:
        path, start = site["path"], site["start"]
        raw = base[path]
        end = start + len(site["old"])
        edited = raw[:start] + site["new"].encode() + raw[end:]
        sources = {**base, path: edited}
        after = _graph(sources)
        batches = []
        for k in BUDGETS:
            batch = dict(k=k, alphabetical=list(TESTS[:k]))
            for key, evidence in (("selected", None), ("observed", coverage)):
                plan = prioritize(before, after, budget_ms=k * UNIT_MS,
                                  durations=costs, coverage=evidence)
                chosen = [t["name"].removeprefix(PREFIX) for t in plan["selected"]]
                if (plan["unmatched_tests"] or len(chosen) > k or len(set(chosen)) != len(chosen)
                        or not set(chosen) <= set(TESTS)):
                    raise ValueError(f"Invalid ranking at {path}:{site['line']}")
                batch[key] = chosen
            batches.append(batch)
        observed_by = [t for t in TESTS if site["line"] in coverage["tests"][PREFIX + t].get(path, [])]
        plans.append((sources, dict(site, batches=batches, observed_by=observed_by)))
    return plans


def main():
    if os.name != "nt" or len(sys.argv) != 1:
        raise ValueError("Run on Windows with .NET Framework, without arguments.")
    base, prior, excluded, sites = _manifest()
    # Only the pinned unmodified baseline is instrumented. Freeze both rankings
    # for every mutant before the first mutant can be compiled or tested.
    plans = _plans(base, sites, collect())
    baseline = _execute(base)
    if "FAIL" in baseline.values():
        raise ValueError("The unmodified baseline failed.")
    cases, complete = [], []
    for sources, case in plans:
        cases.append(case)
        try:
            outcomes = _execute(sources)
        except (OSError, ValueError) as error:
            status = "compile_error" if "csc.exe" in str(error) else "execution_error"
            case.update(status=status, error=str(error), outcomes={t: "UNKNOWN" for t in TESTS})
            continue
        case.update(status="detected" if "FAIL" in outcomes.values() else "survived",
                    outcomes=outcomes)
        for batch in case["batches"]:
            batch["observed_hit"] = any(outcomes[t] == "FAIL" for t in batch["observed"])
        complete.append(case)

    summary = _score(complete)
    for i, row in enumerate(summary):
        row["static_hits"] = row.pop("astra_hits")
        row["observed_hits"] = sum(c["batches"][i]["observed_hit"] for c in complete)
    result = dict(fixture_sha256=PINS, test_class=PREFIX[:-1], baseline=baseline,
                  unit_ms=UNIT_MS, measured_latency=False, prior_lines=prior,
                  comparisons=len(sites) + len(excluded), excluded=excluded,
                  mutants=len(cases), complete=len(complete), unresolved=len(cases)-len(complete),
                  full_hits=sum(c["status"] == "detected" for c in cases),
                  summary=summary, cases=cases)
    _save("holdout.json", result)
    print(json.dumps({k: result[k] for k in ("comparisons", "mutants", "complete", "unresolved",
                                            "full_hits", "summary")}, indent=2))
    if result["unresolved"]:
        raise ValueError("Incomplete mutant executions. See results/holdout.json.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        sys.exit(f"holdout: {error}")
