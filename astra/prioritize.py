"""Order impacted C# tests by marginal static reach per estimated millisecond."""
from collections import Counter, defaultdict
from fractions import Fraction
from heapq import heappop, heappush

from tree_sitter import Parser

from .csharp import LANGUAGE, TESTS, _simple
from .graph import Graph, _changed_nodes, _test_key, impact, qualified


DEFAULT_MS = 1000
DISABLED = {"Ignore", "Explicit", "Skip"}


def _identity(sym):
    return sym["path"], qualified(sym), sym["signature"]


def _all_cases_skipped(node):
    """Inspect named attribute arguments only. Keep mixed parameterized cases."""
    cases = []
    for group in node.named_children:
        if group.type != "attribute_list":
            continue
        for attr in group.named_children:
            if _simple(attr.child_by_field_name("name")).removesuffix("Attribute") not in TESTS:
                continue
            cases.append(any(
                _simple(arg.child_by_field_name("name")) in DISABLED
                and arg.named_children[-1].text not in (b"false", b"null")
                for args in attr.named_children if args.type == "attribute_argument_list"
                for arg in args.named_children if arg.type == "attribute_argument"
            ))
    return bool(cases) and all(cases)


def _disabled(graph, candidates):
    blocked = {qualified(s) for s in graph.nodes.values()
               if s["kind"] == "type" and DISABLED.intersection(s["attributes"])}
    disabled, trees = set(), {}
    for key, sym in graph.nodes.items():
        if not sym["test"] or _identity(sym) not in candidates:
            continue
        owner = sym["owner"]
        while owner and owner not in blocked:
            owner = owner.rpartition(".")[0]
        if owner or DISABLED.intersection(sym["attributes"]):
            disabled.add(_identity(sym))
        elif any(word in graph.body(key) for word in DISABLED):
            # The index stores attribute names, but not e.g. [Fact(Skip="...")].
            path = sym["path"]
            if path not in trees:
                trees[path] = Parser(LANGUAGE).parse(graph.snap.sources[path].encode())
            node = trees[path].root_node.descendant_for_byte_range(
                sym["start_byte"], sym["end_byte"])
            if node and _all_cases_skipped(node):
                disabled.add(_identity(sym))
    return disabled


def _evidence(before, after, delta, candidates):
    """One bit of evidence per non-test declaration, including removed edges."""
    changes, changed, reaches = [], set(), defaultdict(set)
    fixtures = {s["owner"] for g in (before, after) for s in g.nodes.values() if s["test"]}
    pairs = _changed_nodes(before, after, set(delta["files"]))
    for row, (_, old, new) in zip(delta["changes"], pairs, strict=True):
        sym = after.nodes[new] if new else before.nodes[old]
        if sym["test"]:
            if new:
                changed.add(_identity(sym))
            continue
        if sym["kind"] == "type" and qualified(sym) in fixtures:
            continue
        index = len(changes)
        changes.append(row)
        for graph, key in ((before, old), (after, new)):
            if not key or not candidates:
                continue
            for caller in graph.walk_back([key]):
                test = graph.nodes[caller]
                if test["test"] and (identity := _identity(test)) in candidates:
                    reaches[identity].add(index)
    return changes, changed, reaches


def _queue(tests, reaches, budget, hits):
    """Lazy greedy. A previously computed gain is always an upper bound."""
    heap, selected, deferred, covered = [], [], [], set()
    observed = set()

    def push(identity, gain, lines):
        row = tests[identity]
        cost = row["duration_ms"]
        # Exact old-line observations add evidence, never erase static candidates.
        heappush(heap, (-Fraction(gain + lines, cost), -lines, not row["changed"],
                        cost, identity, gain))

    for identity in tests:
        push(identity, len(reaches[identity]), len(hits[identity]))
    while heap:
        _, old_lines, _, cost, identity, previous = heappop(heap)
        row = tests[identity]
        gain = len(reaches[identity] - covered)
        lines = len(hits[identity] - observed)
        if gain != previous or lines != -old_lines:
            push(identity, gain, lines)
        elif cost <= budget:
            selected.append(dict(row, gain=gain, observed_gain=lines))
            budget -= cost
            covered.update(reaches[identity])
            observed.update(hits[identity])
        else:
            deferred.append(row)
    for row in deferred:
        row["gain"] = len(reaches[_test_key(row)] - covered)
        row["observed_gain"] = len(hits[_test_key(row)] - observed)
    return selected, deferred, covered, observed


