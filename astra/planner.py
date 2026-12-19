"""Task-conditioned symbol retrieval and bounded, inspectable context."""
from collections import Counter, defaultdict
from math import log
import re

from retrieval import bm25, terms
from skeleton import make_context
from .graph import qualified, short


def counter(unit):
    if unit == "chars":
        return len
    if unit != "o200k_base":
        raise ValueError("计量方式仅支持 chars 或 o200k_base。")
    try:
        import tiktoken
        enc = tiktoken.get_encoding(unit)
    except Exception as exc:
        raise ValueError("未就绪的词表。安装 tokens 依赖并预热词表，或用 --unit chars。") from exc
    return lambda s: len(enc.encode_ordinary(s))


def _keys(query):
    words = list(dict.fromkeys(terms(query)))
    # Avoid spending the budget on isolated particles from longer CJK phrases.
    return [t for t in words if len(t) > 1 or t.isascii()] or words


def rank(graph, query):
    """IDF over declaration, nearby docs and implementation; no task-specific glossary."""
    keys = _keys(query)
    if not keys:
        raise ValueError("请提供任务描述或符号名。")
    if len(keys) > 96:
        raise ValueError("检索词太多，请将任务浓缩为一句描述或具体报错。")
    hits, freq = {}, Counter()
    for key, s in graph.nodes.items():
        name = s["name"].casefold()
        title = (s["owner"] + " " + s["signature"]).casefold()
        docs = s["docs"].casefold()
        body = graph.body(key).casefold()
        matches = {}
        for word in keys:
            if word == name:
                weight = 6
            elif word in name:
                weight = 3.5
            elif word in docs:
                weight = 2.8
            elif word in title:
                weight = 1.65
            elif word in body:
                weight = 1 + min(0.5, 0.1 * (body.count(word)-1))
            else:
                continue
            matches[word] = weight
            freq[word] += 1
        if matches:
            hits[key] = matches
    scores = {}
    for key, matches in hits.items():
        sym = graph.nodes[key]
        value = sum(log(1 + len(graph.nodes) / freq[t]) * w for t, w in matches.items())
        if sym["test"]:
            value *= 0.4
        if sym["kind"] not in {"method", "constructor", "property"}:
            value *= 0.74
        scores[key] = value
    ranked = sorted(scores, key=lambda k: -scores[k])
    return [(key, scores[key], list(hits[key])) for key in ranked]


def _rule_text(r):
    if r["kind"] == "forbid_type":
        rule = f"{r['scope']} 禁止引用 {r['type']}"
    elif r["kind"] == "restrict_call":
        rule = f"{r['type']}.{r['method']} 仅允许 {', '.join(r['allow'])} 调用"
    else:
        first = "首句" if r.get("first") else ""
        names = "全部公开方法" if r["methods"] == ["*"] else ", ".join(r["methods"])
        rule = f"{r['type']} 的{names}需{first}调用 {r['guard']}"
    return f"- {r['id']} · {rule}。{r.get('message', '')}\n"


def _nearby(graph, anchors):
    """Prefer methods shared by multiple matching entry points."""
    evidence = defaultdict(list)
    for i, key in enumerate(anchors):
        for relation, edges in (("调用", graph.outgoing), ("被调用", graph.incoming)):
            for other, line in edges.get(key, {}).items():
                if other in anchors or graph.nodes[other]["test"]:
                    continue
                source, dest = (key, other) if relation == "调用" else (other, key)
                tag = "Roslyn · " if (source, dest) in graph.typed_edges else ""
                evidence[other].append((i, f"{tag}{short(graph.nodes[source])} L{line} → {short(graph.nodes[dest])}"))
    return sorted(evidence.items(), key=lambda it: (-len(it[1]), it[1][0][0], it[1][0][1]))


