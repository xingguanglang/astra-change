"""Propose reviewable first-call conventions. Never read or write a policy."""
from collections import defaultdict
import json
import re

from .graph import qualified, short


_TEST_TYPES = {"TestFixture", "TestFixtureSource", "TestClass", "TestSuite"}
_LOG_TYPE = re.compile(r"(?:Logger|Logging|Log|Console|Debug|Trace|Telemetry|Metrics)$")
_LOG_CALL = re.compile(r"^(?i:Log|Debug|Trace|Print|WriteLine|Info|Warn|Console)(?:$|[A-Z_])")


def infer(graph, minimum=2):
    """Require unanimity across all public overloads and distinct entry names.

    Only a unique, project-local target can be proposed. A rule cannot name a
    particular overload or disambiguate namespaces for a qualified guard.
    """
    if type(minimum) is not int or minimum < 2:
        raise ValueError("至少需要两个不同的公开方法。")
    if any(f["error"] for f in graph.snap.files.values()):
        return []

    declarations = defaultdict(list)
    owners = defaultdict(set)
    methods = defaultdict(list)
    public = defaultdict(list)
    excluded = set()
    for key, sym in graph.nodes.items():
        if sym["kind"] == "type":
            name = qualified(sym)
            declarations[name].append(sym)
            owners[sym["name"]].add(name)
            if (sym["name"].endswith(("Test", "Tests", "Specs"))
                    or _TEST_TYPES.intersection(sym["attributes"])
                    or {"test", "tests"}.intersection(sym["path"].lower().split("/")[:-1])):
                excluded.add(name)
        elif sym["kind"] == "method":
            methods[sym["owner"], sym["name"]].append(key)
            if sym["test"]:
                excluded.add(sym["owner"])
            if sym["public"]:
                public[sym["owner"]].append(key)

    def unique_owner(owner):
        parts = declarations.get(owner, [])
        return (parts and owner not in excluded
                and all(p.isidentifier() for p in owner.split("."))
                and len(owners[parts[0]["name"]]) == 1
                and (len(parts) == 1 or all(re.search(r"\bpartial\b", s["signature"]) for s in parts)))

    def resolve(key):
        caller = graph.nodes[key]
        call = caller.get("first_call")
        if not call or not call["name"].isidentifier() or _LOG_CALL.match(call["name"]):
            return None
        receiver = call["receiver"] or caller["owner"].split(".")[-1]
        candidates = owners.get(receiver, set())
        if len(candidates) != 1 or _LOG_TYPE.search(receiver):
            return None
        owner = next(iter(candidates))
        targets = methods.get((owner, call["name"]), [])
        if not unique_owner(owner) or len(targets) != 1 or targets[0] == key:
            return None
        target = targets[0]
        if graph.outgoing.get(key, {}).get(target) != call["line"]:
            return None
        nested = graph.nodes[target]["calls"]
        if nested and all(_LOG_TYPE.search(c["receiver"]) or _LOG_CALL.match(c["name"])
                          for c in nested):
            return None  # A local wrapper whose only calls are logging.
        return target

    suggestions = []
    for owner, keys in sorted(public.items()):
        if not unique_owner(owner) or len({graph.nodes[k]["name"] for k in keys}) < minimum:
            continue
        targets = {resolve(k) for k in keys}
        if None in targets or len(targets) != 1:
            continue
        guard = short(graph.nodes[targets.pop()])
        rid = f"first-{owner}-{guard}"
        if not re.fullmatch(r"[\w.-]+", rid):
            continue
        rule = dict(id=rid, kind="require_guard", type=owner, methods=["*"],
                    first=True, guard=guard, message=f"请核对 {owner} 的公开方法是否都应先调用 {guard}。")
        evidence = [dict(path=s["path"], line=s["first_call"]["line"], name=s["name"])
                    for s in (graph.nodes[k] for k in keys)]
        evidence.sort(key=lambda e: (e["path"], e["line"], e["name"]))
        suggestions.append(dict(rule=rule, evidence=evidence))
    return suggestions


def render_toml(suggestions):
    """Return a draft for manual review. Evidence is comment-only."""
    lines = ["# 仅供人工复核。当前代码中，这些类型的每个公开方法都以相同的调用开头。",
             "# 依据是静态语法和候选调用关系，无法证明运行时行为或业务要求。",
             "# 确认新入口也必须遵守后，再将所选规则加入 astra.toml。"]
    if not suggestions:
        lines.append("# 没有证据充分的建议。请先确认所有文件都已成功解析。")
    for suggestion in suggestions:
        lines.append("")
        for e in suggestion["evidence"]:
            source = f'{e["path"]}:{e["line"]} {e["name"]}'
            lines.append("# " + "".join(c if c.isprintable() else " " for c in source))
        lines.append("[[rules]]")
        for key, value in suggestion["rule"].items():
            lines.append(f"{key} = {json.dumps(value, ensure_ascii=False)}")
    return "\n".join(lines) + "\n"
