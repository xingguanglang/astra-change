"""Adapt separately recorded Coverlet JSON reports to Astra line observations.

CI must provide the trusted baseline hashes and supply one isolated run per test.
Native reports do not identify the test or commit. Never label a merged report
as a single test. This converter neither runs tests nor opens document paths.
"""
from collections import defaultdict
from pathlib import PurePosixPath, PureWindowsPath
import re


def _items(value, field):
    if not isinstance(value, dict) or any(not isinstance(k, str) or not k.strip() for k in value):
        raise ValueError(f"Coverlet 的{field}应为键名非空的 JSON 对象。")
    return value.items()


def _path(text):
    """Interpret local drive paths and POSIX paths independently of the host OS."""
    if not isinstance(text, str) or not text or text.startswith(("\\", "//")) or "\0" in text:
        raise ValueError("需要仓库相对路径、本机盘符路径或 POSIX 绝对路径。")
    name = text.replace("\\", "/")
    drive = re.match(r"^[A-Za-z]:/", name)
    if ".." in name.split("/") or ":" in name[2 if drive else 0:]:
        raise ValueError("Coverlet 路径不允许上级目录、盘符相对路径或 URI。")
    return PureWindowsPath(name) if drive else PurePosixPath(name)


def _relative(text, root):
    path = _path(text)
    if path.is_absolute():
        if root is None:
            raise ValueError("Coverlet 绝对路径需要明确指定 source_root。")
        if type(path) is not type(root) or not path.is_relative_to(root):
            raise ValueError("Coverlet 的源文件路径超出 source_root。")
        path = path.relative_to(root)
    if not path.parts:
        raise ValueError("Coverlet 源文件路径为空。")
    return path.as_posix()


def _hits(classes):
    for _, methods in _items(classes, "类"):
        for _, method in _items(methods, "方法"):
            if not isinstance(method, dict) or "Lines" not in method:
                raise ValueError("需要逐个测试独立采集的 Coverlet 原生 JSON，方法必须包含 Lines。")
            for number, count in _items(method["Lines"], "Lines"):
                if not re.fullmatch(r"[1-9][0-9]{0,9}", number) or int(number) > 2_147_483_647:
                    raise ValueError("Coverlet 行号必须是正整数。")
                if type(count) is not int or not 0 <= count <= 2_147_483_647:
                    raise ValueError("Coverlet 行命中次数必须是非负整数。")
                if count:
                    yield int(number)


def from_coverlet(hashes: dict[str, str], reports: dict[str, dict], *,
                  source_root: str = "") -> dict:
    """Convert one report per fully qualified test name without inferring provenance."""
    root = _path(source_root) if source_root != "" else None
    if root is not None and not root.is_absolute():
        raise ValueError("source_root 必须是报告采集时的绝对目录。")
    for name, digest in _items(hashes, "基线哈希"):
        if _relative(name, None) != name or not isinstance(digest, str) or not digest.strip():
            raise ValueError("基线哈希需使用规范仓库相对路径和非空摘要。")
    tests = {}
    for test, modules in _items(reports, "测试名称映射"):
        hits = defaultdict(set)
        for _, documents in _items(modules, "模块"):
            for filename, classes in _items(documents, "文档"):
                path = _relative(filename, root)
                for number in _hits(classes):
                    if path in hashes:
                        hits[path].add(number)
        tests[test] = {path: sorted(hits[path]) for path in sorted(hits)}
    return {"schema": 1, "hashes": hashes.copy(), "tests": tests}
