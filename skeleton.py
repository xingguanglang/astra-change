"""C# navigation views. Rank with the full text, then expose only budgeted evidence."""
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from math import log

from retrieval import bm25, terms

TYPES = {"class_declaration", "record_declaration", "struct_declaration",
         "interface_declaration", "enum_declaration"}
MEMBERS = {"method_declaration", "constructor_declaration", "destructor_declaration",
           "indexer_declaration", "property_declaration", "field_declaration",
           "event_field_declaration", "event_declaration", "enum_member_declaration",
           "delegate_declaration", "operator_declaration", "conversion_operator_declaration"}
NAMESPACES = {"file_scoped_namespace_declaration", "namespace_declaration"}


@dataclass(frozen=True)
class Symbol:
    first: int
    last: int
    start: int
    end: int
    key: str
    label: str
    is_type: bool

    def describe(self):
        return f"L{self.first}-{self.last} {self.key} {self.label}\n"


def _header(node, raw):
    """A navigation label, never a claim about runtime behavior."""
    field = node.child_by_field_name
    if node.type in {"field_declaration", "event_field_declaration"}:
        decl = next((c for c in node.named_children if c.type == "variable_declaration"), None)
        if decl:
            names = [v.child_by_field_name("name") for v in decl.named_children
                     if v.type == "variable_declarator"]
            if names and all(names):
                prefix = raw[node.start_byte:names[0].start_byte].decode()
                return prefix + ", ".join(n.text.decode() for n in names) + ";"
    if node.type == "enum_member_declaration":
        return field("name").text.decode()
    accessors = field("accessors")
    body = field("body") or accessors or field("value")
    if not body:
        return node.text.decode()
    prefix = raw[node.start_byte:body.start_byte].decode().strip()
    if accessors:
        labels = []
        for acc in accessors.named_children:
            if acc.type == "accessor_declaration":
                part = acc.child_by_field_name("body")
                stop = part.start_byte if part else acc.end_byte
                labels.append(raw[acc.start_byte:stop].decode().strip().rstrip(";") + ";")
        return prefix + " { " + " ".join(labels) + " }"
    return prefix + " { … }"


def parse(path, text):
    try:
        from tree_sitter import Language, Parser
        import tree_sitter_c_sharp
    except ImportError as exc:
        raise ValueError("请先运行 python -m pip install -r requirements-context.txt") from exc
    raw = text.encode("utf-8")
    tree = Parser(Language(tree_sitter_c_sharp.language())).parse(raw)
    if tree.root_node.has_error:
        return [], True
    stamp = sha256(path.encode() + b"\0" + raw).hexdigest()[:12]
    result = []

    def visit(node, parent):
        kind = node.type
        if kind in TYPES or kind in MEMBERS:
            caption = " ".join(_header(node, raw).split())
            label = f"{parent} | {caption}" if parent else caption
            result.append(Symbol(node.start_point.row + 1, node.end_point.row + 1,
                                 node.start_byte, node.end_byte,
                                 f"S{stamp}-{node.start_byte}", label, kind in TYPES))
            if kind in MEMBERS:
                return
        if kind in NAMESPACES or kind in TYPES:
            name = node.child_by_field_name("name")
            if name:
                parent = (parent + "." if parent else "") + name.text.decode()
        if (kind in TYPES or kind in NAMESPACES or kind.startswith("preproc_")
                or kind in {"compilation_unit", "declaration_list", "enum_member_declaration_list"}):
            for child in node.named_children:
                visit(child, parent)

    visit(tree.root_node, "")
    return result, False


def expand(path, text, key):
    symbols, error = parse(path, text)
    if error:
        raise ValueError("C# 解析不完整，请直接检查原文件。")
    for symbol in symbols:
        if symbol.key == key:
            return text.encode()[symbol.start:symbol.end].decode()
    raise ValueError("找不到该标识或文件内容已变化，请重新生成骨架。")


class Packet:
    """Budget is the number of Unicode characters, including headers and newlines."""
    def __init__(self, budget):
        self.budget = budget
        self.parts = []
        self.size = 0
        self.current = None
        self.lines = set()
        self.omitted = 0
        self.errors = []

    @property
    def text(self):
        return "".join(self.parts)

    def add(self, path, block, cap):
        title = "" if path == self.current else f"# {path}\n"
        if self.size + len(title) + len(block) > min(cap, self.budget):
            return False
        self.parts.extend((title, block))
        self.size += len(title) + len(block)
        self.current = path
        return True

    def excerpt(self, path, lines, lo, hi, cap):
        # The intervals are inclusive and zero-based internally.
        block = f"[L{lo+1}-{hi+1}]\n" + "\n".join(lines[lo:hi+1]) + "\n"
        if not self.add(path, block, cap):
            return False
        self.lines.update((path, n+1) for n in range(lo, hi+1))
        return True


def _line_scores(files, query):
    keys = set(terms(query))
    hits, counts = {}, Counter()
    total = sum(map(len, files.values()))
    for path, lines in files.items():
        for i, line in enumerate(lines):
            found = keys.intersection(terms(line))
            if found:
                hits[path, i] = found
                counts.update(found)
    # Downweight isolated CJK characters relative to phrases and identifiers.
    weights = {k: (0.2 if len(k) == 1 and not k.isascii() else 1.0)
               * log(1 + (total + 1) / (n + 1)) for k, n in counts.items()}
    return {key: sum(weights[t] for t in sorted(found)) for key, found in hits.items()}


