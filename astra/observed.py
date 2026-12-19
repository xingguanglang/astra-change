"""Optional test-to-line evidence from a specific old snapshot. No test execution."""
from collections import defaultdict
from difflib import SequenceMatcher

from .graph import qualified


def _index(graph):
    entries = defaultdict(list)
    for key, sym in graph.nodes.items():
        if sym["test"]:
            name = qualified(sym)
            entries[name].append(key)
            entries[name + "|" + sym["signature"]].append(key)
    return entries


def _old_lines(before, after, delta):
    """Only old lines deleted or replaced. An insertion has no old witness."""
    touched = {}
    for path in delta["files"]:
        if path not in before.snap.sources:
            continue
        old = before.snap.sources[path].split("\n")
        new = after.snap.sources.get(path, "").split("\n")
        matcher = SequenceMatcher(None, old, new)
        touched[path] = {i + 1 for kind, start, end, _, _ in matcher.get_opcodes()
                         if kind in ("delete", "replace") for i in range(start, end)
                         if old[i].strip()}
    return touched


def import_observations(before, after, delta, raw, candidates):
    """Return observations separately from call chains, even when the latter are absent."""
    if (not isinstance(raw, dict) or set(raw) != {"schema", "hashes", "tests"}
            or type(raw["schema"]) is not int or raw["schema"] != 1
            or not isinstance(raw["tests"], dict)):
        raise ValueError("旧版覆盖记录应为 schema 1 的 hashes 和 tests 对象。")
    if raw["hashes"] != before.snap.hashes:
        raise ValueError("覆盖记录与基线 C# 内容不一致，请用对应的基线版本重新采集。")
    old, new = _index(before), _index(after)
    sizes = {p: text.count("\n") + 1 for p, text in before.snap.sources.items()}
    changed = _old_lines(before, after, delta)
    hits, unmatched = defaultdict(set), 0
    for name, paths in raw["tests"].items():
        if not isinstance(name, str) or not name.strip() or not isinstance(paths, dict):
            raise ValueError("覆盖记录需要非空测试名称和文件行号映射。")
        evidence = set()
        for path, lines in paths.items():
            if (path not in sizes or not isinstance(lines, list)
                    or any(type(n) is not int or not 1 <= n <= sizes[path] for n in lines)):
                raise ValueError("覆盖记录中的文件或行号超出基线范围。")
            if path in changed:
                evidence.update((path, n) for n in lines if n in changed[path])
        if len(old.get(name, ())) != 1 or len(new.get(name, ())) != 1:
            unmatched += 1
            continue
        a, b = old[name][0], new[name][0]
        if before.body(a) != after.body(b):
            unmatched += 1
            continue
        if not evidence:
            continue
        sym = after.nodes[b]
        ident = sym["path"], qualified(sym), sym["signature"]
        # An observed path can be absent from the static graph, e.g. reflection.
        # Never invent a call chain or claim that the new version executes it.
        candidates.setdefault(ident, dict(path=sym["path"], line=sym["line"], name=ident[1],
                                          signature=ident[2], chain=[], from_base=True))
        hits[ident].update(evidence)
    return hits, unmatched
