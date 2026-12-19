"""Conservative call candidates, optional compiler evidence and change impact.

No reflection, Roslyn binding, generated code or dynamic dispatch is assumed.
Call edges explain which tests to try first, never which tests may be omitted.
"""
from collections import defaultdict, deque
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256


def qualified(s):
    return ".".join(filter(None, (s["owner"], s["name"])))


def short(s):
    return ".".join(qualified(s).split(".")[-2:])


def call_sites(rows):
    """Never compare a non-unique target or an ambiguous source span."""
    sites = {}
    for row in rows:
        key = (row["path"], row["start"], row["end"])
        sites[key] = row if key not in sites and row.get("target_id") else None
    return {k: row for k, row in sites.items() if row is not None}


def binding_shifts(hashes, sites, references=("left", "right"), current="combined"):
    """Compare only identical caller files and exact spans in normalized UTF-8.

    If one side already binds to the same target, this is not an interaction.
    Declaration positions may move without changing a method's identity.
    """
    rows, compared = [], 0
    for key, now in sorted(sites[current].items()):
        path = now["path"]
        peers = [side for side in references if hashes[side].get(path) == hashes[current][path]]
        if not peers or any(key not in sites[side] for side in peers):
            continue
        previous = {side: sites[side][key]["target_id"] for side in peers}
        compared += 1
        if now["target_id"] in previous.values():
            continue
        was = " / ".join(f"{side} {target}" for side, target in previous.items())
        stage = "合并后" if current == "combined" else "工作区中"
        rows.append(dict(rule="astra.binding_shift", path=path, line=now["line"],
                         start=key[1], end=key[2], previous=previous, target=now["target_id"],
                         message=f"调用源码相同，{stage}绑定的本地声明改变。{was} → {now['target_id']}"))
    return rows, compared


