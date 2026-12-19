"""Single-process, single-thread C# index, impact and context microbenchmark."""
import argparse
from importlib.metadata import version
import json
from pathlib import Path
import platform
import sqlite3
from statistics import median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT))

from astra import __version__
from astra.graph import Graph, impact
from astra.index import build
from astra.planner import plan


SIZES = (100, 500, 1000, 2000)
REPEATS = 3
QUERY = "Rate0007 BasisPoints 手续费"
BUDGET = 4000
EDIT = "Pricing/Rate0007.cs"
POLICY = {"rules": [dict(id="no-console", kind="forbid_type", scope="**", type="Console")]}


def sources(count):
    """Add independent five-file checkout modules, reusing short method names."""
    if count < 40 or count % 5:
        raise ValueError("Expected a multiple of five, at least 40.")
    files = {}
    for i in range(count // 5):
        n = f"{i:04d}"
        files[f"Pricing/Rate{n}.cs"] = f"""namespace Shop;
public static class Rate{n}
{{
    /// 手续费费率，单位为基点。
    static int BasisPoints(int cents) => cents > 5000 ? 85 : 100;
    static int RoundUp(int value) => (value + 9999) / 10000;
    public static int Fee(int cents) => RoundUp(cents * BasisPoints(cents));
}}
"""
        files[f"Pricing/Credit{n}.cs"] = f"""namespace Shop;
public static class Credit{n}
{{
    public static int Reward(int cents) => cents / 50;
    public static int Net(int cents) => cents - Reward(cents);
}}
"""
        files[f"Orders/Quote{n}.cs"] = f"""namespace Shop;
public static class Quote{n}
{{
    public static int Estimate(int cents) => Credit{n}.Net(cents) + Rate{n}.Fee(cents);
    public static int Settle(int cents) => Credit{n}.Net(cents) + Rate{n}.Fee(cents);
}}
"""
        files[f"Api/Checkout{n}.cs"] = f"""namespace Shop;
public static class Checkout{n}
{{
    public static int Preview(int cents) => Quote{n}.Estimate(cents);
    public static int Submit(int cents) => Quote{n}.Settle(cents);
}}
"""
        files[f"Tests/Checkout{n}Tests.cs"] = f"""namespace Shop;
public class Checkout{n}Tests
{{
    public class TestAttribute : System.Attribute {{ }}
    [Test] public void PreviewIncludesFee()
    {{
        if (Checkout{n}.Preview(1000) != 990) throw new System.Exception();
    }}
    [Test] public void PaymentIncludesFee()
    {{
        if (Checkout{n}.Submit(1000) != 990) throw new System.Exception();
    }}
    [Test] public void CreditOnly()
    {{
        if (Credit{n}.Net(1000) != 980) throw new System.Exception();
    }}
}}
"""
    return {path: source.encode() for path, source in files.items()}


def timed(function, *args, **kwargs):
    start = perf_counter_ns()
    result = function(*args, **kwargs)
    return result, (perf_counter_ns() - start) / 1_000_000


def check_index(snapshot, count, parsed):
    stats = snapshot.stats()
    if (stats["files"], stats["parsed"], stats["cached"], stats["errors"]) != (
        count, parsed, count - parsed, []
    ):
        raise ValueError(f"Unexpected cache or parse result: {stats}")
    return dict(parsed=stats["parsed"], cached=stats["cached"])


def measure(count, cache):
    raw = sources(count)
    altered = dict(raw)
    altered[EDIT] = raw[EDIT].replace(b"85 : 100;", b"85 : 120;")
    cold, cold_ms = timed(build, raw, cache)
    counts = {"cold": check_index(cold, count, count)}
    before, graph_ms = timed(Graph, cold)
    hot_ms = []
    for _ in range(REPEATS):
        hot, ms = timed(build, raw, cache)
        hot_ms.append(ms)
        counts["hot"] = check_index(hot, count, 0)
        del hot

    changed, edit_ms = timed(build, altered, cache)
    counts["edit"] = check_index(changed, count, 1)
    after, rebuild_ms = timed(Graph, changed)
    delta, impact_ms = timed(impact, before, after)
    names = sorted(t["name"] for t in delta["tests"])
    if (delta["files"] != [EDIT] or len(delta["changes"]) != 1
            or delta["changes"][0]["name"] != "Shop.Rate0007.BasisPoints"
            or names != ["Shop.Checkout0007Tests.PaymentIncludesFee",
                         "Shop.Checkout0007Tests.PreviewIncludesFee"]):
        raise ValueError("Unexpected change or impacted tests.")

    plans_ms = []
    for _ in range(REPEATS):
        packet, ms = timed(plan, after, POLICY, QUERY, BUDGET)
        plans_ms.append(ms)
        visible = packet["visible"]
        if (len(packet["text"]) != packet["cost"] or not 0 < packet["cost"] <= BUDGET
                or (EDIT, delta["changes"][0]["line"]) not in visible):
            raise ValueError("Context missed the edited line or exceeded the character budget.")

    # Replay the *same* edit with only the in-process baseline available.
    # Never let the altered row just inserted above count as a cache hit.
    fresh = cache.with_name("memory.sqlite3")
    if fresh.exists():
        raise ValueError("The memory comparison needs an empty SQLite database.")
    reused, memory_ms = timed(build, altered, fresh, previous=before.snap)
    reuse = reused.stats()
    if (reuse["memory_hits"] != count - 1 or reuse["parsed"] != 1 or reuse["errors"]
            or reused.hashes != changed.hashes):
        raise ValueError("Expected the same snapshot with one parse and N-1 memory hits.")
    counts["memory"] = dict(parsed=reuse["parsed"], memory_hits=reuse["memory_hits"])
    if impact(before, Graph(reused)) != delta:
        raise ValueError("The in-process index changed the impact or test candidates.")

    stats = after.stats()
    times = dict(cold_build=cold_ms, graph=graph_ms, hot_build=median(hot_ms),
                 edit_build=edit_ms, memory_build=memory_ms, edit_graph=rebuild_ms, impact=impact_ms,
                 edit_to_impact=edit_ms + rebuild_ms + impact_ms, plan=median(plans_ms))
    return dict(
        files=count, source_bytes=sum(map(len, raw.values())), lines=sum(x.count(b"\n") for x in raw.values()),
        symbols=stats["symbols"], edges=stats["edges"], tests=stats["test_methods"],
        ambiguous_calls=stats["ambiguous_calls"], unbound_calls=stats["unbound_calls"],
        parse_errors=len(stats["errors"]), cache=counts, affected=delta["affected"], impacted_tests=names,
        packet_chars=packet["cost"], full_bodies=len(packet["full_bodies"]), edited_line_visible=True,
        ms={k: round(v, 3) for k, v in times.items()},
        samples_ms=dict(hot_build=[round(v, 3) for v in hot_ms], plan=[round(v, 3) for v in plans_ms]),
    )


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    environment = dict(system=platform.system(), architecture=platform.machine(),
                       python=platform.python_version(), sqlite=sqlite3.sqlite_version,
                       tree_sitter=version("tree-sitter"), csharp=version("tree-sitter-c-sharp"),
                       astra=__version__, workers=1)
    rows = []
    for count in SIZES:
        with TemporaryDirectory(prefix="astra-scale-") as tmp:
            row = measure(count, Path(tmp) / "ast.sqlite3")
        rows.append(row)
        print(count, json.dumps(row["ms"]), flush=True)
    data = dict(dataset="synthetic-checkout-v1", environment=environment, query=QUERY,
                budget_chars=BUDGET, repeats=REPEATS, edit=EDIT, runs=rows)
    path = ROOT / "results" / "scale.json"
    path.parent.mkdir(exist_ok=True)
    if (path.parent.is_symlink() or path.parent.is_junction() or path.is_symlink()
            or (path.exists() and path.stat().st_nlink != 1)):
        raise ValueError("Refusing linked output paths.")
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as exc:
        sys.exit(f"scale: {exc}")
