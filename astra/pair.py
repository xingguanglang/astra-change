"""Audit the bytewise union of two committed C# and policy change sets."""
from pathlib import Path

from .cli import review
from .graph import Graph, binding_shifts
from .index import build, checked_root, git, git_snapshot
from .policy import parse_policy


def _tree(repo, rev):
    sha, rules, files = git_snapshot(repo, rev)
    if rules is not None:
        files["astra.toml"] = rules
    return sha, files


def _combine(base, left, right):
    """Each path is absent (None) or exact bytes. Never resolve competing edits."""
    combined, overlaps = {}, set()
    for path in base.keys() | left.keys() | right.keys():
        old, a, b = base.get(path), left.get(path), right.get(path)
        if a != old and b != old and a != b:
            overlaps.add(path)
            continue
        value = b if a == old else a
        if value is not None:
            combined[path] = value
    # A file on one side may also be a directory on the other.
    for path in combined:
        parent = path.rpartition("/")[0]
        while parent:
            if parent in combined:
                overlaps.update((parent, path))
            parent = parent.rpartition("/")[0]
    return combined, sorted(overlaps)


def _analyze(tree, cache, use_compiler, previous=None):
    files = tree.copy()
    policy = parse_policy(files.pop("astra.toml", b"").decode("utf-8-sig"))
    snapshot = build(files, cache, previous=previous)
    evidence = None
    if use_compiler:
        from .compiler import analyze
        evidence = analyze(snapshot.sources)
    binding = evidence if evidence and not evidence["errors"] else None
    return Graph(snapshot, binding), policy, evidence


def _findings(*args):
    rows = review(*args)["violations"]
    return [{key: row[key] for key in ("rule", "path", "line", "message")} for row in rows]


def audit(repo: Path, left: str, right: str, cache: Path | None = None, *,
          use_compiler=False) -> dict:
    """Review each side and the virtual union against one immutable merge base."""
    repo = checked_root(repo)
    if git(repo, "rev-parse", "--is-shallow-repository").strip() != b"false":
        raise ValueError("浅克隆无法确认唯一共同基线，请先补全历史。")
    if cache is not None:
        roots = git(repo, "rev-parse", "--path-format=absolute", "--show-toplevel",
                    "--git-common-dir", "--absolute-git-dir").decode().splitlines()
        if any(cache.resolve().is_relative_to(Path(root).resolve()) for root in roots):
            raise ValueError("跨分支检查的缓存必须位于工作树和 Git 目录外。")
    a, left_files = _tree(repo, left)
    b, right_files = _tree(repo, right)
    try:
        bases = git(repo, "merge-base", "--all", a, b).decode().split()
    except ValueError as exc:
        raise ValueError(f"无法确定共同基线。{exc}") from exc
    if len(bases) != 1:
        raise ValueError("两个提交必须具有唯一共同基线。")
    base, base_files = _tree(repo, bases[0])
    combined, overlaps = _combine(base_files, left_files, right_files)
    before = rules = None
    findings = {}
    facts, hashes, sites = {}, {}, {}
    compared = 0
    views = {"base": base_files, "left": left_files, "right": right_files}
    if not overlaps:
        views["combined"] = combined
    for name, tree in views.items():
        try:
            graph, policy, evidence = _analyze(tree, cache, use_compiler, before.snap if before else None)
        except ValueError as exc:
            if not overlaps:
                raise
            # Preserve conflict evidence even when one side deleted every .cs file.
            findings[name] = [dict(rule="astra.unavailable", path=".", line=1, message=str(exc))]
            continue
        findings[name] = _findings(graph, policy, before, rules, base)
        if evidence:
            hashes[name] = graph.snap.hashes
            sites[name] = graph.sites
            facts[name] = dict(errors=evidence["errors"], identifiable=len(sites[name]),
                               local=len(evidence["bindings"]), unbound=evidence["unbound"],
                               external=evidence["external"])
            if evidence["errors"]:
                detail = " | ".join(evidence["diagnostics"][:3])
                findings[name].append(dict(rule="astra.compiler_error", path=".", line=1,
                    message=f"Roslyn 检出 {evidence['errors']} 个编译错误。{detail}"))
        if name == "base":
            before, rules = graph, policy
    if overlaps:
        findings["combined"] = []
        status = "indeterminate"
    elif use_compiler and any(facts[k]["errors"] for k in ("base", "left", "right")):
        status = "indeterminate"
    elif any(findings[k] for k in ("base", "left", "right")):
        status = "preexisting"
    else:
        if use_compiler and not facts["combined"]["errors"]:
            shifts, compared = binding_shifts(hashes, sites)
            findings["combined"].extend(shifts)
        status = "interaction" if findings["combined"] else "clean"
    result = dict(base=base, left=a, right=b, status=status, overlaps=overlaps, findings=findings)
    if use_compiler:
        result["compiler"] = dict(views=facts, compared_sites=compared)
    return result