def prioritize(before: Graph, after: Graph, *, budget_ms: int,
               durations: dict[str, int] | None = None, coverage: dict | None = None) -> dict:
    """Rank only impacted methods. This does not run tests or certify runtime coverage.

    Timing keys are fully qualified method names or 'name|signature' for overloads.
    A method cost includes all its parameterized cases. Change indices are zero-based.
    """
    if type(budget_ms) is not int or budget_ms < 0:
        raise ValueError("测试预算必须是非负整数毫秒。")
    if durations is None:
        durations = {}
    if not isinstance(durations, dict) or any(
            not isinstance(k, str) or not k.strip() or type(v) is not int or v <= 0
            for k, v in durations.items()):
        raise ValueError("测试耗时必须是测试完整名到正整数毫秒的映射。")

    delta = impact(before, after)
    tests = {_test_key(t): dict(t) for t in delta["tests"]}
    hits, unmatched = defaultdict(set), 0
    if coverage is not None:
        from .observed import import_observations
        hits, unmatched = import_observations(before, after, delta, coverage, tests)
    disabled = _disabled(after, tests)
    for identity in disabled:
        del tests[identity]
    changes, changed, reaches = _evidence(before, after, delta, tests)

    # Check uniqueness across the entire snapshot, including unaffected overloads.
    counts = Counter()
    for s in after.nodes.values():
        if s["test"]:
            counts.update((qualified(s), qualified(s) + "|" + s["signature"]))
    for identity, row in tests.items():
        _, name, signature = identity
        cost = next((durations[k] for k in (name + "|" + signature, name)
                     if counts[k] == 1 and k in durations), None)
        row.update(duration_ms=cost or DEFAULT_MS, estimated=cost is None,
                   changed=identity in changed, covers=sorted(reaches[identity]))
        row["observed"] = [dict(path=p, line=n) for p, n in sorted(hits[identity])]

    selected, deferred, covered, observed = _queue(tests, reaches, budget_ms, hits)
    estimated = sum(t["estimated"] for t in tests.values())
    reasons = list(delta["reasons"])
    if coverage is not None:
        reasons.append("旧版运行记录只说明测试曾触达改动前的行，不能推断当前版本的运行结果。")
        if unmatched:
            reasons.append(f"{unmatched} 项历史测试已改变或无法唯一匹配，未使用其覆盖记录。")
    if estimated:
        reasons.append(f"{estimated} 个测试没有唯一匹配的耗时，按每个 {DEFAULT_MS} 毫秒估算。")
    if delta["files"] and not tests:
        reasons.append("没有可优先执行的受影响测试，请执行全量回归并检查测试发现配置。")
    elif tests and not selected:
        reasons.append("预算不足以容纳任一候选测试。")
    if len(covered) < len(changes):
        reasons.append("所选测试未静态触达所有变更。可达性不代表实际执行覆盖率。")
    return dict(budget_ms=budget_ms, used_ms=sum(t["duration_ms"] for t in selected),
                coverage_supplied=coverage is not None, historical_lines=len(observed),
                unmatched_tests=unmatched,
                default_ms=DEFAULT_MS, candidates=len(tests), skipped=len(disabled),
                estimated=estimated, total_changes=len(changes), covered_changes=len(covered),
                changes=changes, uncovered=sorted(set(range(len(changes))) - covered),
                selected=selected, deferred=deferred, reasons=reasons, full_regression=True)