class Graph:
    def __init__(self, snapshot, binding=None, *, extensions=False):
        if extensions and binding is not None:
            raise ValueError("扩展方法候选与 Roslyn 绑定不能同时启用。")
        self.extension_edges = set()
        self.typed_edges = set()
        self.sites = {}
        self.compiler = None
        if binding is not None:
            if binding["errors"]:
                details = " | ".join(str(d) for d in binding["diagnostics"][:3])
                raise ValueError(f"Roslyn 报告 {binding['errors']} 个编译错误，未启用语义绑定。{details}")
            # Never let compiler facts from one snapshot contaminate a cached AST.
            snapshot = replace(snapshot, files=deepcopy(snapshot.files), reusable=False)
            self.sites = call_sites(binding["bindings"])
            self.compiler = dict(local=len(binding["bindings"]), matched=0,
                                 external=binding["external"], unbound=binding["unbound"])
        self.snap = snapshot
        self.nodes = {}
        self.outgoing = defaultdict(dict)
        self.incoming = defaultdict(dict)
        self.unbound = 0
        self.ambiguous = 0
        self._bytes = {}
        targets = defaultdict(list)
        variadic = defaultdict(list)
        declarations = defaultdict(list)
        extension_methods = defaultdict(list)
        properties = defaultdict(list)
        bound = defaultdict(list)
        if binding is not None:
            for row in binding["bindings"]:
                bound[row["path"], row["start"], row["end"]].append(row)
        for path, file in snapshot.files.items():
            self._bytes[path] = snapshot.sources[path].encode()
            for i, sym in enumerate(file["symbols"]):
                key = sha256(f"{path}\0{snapshot.hashes[path]}\0{i}".encode()).hexdigest()[:16]
                self.nodes[key] = dict(sym, path=path, key=key)
                if extensions and sym.get("property_type"):
                    properties[sym["owner"].split(".")[-1], sym["name"]].append(sym["property_type"])
                if extensions and sym.get("extension_type"):
                    extension_methods[sym["extension_type"], sym["name"]].append(key)
                if sym["kind"] in {"method", "constructor"}:
                    declarations[path, sym["start_byte"]].append(key)
                    owner = sym["owner"].split(".")[-1]
                    low = sym.get("min_arity", sym["arity"])
                    if sym.get("variadic"):
                        variadic[owner, sym["name"]].append((low, key))
                    else:
                        for arity in range(low, sym["arity"] + 1):
                            targets[owner, sym["name"], arity].append(key)
        for key, sym in self.nodes.items():
            for call in sym["calls"]:
                if bound and sym["kind"] != "import":
                    site = (sym["path"], call["start"], call["end"])
                    candidates = [r for r in bound.get(site, ())
                                  if call["name"] in (r["name"], ".ctor")]
                    if len(candidates) == 1:
                        row = candidates[0]
                        matches = declarations.get((row["target_path"], row["target_start"]), ())
                        if len(matches) == 1:
                            target = matches[0]
                            resolved = self.nodes[target]
                            first = sym.get("first_call")
                            if first == call:
                                # JSON cache decoding does not preserve object identity.
                                first.update(receiver=resolved["owner"], name=resolved["name"])
                            call.update(receiver=resolved["owner"], name=resolved["name"])
                            self.outgoing[key].setdefault(target, call["line"])
                            self.incoming[target].setdefault(key, call["line"])
                            self.typed_edges.add((key, target))
                            self.compiler["matched"] += 1
                            continue
                owner = call["receiver"] or sym["owner"]
                pair = (owner.split(".")[-1], call["name"])
                choices = list(targets.get((*pair, call["arity"]), ()))
                choices.extend(k for low, k in variadic.get(pair, ()) if call["arity"] >= low)
                if not call["receiver"]:
                    choices = [x for x in choices if self.nodes[x]["owner"] == owner]
                if extensions and not choices and sym["kind"] != "import":
                    # Candidates are supplementary graph edges only. Never rewrite
                    # a syntactic receiver or use this evidence to accept a guard.
                    typ = call["receiver"] if call.get("typed_receiver") else ""
                    if prop_owner := call.get("static_property_owner"):
                        found = properties.get((prop_owner, call["receiver"]), ())
                        if len(found) == 1:
                            typ = found[0]
                    nargs = call["arity"] + 1  # compiler supplies the 'this' argument
                    for target in extension_methods.get((typ, call["name"]), ()):
                        callee = self.nodes[target]
                        if (callee["min_arity"] <= nargs and
                                (callee["variadic"] or nargs <= callee["arity"])):
                            choices.append(target)
                            self.extension_edges.add((key, target))
                if not choices:
                    self.unbound += 1
                if len(choices) > 1:
                    self.ambiguous += 1
                for target in choices:
                    self.outgoing[key].setdefault(target, call["line"])
                    self.incoming[target].setdefault(key, call["line"])

    def body(self, key):
        s = self.nodes[key]
        if s["kind"] == "type":
            return s["signature"]
        if "start_byte" in s:
            return self._bytes[s["path"]][s["start_byte"]:s["end_byte"]].decode()
        return "\n".join(self.snap.sources[s["path"]].split("\n")[s["line"]-1:s["end"]])

    def stats(self):
        return dict(**self.snap.stats(), edges=sum(map(len, self.outgoing.values())),
                    compiler=self.compiler, compiler_edges=len(self.typed_edges),
                    extension_edges=len(self.extension_edges),
                    ambiguous_calls=self.ambiguous, unbound_calls=self.unbound,
                    test_methods=sum(s["test"] for s in self.nodes.values()))

    def walk_back(self, keys):
        """One shortest witness per reachable caller, cycle safe."""
        seen = dict.fromkeys(keys)
        queue = deque(seen)
        while queue:
            key = queue.popleft()
            for caller in self.incoming.get(key, {}):
                if caller not in seen:
                    seen[caller] = key
                    queue.append(caller)
        return seen

    def tests(self, keys):
        seen = self.walk_back(keys)
        items = []
        for key in seen:
            sym = self.nodes[key]
            if not sym["test"]:
                continue
            chain = []
            indirect = False
            while key is not None:
                chain.append(qualified(self.nodes[key]))
                indirect |= (key, seen[key]) in self.extension_edges
                key = seen[key]
            items.append(dict(path=sym["path"], line=sym["line"], name=qualified(sym),
                              signature=sym["signature"],
                              chain=chain[::-1]))
            if indirect:
                items[-1]["extension_candidate"] = True
        return sorted(items, key=lambda t: (len(t["chain"]), t["name"], t["line"])), len(seen)


def _api_key(s):
    return (s["kind"], qualified(s), s["signature"],
            tuple(sorted(s.get("signature_aliases", {}).items())))


def _test_key(test):
    return test["path"], test["name"], test["signature"]


def public_losses(before, after):
    """Conservative review gate, not a binary compatibility checker."""
    current = {_api_key(s) for s in after.nodes.values() if s["public"]}
    return [dict(rule="astra.public_api", path=s["path"], line=s["line"],
                 message=f"基线公开声明消失或变化，需复核兼容性。{qualified(s)} · {s['signature']}",
                 from_base=True)
            for s in before.nodes.values() if s["public"] and not s["test"]
            and _api_key(s) not in current]


