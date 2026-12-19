"""Offline installation checks. Never include host paths or raw exceptions."""
from importlib import metadata
import re
import shutil
import sys


_PINS = {"tree-sitter": "0.27.0", "tree-sitter-c-sharp": "0.25.0",
         "mcp": "1.30.0", "tiktoken": "0.14.0"}
_REQUIRED = ("python", "tree-sitter", "tree-sitter-c-sharp", "parser")
_OPTIONAL = ("git", "mcp", "tiktoken", "roslyn")


def _package(name):
    expected = _PINS[name]
    try:
        found = metadata.version(name)
    except metadata.PackageNotFoundError:
        return dict(status="missing", expected=expected)
    except Exception:
        return dict(status="error", expected=expected)
    # Never echo arbitrary metadata, including locally assigned build tags.
    if not isinstance(found, str) or not re.fullmatch(r"[0-9]{1,8}(?:\.[0-9]{1,8}){1,3}", found):
        return dict(status="mismatch", expected=expected)
    return dict(status="ok" if found == expected else "mismatch", version=found, expected=expected)


def _parse_sample():
    from .csharp import analyze
    parsed = analyze("Probe.cs", "class Probe { public int Value() => 1; }")
    return not parsed["error"] and any(
        s["kind"] == "method" and s["owner"] == "Probe" and s["name"] == "Value"
        for s in parsed["symbols"])


def _probe_roslyn():
    if sys.platform != "win32":
        return dict(status="unsupported")
    try:
        from .compiler import probe
        probe()
    except Exception:
        return dict(status="unavailable")
    return dict(status="ok")


def collect() -> dict:
    """Return JSON-safe checks. No checkout, package installation or token downloads."""
    py = sys.version_info[:3]
    checks = {"python": dict(status="ok" if py >= (3, 12) else "mismatch",
                             version=".".join(map(str, py)), expected=">=3.12")}
    for name in _PINS:
        checks[name] = _package(name)
    try:
        checks["parser"] = dict(status="ok" if _parse_sample() else "error")
    except Exception:
        checks["parser"] = dict(status="error")
    try:
        checks["git"] = dict(status="ok" if shutil.which("git") else "missing")
    except OSError:
        checks["git"] = dict(status="error")
    checks["roslyn"] = _probe_roslyn()
    return {"checks": {name: dict(required=name in _REQUIRED, **checks[name])
                       for name in _REQUIRED + _OPTIONAL}}


def success(data) -> bool:
    """Only the core parser and its runtime requirements determine the exit status."""
    return all(data["checks"][name]["status"] == "ok" for name in _REQUIRED)


_STATUS = {
    "ok": ("OK", "通过"), "missing": ("Missing", "未找到"),
    "error": ("Check failed", "检查失败"), "mismatch": ("Version mismatch", "版本不符"),
    "unavailable": ("Unavailable", "不可用"), "unsupported": ("Windows only", "仅限 Windows"),
}
_LABEL = {
    "python": ("Python", "Python"), "parser": ("C# sample parse", "C# 示例解析"),
    "git": ("Git command lookup", "Git 命令查找"),
    "roslyn": ("Roslyn 4.14 version probe", "Roslyn 4.14 版本探测"),
}


def render(data, lang="en") -> str:
    if lang not in ("en", "zh"):
        raise ValueError("Expected en or zh.")
    zh = lang == "zh"
    lines = ["Astra · 本机环境诊断" if zh else "Astra · Local environment"]
    for names, heading in ((_REQUIRED, ("Required", "必需")), (_OPTIONAL, ("Optional", "可选"))):
        lines.append("\n" + heading[zh])
        for name in names:
            row = data["checks"][name]
            label = _LABEL.get(name, (name, name))[zh]
            if "version" in row:
                label += " " + row["version"]
            if "expected" in row and row["status"] != "ok":
                prefix = "需要 " if zh else "expected "
                label += f" ({prefix}{row['expected']})"
            lines.append(f"  [{_STATUS[row['status']][zh]}] {label}")
    lines.append("\n" + ("MCP 和 tiktoken 仅检查安装版本。未下载词表。" if zh else
                         "MCP and tiktoken checks use package metadata only. No tokenizer downloads."))
    if success(data):
        lines.append("核心检查通过。" if zh else "Core checks passed.")
    else:
        lines.append("请使用 Python 3.12 或更高版本，并重新安装项目依赖。" if zh else
                     "Use Python 3.12 or later and reinstall the project dependencies.")
    return "\n".join(lines)