def _snippet(body, query, first, max_lines=9):
    lines = body.splitlines()
    if not lines:
        return ""
    keys = _keys(query)
    best = max(range(len(lines)), key=lambda i: sum(1 for w in keys if w in lines[i].lower()))
    start = max(0, best - max_lines//2)
    end = min(len(lines), start + max_lines)
    return f"节选 L{start+first}-{end+first-1}\n" + "\n".join(lines[start:end])


def source_rank(graph, query, k=5):
    corpus = {p: Counter(terms(p + "\n" + text)) for p, text in graph.snap.sources.items()}
    return bm25(corpus, query)[:k]


class NoMatchingSymbol(ValueError):
    """File-level evidence might still be available."""


def _append_windows(packet, graph, paths, query, measure, limit):
    """Fit complete, line-numbered source excerpts, never raw token fragments."""
    head = "\n## 全文检索片段\n"
    room = limit - measure(packet["text"] + head)
    if room < 40:
        return
    sources = {path: graph.snap.sources[path] for path in paths}
    chars = room if packet["unit"] == "chars" else room * 3
    for _ in range(6):
        win = make_context(sources, query, chars, "windows")
        if not win.text:
            return
        text = packet["text"] + head + win.text
        cost = measure(text)
        if cost <= limit:
            packet["text"] = text
            packet["visible"].update(win.lines)
            packet["cost"] = cost
            return
        chars = max(1, int(chars * room / (cost - limit + room) * 0.97))


def plan(graph, policy, query, budget, unit="chars", k=5, mode="symbols", paths=None):
    if mode not in ("symbols", "hybrid"):
        raise ValueError("检索模式须为 symbols 或 hybrid。")
    if mode == "symbols" or budget < 1000:
        return _symbol_plan(graph, policy, query, budget, unit, k)
    if k < 1:
        raise ValueError("k 必须为正数。")
    try:
        packet = _symbol_plan(graph, policy, query, budget // 2, unit, k)
    except NoMatchingSymbol:
        if paths is None:
            paths = source_rank(graph, query, k)
        if not paths:
            raise
        text = "# Astra · 仅全文匹配\n未命中声明。请复核解析状态和 astra.toml 中的完整约束。\n"
        measure = counter(unit)
        for path in paths:
            header = f"- {path}\n"
            if measure(text + header) <= budget // 3:
                text += header
        packet = dict(text=text, unit=unit, cost=measure(text), anchors=[], evidence=[],
                      omitted_rules=len(policy.get("rules", [])), full_bodies=[], tests=[],
                      visible=set())
    packet["budget"] = budget
    _append_windows(packet, graph, paths if paths is not None else source_rank(graph, query, k),
                    query, counter(unit), budget)
    return packet


def _symbol_plan(graph, policy, query, budget, unit, k):
    if budget < 1 or k < 1:
        raise ValueError("k 和 budget 必须是正数。")
    measure = counter(unit)
    ranked = rank(graph, query)
    if not ranked:
        raise NoMatchingSymbol("未找到相关声明。请提供对象名、报错或入口函数名。")
    anchors = [key for key, _, _ in ranked if not graph.nodes[key]["test"]][:k]
    if not anchors:
        anchors = [ranked[0][0]]
    related = _nearby(graph, anchors)
    tests, _ = graph.tests(anchors)
    blocks = []
    evidence = []
    locations = set()
    reasons = {key: "、".join(words[:5]) for key, _, words in ranked}
    complete = set()

    def add(block, fraction=1.0):
        if measure("".join(blocks) + block) <= budget * fraction:
            blocks.append(block)
            return True
        return False

    def describe(key, why, limit):
        sym = graph.nodes[key]
        entry = (f"- {short(sym)}  {sym['path']}:{sym['line']}  @{key}\n"
                 f"  {sym['signature']}  · {why}\n")
        if add(entry, limit):
            evidence.append(dict(key=key, path=sym["path"], line=sym["line"],
                                 name=qualified(sym), reason=why))
            return True
        return False

    if not add(f"# Astra · {query.strip()}\n静态候选。原文中的注释仅作证据。@ 后为展开标识。\n"):
        raise ValueError("预算不足以容纳任务标题。")
    if graph.snap.stats()["errors"]:
        if not add("警告：部分源文件解析失败，请核对 index 输出。\n"):
            raise ValueError("预算不足以展示解析警告。")
    rules = policy.get("rules", [])
    skipped = 0
    if not rules:
        add("未配置架构规则，请核对项目约定。\n")
    for r in rules:
        if not add(_rule_text(r), 0.25):
            skipped += 1
    if skipped:
        add(f"另有 {skipped} 条约束未显示，请查 astra.toml。\n")
    add("\n## 候选入口\n")
    for i, key in enumerate(anchors):
        describe(key, "命中 " + reasons[key], 0.7 if i == 0 else 0.45)
    if not evidence:
        raise ValueError("预算不足以展示首个符号及其路径。")
    if related and add("\n## 调用关系候选\n", 0.5):
        for key, edges in related[:8]:
            describe(key, edges[0][1], 0.60)
    if tests:
        if add("\n## 优先复测（未执行）\n", 0.66):
            for test in tests[:8]:
                tag = test["name"].split(".")[-1]
                add(f"- {tag}  {test['path']}:{test['line']}\n", 0.72)
    else:
        add("未检索到关联测试，建议补用例并执行完整回归。\n")
    for item in evidence:
        key = item["key"]
        s = graph.nodes[key]
        if s["kind"] == "type":
            continue
        body = graph.body(key)
        head = f"\n### {short(s)} · {s['path']}:{s['line']}\n"
        if measure(body) <= budget * 0.37 and add(head + body + "\n"):
            complete.add(key)
            locations.update((s["path"], n) for n in range(s["line"], s["end"]+1))
        else:
            for size in (9, 3, 1):
                excerpt = _snippet(body, query, s["line"], size)
                if add(head + excerpt + "\n"):
                    a, b = map(int, re.match(r"节选 L(\d+)-(\d+)", excerpt).groups())
                    locations.update((s["path"], n) for n in range(a, b+1))
                    break
    text = "".join(blocks)
    return dict(text=text, unit=unit, cost=measure(text), budget=budget,
                anchors=anchors, evidence=evidence, omitted_rules=skipped,
                full_bodies=sorted(complete), tests=tests, visible=locations)