def lost_tests(before, after):
    """Report disappearing tests or newly ignored tests, even if the method remains."""
    from .prioritize import _disabled, _identity

    def tests(graph):
        cases = [s for s in graph.nodes.values() if s["test"]]
        skipped = _disabled(graph, {_identity(s) for s in cases})
        active, disabled = defaultdict(dict), defaultdict(dict)
        for s in cases:
            group = disabled if _identity(s) in skipped else active
            group[_api_key(s)][s["path"]] = s
        return active, disabled

    original, ignored = tests(before)
    current, disabled = tests(after)
    findings = []
    for key, methods in original.items():
        # Match surviving paths first. An unrelated twin in another project
        # must not hide the disabled test, and a file move consumes one match.
        moved = len(current[key].keys() - methods.keys())
        moved_disabled = len(disabled[key].keys() - methods.keys() - ignored[key].keys())
        for path, s in methods.items():
            if path in current[key]:
                continue
            if path not in disabled[key] and moved:
                moved -= 1
                continue
            if path in disabled[key] or moved_disabled:
                if path not in disabled[key]:
                    moved_disabled -= 1
                reason = "基线测试已禁用，需复核测试方法及所属类型的跳过设置。"
            else:
                reason = "基线测试已删除、改签名或移除测试特性，需复核。"
            findings.append(dict(rule="astra.missing_test", path=path, line=s["line"],
                                 message=f"{reason}{qualified(s)} · {s['signature']}", from_base=True))
    return findings


def _changed_nodes(before, after, files):
    # Pair identical declaration signatures before comparing implementations.
    # Two overloads with different signatures must not mask each other.
    previous = defaultdict(deque)
    for k, s in before.nodes.items():
        if s["path"] in files:
            previous[s["path"], _api_key(s)].append(k)
    for k, s in after.nodes.items():
        if s["path"] not in files:
            continue
        matches = previous[s["path"], _api_key(s)]
        if not matches:
            yield "added", None, k
            continue
        old = matches.popleft()
        if before.body(old) != after.body(k) or before.nodes[old]["attributes"] != s["attributes"]:
            yield "modified", old, k
    for keys in previous.values():
        for old in keys:
            yield "removed", old, None


def impact(before, after):
    """Union old and new callers; keep only tests that still exist."""
    a, b = before.snap.hashes, after.snap.hashes
    files = {p for p in a.keys() | b.keys() if a.get(p) != b.get(p)}
    changes, base_keys, new_keys, reasons = [], [], [], []
    for state, old, new in _changed_nodes(before, after, files):
        if old:
            base_keys.append(old)
        if new:
            new_keys.append(new)
        s = after.nodes[new] if new else before.nodes[old]
        changes.append(dict(state=state, path=s["path"], line=s["line"], name=qualified(s),
                            signature=s["signature"]))
    current = {(_api_key(s), s["path"]): k for k, s in after.nodes.items()}
    old_callers = before.walk_back(base_keys)
    # Project the old closure into the new tree; a removed call may have no new edge.
    present = {current.get((_api_key(before.nodes[k]), before.nodes[k]["path"])) for k in old_callers}
    seen = after.walk_back(new_keys)
    # A newly added test is also a change. Prefer the chain that explains
    # which production change it exercises instead of the zero-hop self path.
    tests, _ = after.tests([k for k in new_keys if not after.nodes[k]["test"]])
    live_tests = {_test_key(t) for t in tests}
    for test in after.tests(new_keys)[0]:
        identity = _test_key(test)
        if identity not in live_tests:
            tests.append(test)
            live_tests.add(identity)
    old_tests, _ = before.tests(base_keys)
    positions = {(s["path"], qualified(s), s["signature"]): s["line"]
                 for s in after.nodes.values() if s["test"]}
    for test in old_tests:
        identity = _test_key(test)
        if identity in positions and identity not in live_tests:
            tests.append(dict(test, line=positions[identity], from_base=True))
            live_tests.add(identity)
    if files - {c["path"] for c in changes}:
        reasons.append("存在无法映射到具体声明的文件变化，需检查导入、条件编译或配置。")
    if any(f["error"] for g in (before, after) for f in g.snap.files.values()):
        reasons.append("基线或当前代码存在解析失败，影响范围不完整。")
    if files and not tests:
        reasons.append("静态调用链没有找到对应测试，需执行全量测试并补充覆盖。")
    if files:
        reasons.append("测试仅供优先执行。动态分派、外部调用、配置和反射可能未覆盖，合并前仍需全量验证。")
    return dict(files=sorted(files), changes=changes, tests=tests, reasons=reasons,
                affected=len(set(seen) | (present - {None})))