def _prefix(packet, files):
    for i, (path, lines) in enumerate(files.items()):
        cap = packet.budget * (i+1) // len(files)
        length = len(f"# {path}\n") + len("[L1-]\n")
        for j, line in enumerate(lines):
            length += len(line) + 1
            if length + len(str(j+1)) > cap - packet.size:
                if j:
                    packet.excerpt(path, lines, 0, j-1, cap)
                break
        else:
            if lines:
                packet.excerpt(path, lines, 0, len(lines)-1, cap)


def _evidence(packet, files, scores, members):
    # Identical anchors for both window and adaptive modes. The latter can
    # spend a little more for one complete member or zoom in on long members.
    for path, i in sorted(scores, key=scores.get, reverse=True):
        if packet.budget - packet.size < 10:
            return
        if (path, i+1) in packet.lines:
            continue
        lines = files[path]
        owner = members.get((path, i))
        if owner and owner.last - owner.first < 28:
            lo, hi = owner.first-1, owner.last-1
            if (sum(len(s) + 1 for s in lines[lo:hi+1]) <= packet.budget // 4
                    and not any((path, n+1) in packet.lines for n in range(lo, hi+1))
                    and packet.excerpt(path, lines, lo, hi, packet.budget)):
                continue
        for radius in (5, 2, 0):
            lo = hi = i
            while lo > max(0, i-radius) and (path, lo) not in packet.lines:
                lo -= 1
            while hi < min(len(lines)-1, i+radius) and (path, hi+2) not in packet.lines:
                hi += 1
            if packet.excerpt(path, lines, lo, hi, packet.budget):
                break


def make_context(sources, query, budget, mode="adaptive"):
    """Input files must be in retrieval order. No other files are accessed."""
    if budget < 1 or mode not in ("prefix", "windows", "adaptive", "skeleton"):
        raise ValueError("无效预算或展示模式。")
    packet = Packet(budget)
    files = {p: text.split("\n") for p, text in sources.items()}
    if mode == "prefix":
        _prefix(packet, files)
        return packet
    scores = _line_scores(files, query) if query else {}
    # A single huge generated line or embedded changelog may match every query
    # term. Never spend the outline budget on a hit we cannot show at all.
    if mode != "skeleton":
        scores = {(p, i): v for (p, i), v in scores.items()
                  if len(files[p][i]) + len(p) + 12 <= budget}
    members = {}
    if mode in ("skeleton", "adaptive"):
        cap = budget if mode == "skeleton" else budget // 4
        candidates = []
        for path, text in sources.items():
            symbols, error = parse(path, text)
            if error:
                packet.errors.append(path)
                packet.add(path, "! C# 解析不完整，无法提供可靠骨架。\n", cap)
                continue
            for sym in symbols:
                if not sym.is_type:
                    for i in range(sym.first-1, sym.last):
                        if (path, i) in scores:
                            members[path, i] = sym
                weight = max((scores.get((path, i), 0)
                              for i in range(sym.first-1, sym.last)), default=0)
                candidates.append((weight, path, sym))
        # A no-query file outline stays in declaration order.
        if query:
            candidates.sort(key=lambda x: (-x[0], x[2].is_type))
        count = 0
        for weight, path, sym in candidates:
            if mode == "adaptive" and scores and weight == 0:
                continue
            if packet.add(path, sym.describe(), cap):
                count += 1
        packet.omitted = len(candidates) - count
    if mode != "skeleton":
        _evidence(packet, files, scores, members)
    return packet


def source_path(repo, path):
    root = repo.resolve(strict=True)
    source = (root / path).resolve(strict=True)
    if not source.is_relative_to(root) or source.suffix != ".cs" or not source.is_file():
        raise ValueError("请选择仓库内的 C# 文件。")
    return source.relative_to(root).as_posix(), source.read_text(encoding="utf-8-sig")


def select(repo, query, k):
    """One local lexical pass, retaining source text only for the top results."""
    if not repo.is_dir() or not query.strip():
        raise ValueError("请提供项目目录和非空任务。")
    root = repo.resolve()
    folder = root / "Assets" / "Scripts"
    if not folder.is_dir() or not folder.resolve().is_relative_to(root):
        folder = root
    corpus = {}
    for base, dirs, names in folder.walk():
        dirs[:] = sorted(d for d in dirs if d not in {
            ".git", ".vs", "obj", "bin", "Library", "Temp", "node_modules", "Packages"
        } and not (base / d).is_symlink() and not (base / d).is_junction())
        for name in sorted(names):
            p = base / name
            if name.endswith(".cs") and not p.is_symlink():
                rel, text = source_path(root, p)
                corpus[rel] = Counter(terms(rel + "\n" + text))
    if not corpus:
        raise ValueError("没有找到 C# 文件。")
    return dict(source_path(root, x) for x in bm25(corpus, query)[:k])
