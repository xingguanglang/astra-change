"""Read local VSTest TRX data without loading test assemblies or adapters."""
from collections import defaultdict
from pathlib import Path
import re
import xml.etree.ElementTree as ET


_MAX_FILE = 32 * 1024 * 1024
_MAX_TOTAL = 128 * 1024 * 1024
_TIMESPAN = re.compile(r"(?:(\d{1,8})\.)?(\d{1,2}):(\d{2}):(\d{2})(?:\.(\d{1,7}))?", re.ASCII)


class _Tree(ET.TreeBuilder):
    depth = nodes = 0

    def doctype(self, name, pubid, system):
        # Reject at the XML parser level, including UTF-16 declarations.
        raise ValueError("TRX 禁止 DTD 和自定义实体。")

    def start(self, tag, attrs):
        self.depth += 1
        self.nodes += 1
        if self.depth > 64 or self.nodes > 250_000:
            raise ValueError("TRX 嵌套过深或节点过多。")
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)


def _ticks(value):
    """TimeSpan constant format, in 100 ns ticks. Do not round individual cases."""
    match = _TIMESPAN.fullmatch(value)
    if match:
        d, h, m, s = (int(x or 0) for x in match.groups()[:4])
        fraction = int((match[5] or "").ljust(7, "0"))
        ticks = ((d * 24 + h) * 3600 + m * 60 + s) * 10_000_000 + fraction
        if h < 24 and m < 60 and s < 60 and ticks <= 2**63 - 1:
            return ticks
    raise ValueError("TRX 的 duration 不是有效的非负 TimeSpan。")


def _method(method):
    owner = method.get("className", "").split(",", 1)[0].strip().replace("+", ".")
    name, sep, args = method.get("name", "").strip().partition("(")
    if sep and not args.endswith(")"):
        return None
    name = name.strip()
    full = owner + "." + name
    if len(full) <= 1024 and name.isidentifier() and all(p.isidentifier() for p in owner.split(".")):
        return full
    return None


def _run(raw):
    try:
        root = ET.fromstring(raw, parser=ET.XMLParser(target=_Tree()))
    except (ET.ParseError, LookupError, ValueError) as exc:
        raise ValueError(f"无法解析 TRX。{exc}") from exc
    ns, _, tag = root.tag.rpartition("}")
    ns = ns + "}" if ns else ""
    if tag != "TestRun":
        raise ValueError("TRX 的根元素必须为 TestRun。")
    definitions = root.findall(ns + "TestDefinitions")
    results = root.findall(ns + "Results")
    if len(definitions) > 1 or len(results) > 1:
        raise ValueError("TRX 的 TestDefinitions 或 Results 重复。")
    if not definitions or not results:
        return {}

    names = {}
    for unit in definitions[0].iterfind(ns + "UnitTest"):
        key = unit.get("id", "").strip().lower()
        methods = unit.findall(ns + "TestMethod")
        if key:
            names[key] = _method(methods[0]) if key not in names and len(methods) == 1 else None

    totals = defaultdict(int)
    missing = set()
    for row in results[0].iter(ns + "UnitTestResult"):
        # Data-driven parent results already summarize their nested rows.
        if row.find(ns + "InnerResults/" + ns + "UnitTestResult") is not None:
            continue
        if row.get("outcome") not in {"Passed", "Failed", "Timeout"}:
            continue
        name = names.get(row.get("testId", "").strip().lower())
        if name is None:
            continue
        if "duration" not in row.attrib:
            missing.add(name)  # A partial sum would underestimate this run.
        else:
            totals[name] += _ticks(row.attrib["duration"])
    return {name: ticks for name, ticks in totals.items() if name not in missing}


def from_trx(paths: list[Path]) -> dict[str, int]:
    """Median per-run method totals, rounded once to nearest ms (ties up, min 1)."""
    if not paths or len(paths) > 256:
        raise ValueError("请提供 1 至 256 份 TRX 文件。")
    samples = defaultdict(list)
    remaining = _MAX_TOTAL
    for path in paths:
        if path.is_symlink() or path.is_junction() or not path.is_file():
            raise ValueError("TRX 必须是普通文件。")
        limit = min(remaining, _MAX_FILE)
        with path.open("rb") as stream:
            raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("TRX 大小超限，单份最多 32 MiB，合计最多 128 MiB。")
        remaining -= len(raw)
        for name, ticks in _run(raw).items():
            samples[name].append(ticks)

    result = {}
    for name, times in sorted(samples.items()):
        times.sort()
        n = len(times)
        twice_median = times[(n - 1) // 2] + times[n // 2]
        result[name] = max(1, (twice_median + 10_000) // 20_000)
    return result
