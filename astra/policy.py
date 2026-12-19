"""Declarative checks on C# syntax. No type binding or control-flow proof."""

import re
import tomllib
from fnmatch import fnmatchcase
from functools import cache
from pathlib import Path


_REQUIRED = {
    "forbid_type": {"scope"},
    "restrict_call": {"method", "allow"},
    "require_guard": {"methods", "guard"},
}
_COMMON = {"id", "kind", "type", "scope", "message"}


def _valid_pattern(pattern: str) -> bool:
    """Anchored POSIX paths. Only a whole ** component spans directories."""
    return not any(c in pattern for c in "\\:[]") and all(
        part not in {"", ".", ".."} and ("**" not in part or part == "**")
        for part in pattern.split("/")
    )


def _matches(path: str, pattern: str) -> bool:
    parts = path.split("/")
    globs = pattern.split("/")

    @cache
    def match(i, j):
        if j == len(globs):
            return i == len(parts)
        if globs[j] == "**":
            return match(i, j+1) or (i < len(parts) and match(i+1, j))
        return i < len(parts) and fnmatchcase(parts[i], globs[j]) and match(i+1, j+1)

    return match(0, 0)


def parse_policy(text: str) -> dict:
    """Parse astra.toml and reject misspelled or ambiguous rule fields."""
    doc = tomllib.loads(text.removeprefix("\ufeff"))
    if extra := doc.keys() - {"rules"}:
        raise ValueError(f"astra.toml 不识别顶层字段 {sorted(extra)}")
    rules = doc.get("rules", [])
    if not isinstance(rules, list):
        raise ValueError("astra.toml 请使用 [[rules]] 声明规则")
    seen = set()
    for index, rule in enumerate(rules, 1):
        label = f"astra.toml 第 {index} 条规则"
        if not isinstance(rule, dict) or not isinstance(rule.get("kind"), str):
            raise ValueError(f"{label} 需要 kind 字符串")
        kind = rule["kind"]
        if kind not in _REQUIRED:
            raise ValueError(f"{label} 不识别 kind {kind!r}")
        optional = {"first"} if kind == "require_guard" else set()
        if extra := rule.keys() - _COMMON - _REQUIRED[kind] - optional:
            raise ValueError(f"{label} 不识别字段 {sorted(extra)}")
        if missing := ({"id", "type"} | _REQUIRED[kind]) - rule.keys():
            raise ValueError(f"{label} 缺少字段 {sorted(missing)}")
        for key, value in rule.items():
            if key == "first":
                if not isinstance(value, bool):
                    raise ValueError(f"{label} 的 first 应为布尔值")
                continue
            if key == "methods" and value == ["*"]:
                continue
            values = value if key in {"methods", "allow"} else [value]
            if not isinstance(values, list) or not values:
                raise ValueError(f"{label} 的 {key} 应为非空数组")
            for item in values:
                if not isinstance(item, str) or not item.strip() or item != item.strip():
                    raise ValueError(f"{label} 的 {key} 需要非空且两端无空白的字符串")
                if key in {"scope", "allow"} and not _valid_pattern(item):
                    raise ValueError(f"{label} 的 {key} 需要仓库相对路径模式 {item!r}")
                if key in {"type", "guard", "methods", "method"}:
                    qualified = key == "guard" or (key == "type" and kind == "require_guard")
                    names = item.split(".") if qualified else [item]
                    if not all(name.isidentifier() for name in names):
                        raise ValueError(f"{label} 的 {key} 标识符无效 {item!r}")
                    if key == "guard" and len(names) > 2:
                        raise ValueError(f"{label} 守卫须为方法名或 类型名.方法名")
            if len(set(values)) != len(values):
                raise ValueError(f"{label} 的 {key} 有重复项")
        rid = rule["id"]
        if not re.fullmatch(r"[\w.-]+", rid) or rid.startswith("astra.") or rid in seen:
            raise ValueError(f"{label} 的 id 无效、保留或重复 {rid!r}")
        seen.add(rid)
    return {"rules": rules}


def load_policy(repo: Path) -> dict:
    try:
        text = (repo / "astra.toml").read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        text = ""
    return parse_policy(text)


def _receiver(symbol, call):
    """Use the parser's receiver hint, falling back to the enclosing type."""
    receiver = call.get("receiver") or ""
    if receiver in {"", "this"}:
        return symbol["owner"].rsplit(".", 1)[-1]
    return receiver.rsplit(".", 1)[-1]


def _guard_present(symbol, guard, first):
    receiver, _, name = guard.rpartition(".")
    calls = [symbol.get("first_call")] if first else symbol["calls"]
    return any(call and not call.get("conditional") and call["name"] == name and
               (_receiver(symbol, call) == (receiver or symbol["owner"].rsplit(".", 1)[-1]))
               for call in calls)


def _violations(files, rule):
    kind, target = rule["kind"], rule["type"]
    wildcard = rule.get("methods") == ["*"]
    found = set()
    for path, analysis in sorted(files.items()):
        if analysis["error"] or not _matches(path, rule.get("scope", "**")):
            continue
        if kind == "restrict_call" and any(_matches(path, p) for p in rule["allow"]):
            continue
        for sym in analysis["symbols"]:
            if kind == "forbid_type":
                if target in sym["refs"]:
                    yield path, sym["line"], f"此处禁止引用标识符 {target}"
            elif kind == "restrict_call":
                for call in sym["calls"]:
                    if call["name"] == rule["method"] and _receiver(sym, call) == target:
                        yield path, call["line"], f"此模块未经授权调用 {target}.{call['name']}"
            elif kind == "require_guard":
                owner = sym["owner"]
                if sym["kind"] != "method" or target not in (owner, owner.rsplit(".", 1)[-1]):
                    continue
                name = sym["name"]
                if wildcard and not sym["public"]:
                    continue
                if not wildcard and name not in rule["methods"]:
                    continue
                found.add("*" if wildcard else name)
                first = rule.get("first", False)
                if not _guard_present(sym, rule["guard"], first):
                    reason = "首条语句须直接调用守卫" if first else "未找到守卫调用"
                    yield path, sym["line"], f"{owner}.{name} {reason} {rule['guard']}"
    if kind == "require_guard":
        for name in rule["methods"]:
            if name not in found:
                entry = f"{target} 的公开方法" if wildcard else f"入口 {target}.{name}"
                yield "astra.toml", 1, f"指定范围内未找到{entry}，无法验证守卫"


def check(files: dict, policy: dict) -> list[dict]:
    """Return blocking findings. A syntactic guard match says nothing about reachability."""
    findings = []
    rules = policy.get("rules", [])
    if not rules:
        findings.append(dict(rule="astra.no_rules", path="astra.toml", line=1,
                             message="未配置规则，无法验证架构或业务约束"))
    for path, analysis in sorted(files.items()):
        if analysis["error"]:
            findings.append(dict(rule="astra.parse_error", path=path, line=1,
                                 message="C# 解析不完整，无法验证此文件"))
    for rule in rules:
        for path, line, reason in _violations(files, rule):
            message = f"{reason}。{rule['message']}" if "message" in rule else reason
            findings.append(dict(rule=rule["id"], path=path, line=line, message=message))
    return findings
