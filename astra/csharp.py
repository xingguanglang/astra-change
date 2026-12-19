"""File-local C# syntax facts. Receivers are hints, not compiler bindings."""
import re
from collections import defaultdict
from itertools import product

from tree_sitter import Language, Parser
import tree_sitter_c_sharp

from skeleton import MEMBERS, NAMESPACES, TYPES, _header


LANGUAGE = Language(tree_sitter_c_sharp.language())
TESTS = {"Test", "TestCase", "TestCaseSource", "UnityTest", "Fact", "Theory",
         "TestMethod", "DataTestMethod"}
FIELDS = {"field_declaration", "event_field_declaration"}
COMMENTS = {"comment", "documentation_comment"}
CONDITIONAL = re.compile(rb"(?m)^[ \t]*#[ \t]*(if|elif|else|endif)\b[^\n]*")
MAX_CONDITIONS = 4  # At most 16 syntax trees for alternative forms.


def _text(node):
    return node.text.decode() if node else ""


def _simple(node):
    """Last identifier of a qualified, generic or nullable name."""
    if not node:
        return ""
    if node.type == "generic_name":
        return _simple(node.named_children[0])
    if node.type in {"qualified_name", "alias_qualified_name", "member_access_expression",
                     "member_binding_expression"}:
        return _simple(node.child_by_field_name("name"))
    if node.type in {"nullable_type", "ref_type", "object_creation_expression", "cast_expression"}:
        return _simple(node.child_by_field_name("type"))
    if node.type in {"postfix_unary_expression", "parenthesized_expression"}:
        return _simple(node.named_children[0])
    return _text(node).lstrip("@") if node.type in {"identifier", "predefined_type", "this", "base"} else ""


def _docs(node, raw):
    pieces = []
    prev = node.prev_named_sibling
    while prev and prev.type in COMMENTS:
        start = prev.start_byte
        if raw[raw.rfind(b"\n", 0, start)+1:start].strip():
            break  # A trailing comment on the previous member.
        gap = raw[start:node.start_byte].removeprefix(prev.text.rstrip())
        if gap.strip() or gap.count(b"\n") > 1:
            break
        pieces.append(_text(prev).strip())
        node, prev = prev, prev.prev_named_sibling
    return "\n".join(reversed(pieces))


def _param_list(node):
    params = node.child_by_field_name("parameters")
    if params is None and node.type in TYPES:
        params = next((c for c in node.named_children if c.type == "parameter_list"), None)
    return params


def _params(node):
    params = _param_list(node)
    if params:
        for p in params.named_children:
            if p.type == "parameter":
                yield _simple(p.child_by_field_name("name")), _simple(p.child_by_field_name("type"))
        # The grammar puts the trailing 'params T[] xs' directly on the list.
        if params.child_by_field_name("name"):
            yield _simple(params.child_by_field_name("name")), ""


def _arity(node, count):
    params = _param_list(node)
    if not params:
        return count, False
    variadic = any(c.type == "params" for c in params.children)
    optional = sum(any(c.type == "=" for c in p.children)
                   or any(_simple(a.child_by_field_name("name")) in {"Optional", "OptionalAttribute"}
                          for group in p.named_children if group.type == "attribute_list"
                          for a in group.named_children if a.type == "attribute")
                   for p in params.named_children if p.type == "parameter")
    return count - optional - int(variadic), variadic


def _signature_aliases(node, aliases):
    """Inspect types only. Exclude identifiers in default values and implementations."""
    if not aliases:
        return {}
    pending = [node.child_by_field_name(k) for k in ("type", "returns")]
    pending.extend(c for c in node.named_children if c.type in {
        "base_list", "type_parameter_constraints_clause", "explicit_interface_specifier"})
    for parent in (node, _param_list(node)):
        if parent:
            pending.extend(c.child_by_field_name("type") for c in parent.named_children
                           if c.type in {"parameter", "variable_declaration"})
    if params := _param_list(node):
        pending.append(params.child_by_field_name("type"))  # Trailing params array.
    found = {}
    while pending:
        c = pending.pop()
        if c:
            if c.type == "identifier" and (key := _simple(c)) in aliases:
                found[key] = _text(aliases[key])
            pending.extend(c.named_children)
    return found


def _variables(decl):
    typ = _simple(decl.child_by_field_name("type"))
    for var in decl.named_children:
        if var.type == "variable_declarator":
            yield var, _simple(var.child_by_field_name("name")), typ


def _declarations(node, owner="", implicit=False, aliases=None, statics=()):
    """List types and immediate members without indexing method-local functions."""
    aliases = dict(aliases or {})
    for directive in node.named_children:
        if directive.type != "using_directive":
            continue
        if name := directive.child_by_field_name("name"):
            aliases[_simple(name)] = directive.named_children[-1]
        elif any(c.type == "static" for c in directive.children):
            statics = (*statics, directive)
    for c in node.named_children:
        if c.type in NAMESPACES | TYPES:
            if c.type in TYPES:
                yield c, owner, implicit, aliases, statics
            name = _text(c.child_by_field_name("name")).lstrip("@")
            yield from _declarations(c, ".".join(filter(None, (owner, name))),
                                     c.type in {"interface_declaration", "enum_declaration"}, aliases, statics)
        elif c.type in MEMBERS or c.type == "global_statement" or (
                c.type == "using_directive" and (c in statics or c.child_by_field_name("name"))):
            yield c, owner, implicit, aliases, statics
        elif c.type in {"declaration_list", "enum_member_declaration_list"}:
            yield from _declarations(c, owner, implicit, aliases, statics)


def _fields(declarations):
    """Visit fields first so later declarations and same-file partials resolve."""
    table = defaultdict(dict)
    for n, owner, _, aliases, _ in declarations:
        if n.type in FIELDS:
            decl = next(c for c in n.named_children if c.type == "variable_declaration")
            for _, name, typ in _variables(decl):
                table[owner][name] = _simple(aliases.get(typ)) or typ
        elif n.type in {"event_declaration", "property_declaration"}:
            table[owner][_simple(n.child_by_field_name("name"))] = _simple(n.child_by_field_name("type"))
        elif n.type in TYPES:
            full = ".".join(filter(None, (owner, _simple(n.child_by_field_name("name")))))
            table[full].update(_params(n))
    return table


def _receiver(expr, env, fields):
    if not expr or expr.type == "this":
        return ""
    if expr.type in {"postfix_unary_expression", "parenthesized_expression"}:
        return _receiver(expr.named_children[0], env, fields)
    name = _simple(expr)
    if expr.type == "identifier":
        return env.get(name, fields.get(name)) or name
    if expr.type == "member_access_expression":
        root = expr.child_by_field_name("expression")
        if root and root.type == "this":
            return fields.get(name) or name
    # Don't invent a binding for a chain like GetService().Grant().
    return name or "?"


def _call(node, env, fields):
    start, end = node.start_byte, node.end_byte
    fn = node.child_by_field_name("function")
    args = node.child_by_field_name("arguments")
    receiver = ""
    if node.type == "implicit_object_creation_expression":
        receiver, name = "?", ".ctor"
    elif node.type == "object_creation_expression":
        receiver = name = _simple(node.child_by_field_name("type"))
    elif fn:
        name = _simple(fn)
        if fn.type == "identifier" and fn.text == b"nameof":
            return None
        if fn.type == "member_access_expression":
            receiver = _receiver(fn.child_by_field_name("expression"), env, fields)
        elif fn.type == "member_binding_expression":
            parent = node.parent
            while parent and parent.child_by_field_name("condition") == node:
                node, parent = parent, parent.parent
            receiver = _receiver(parent.child_by_field_name("condition"), env, fields) if parent else "?"
    else:
        return None
    if name:
        count = sum(c.type == "argument" for c in args.named_children) if args else 0
        line = (fn.child_by_field_name("name") or fn) if fn else node
        call = dict(name=name, receiver=receiver, line=line.start_point.row+1, arity=count,
                    start=start, end=end)
        if fn and fn.type == "member_access_expression":
            expr = fn.child_by_field_name("expression")
            if expr and expr.type == "member_access_expression":
                root = expr.child_by_field_name("expression")
                owner = _simple(root)
                if root and root.type == "identifier" and owner not in env and owner not in fields:
                    call["static_property_owner"] = owner
            elif expr and expr.type == "identifier":
                simple = _simple(expr)
                if env.get(simple, fields.get(simple)):
                    call["typed_receiver"] = True
        return call


def _first_invocation(method, original):
    """Only a direct call statement, never a call found deeper in the first statement."""
    if method.type != "method_declaration":
        return None
    body = method.child_by_field_name("body")
    if not body or body.type != "block":
        return None
    statement = next((s for s in body.named_children if s.type not in COMMENTS), None)
    if not statement or statement.type != "expression_statement":
        return None
    if CONDITIONAL.search(original, body.start_byte, statement.end_byte):
        return None
    expr = next((s for s in statement.named_children if s.type not in COMMENTS), None)
    if expr and expr.type == "invocation_expression":
        fn = expr.child_by_field_name("function")
        if fn and fn.type in {"identifier", "generic_name", "member_access_expression"}:
            return expr
    return None


def _facts(root, fields, locals_, variable, first, bare):
    """Track simple local bindings in lexical order, scoped to their block."""
    refs, calls = set(), []
    first_call = None
    stack = [(root, locals_)]
    skip = root.child_by_field_name("body") if root.type in TYPES else None
    while stack:
        node, env = stack.pop()
        kind = node.type
        if node == skip or kind in COMMENTS or kind.startswith("preproc_"):
            continue
        if kind == "identifier":
            refs.add(_simple(node))
            continue
        if kind in {"block", "for_statement", "using_statement", "foreach_statement",
                    "local_function_statement", "lambda_expression", "catch_clause",
                    "query_expression", "if_statement", "switch_section"}:
            env = env.copy()
            env.update(_params(node))
            if kind == "foreach_statement":
                env[_simple(node.child_by_field_name("left"))] = _simple(node.child_by_field_name("type"))
        if kind in {"declaration_pattern", "declaration_expression", "from_clause", "catch_declaration"}:
            env[_simple(node.child_by_field_name("name"))] = _simple(node.child_by_field_name("type"))
        if kind == "variable_declarator":
            if variable is not None and node.parent == variable.parent and node != variable:
                continue
            if node.parent.child_by_field_name("type") and node.parent.parent.type not in FIELDS:
                name = _simple(node.child_by_field_name("name"))
                typ = _simple(node.parent.child_by_field_name("type"))
                value = node.named_children[-1]
                if not typ and value.type in {"object_creation_expression", "cast_expression", "identifier"}:
                    typ = _receiver(value, env, fields)
                env[name] = typ
        if kind in {"invocation_expression", "object_creation_expression", "implicit_object_creation_expression"}:
            call = _call(node, env, fields)
            if call:
                calls.append(call)
                fn = node.child_by_field_name("function")
                if fn and fn.type in {"identifier", "generic_name"}:
                    bare.append(call)
                if node == first:
                    first_call = call
        stack.extend((child, env) for child in reversed(node.named_children))
    return calls, refs, first_call


def _names(node):
    if node.type == "global_statement":
        yield "<top-level>", None
        return
    if node.type == "using_directive":
        yield _simple(node.child_by_field_name("name") or node.named_children[-1]), None
        return
    if node.type in FIELDS:
        decl = next(c for c in node.named_children if c.type == "variable_declaration")
        for var, name, _ in _variables(decl):
            yield name, var
        return
    name = _simple(node.child_by_field_name("name"))
    if node.type == "destructor_declaration":
        name = "~" + name
    elif node.type == "indexer_declaration":
        name = "this"
    elif node.type == "operator_declaration":
        name = "operator " + _text(node.children_by_field_name("operator")[-1])
    elif node.type == "conversion_operator_declaration":
        name = "operator " + _text(node.child_by_field_name("type"))
    yield name, None


def _ordinary_private(node, plist, modifiers):
    """Only plain private methods with named, by-value parameters may pair."""
    return (modifiers in ({"private"}, {"private", "static"})
            and node.parent.type == "declaration_list"
            and node.parent.parent.type in {"class_declaration", "struct_declaration", "record_declaration"}
            and not any(c.type in {"explicit_interface_specifier", "type_parameter_list"}
                        for c in node.named_children)
            and all(p.type == "parameter" and p.named_children == [
                p.child_by_field_name("type"), p.child_by_field_name("name")]
                    for p in plist.named_children))


def _extract(raw, original, *, identities=None, paired=None):
    root = Parser(LANGUAGE).parse(raw).root_node
    if root.has_error:
        return None

    declarations = list(_declarations(root))
    fields = _fields(declarations)
    symbols = []
    globals_ = {}
    imported_calls = defaultdict(list)
    for node, owner, implicit, aliases, statics in declarations:
        kind = "type" if node.type in TYPES else node.type.removesuffix("_declaration")
        if kind == "event_field":
            kind = "event"
        if kind == "using_directive":
            if any(c.type == "global" for c in node.children):
                return None  # A global alias/static import affects other files too.
            kind = "import"
        attrs = [c for c in node.named_children if c.type == "attribute_list"]
        attributes = [_simple(a.child_by_field_name("name")).removesuffix("Attribute")
                      for group in attrs for a in group.named_children if a.type == "attribute"]
        modifiers = {_text(c) for c in node.named_children if c.type == "modifier"}
        public = "public" in modifiers or (implicit and not modifiers & {"internal", "private", "protected"})
        params = list(_params(node))
        minimum, variadic = _arity(node, len(params))
        signature = ("top-level statement" if kind == "global_statement"
                     else _header(node, raw).removesuffix(" { … }"))
        if attrs:
            signature = signature.removeprefix(raw[node.start_byte:attrs[-1].end_byte].decode())
        signature = " ".join(signature.split())
        first = _first_invocation(node, original)
        # A conditional first statement is not universal proof of a guard.
        # Keep each arm searchable, but leave first_call unset for the rule
        # checker whenever a directive precedes the first statement.
        for name, variable in _names(node):
            bare = []
            locals_ = globals_ if kind == "global_statement" else dict(params)
            calls, refs, first_call = _facts(node, fields[owner], locals_, variable, first, bare)
            if identities is None and calls and kind == "method" and raw != original:
                # A flat union includes optional #if blocks. Their calls count
                # for impact and restrictions, but cannot prove authorization.
                directives = iter(CONDITIONAL.finditer(original, node.start_byte, node.end_byte))
                marker = next(directives, None)
                if marker:
                    depth = 0
                    by_line = defaultdict(list)
                    for call in calls:
                        by_line[call["line"]].append(call)
                    pos = node.start_byte
                    for i, line in enumerate(original[node.start_byte:node.end_byte].split(b"\n"),
                                             node.start_point.row + 1):
                        pos += len(line) + 1
                        if marker and marker.start() < pos:
                            if marker[1] == b"if":
                                depth += 1
                            elif marker[1] == b"endif":
                                depth = max(0, depth - 1)
                            marker = next(directives, None)
                        if depth:
                            for call in by_line.get(i, ()):
                                call["conditional"] = True
            refs.update(_simple(aliases[k]) for k in refs.intersection(aliases) if _simple(aliases[k]))
            for call in calls:
                if target := _simple(aliases.get(call["receiver"])):
                    if call["name"] == call["receiver"]:
                        call["name"] = target
                    call["receiver"] = target
            # Attribute possible unqualified uses to the static import, never
            # to the caller as proof that it invoked a specific required guard.
            if kind == "import":
                calls = imported_calls[node.start_byte]
            for directive in statics:
                target = _simple(directive.named_children[-1])
                imported_calls[directive.start_byte].extend(dict(c, receiver=target) for c in bare)
            symbols.append(dict(name=name, owner=owner, kind=kind, signature=signature,
                                signature_aliases=_signature_aliases(node, aliases),
                                line=node.start_point.row+1, end=node.end_point.row+1,
                                start_byte=node.start_byte, end_byte=node.end_byte,
                                public=public, calls=calls, arity=len(params), first_call=first_call,
                                min_arity=minimum, variadic=variadic,
                                test=kind == "method" and bool(TESTS.intersection(attributes)),
                                attributes=attributes, docs=_docs(node, raw), refs=sorted(refs)))
            if "static" in modifiers:
                if kind == "property":
                    result_type = _simple(node.child_by_field_name("type"))
                    symbols[-1]["property_type"] = _simple(aliases.get(result_type)) or result_type
                elif kind == "method" and params:
                    first_param = next((p for p in _param_list(node).named_children
                                        if p.type == "parameter"), None)
                    if first_param and any(mod.type == "modifier" and mod.text == b"this"
                                           for mod in first_param.named_children):
                        typ = params[0][1]
                        symbols[-1]["extension_type"] = _simple(aliases.get(typ)) or typ
            if identities is not None:
                # Parameter variants normally have to share a single method body.
                anchor = (node.start_byte, signature)
                shared_first = first_call
                body = node.child_by_field_name("body")
                plist = node.child_by_field_name("parameters")
                if kind == "method" and body and plist:
                    position = body.start_byte
                    span = (node.start_byte, node.end_byte)
                    if paired and span in paired and not attrs and _ordinary_private(node, plist, modifiers):
                        # Only the structural identity is shared. Each whole
                        # declaration retains its own calls and guard evidence.
                        position = ("private-arm", paired[span])
                        shared_first = None
                    anchor = (position, raw[node.start_byte:plist.start_byte].strip(),
                              raw[plist.end_byte:body.start_byte].strip(), tuple(p for p, _ in params))
                identities.append((kind, owner, name, public, anchor, attributes, shared_first))
    return symbols


def _directive(root, match):
    part = root.descendant_for_byte_range(match.start(1), match.end(1))
    while part and not part.type.startswith("preproc_"):
        part = part.parent
    return part if part and part.type == "preproc_" + match[1].decode() else None


def _variants(raw, original, directives, native):
    """Enumerate flat conditions with stable definitions. No C# code is run.

    Equal source expressions share a switch. Treating distinct expressions as
    independent over-approximates possible builds. Do not union calls across
    variants: a guard present in only one branch cannot satisfy another.
    """
    if native.has_error or re.search(rb"(?m)^[ \t]*#[ \t]*(?:define|undef)\b", original):
        return None
    groups = {}
    optional = []
    paired = {}
    it = iter(directives)
    for start in it:
        if start[1] != b"if":
            return None
        mid = next(it, None)
        end = next(it, None) if mid and mid[1] == b"else" else mid
        if not end or end[1] != b"endif":
            return None  # Reject nested, elif and incomplete groups.
        head, tail = _directive(native, start), _directive(native, end)
        if not head or not tail or not _directive(native, mid):
            return None
        expr = original[start.end(1):start.end()].strip()
        if not expr:
            return None
        arms = groups.setdefault(expr, ([], []))
        arms[0].append((start.end(), mid.start()))
        if mid != end:
            arms[1].append((mid.end(), end.start()))
            if (head.parent.type == "declaration_list"
                    and head.parent == _directive(native, mid).parent == tail.parent):
                # An arm must contain exactly one complete declaration. Match
                # its full byte range, never just its name or branch number.
                for left, right in ((start, mid), (mid, end)):
                    content = original[left.end():right.start()]
                    lo = right.start() - len(content.lstrip())
                    hi = left.end() + len(content.rstrip())
                    paired[lo, hi] = start.start()
        elif head.parent == tail.parent and head.parent.type == "declaration_list":
            # Whole optional methods have no counterpart in the disabled tree.
            # Keep and check the complete declaration in every tree where active.
            optional.append((start.end(), end.start()))
    if not groups or len(groups) > MAX_CONDITIONS:
        return None

    expected = None
    by_position = {}
    for inactive in product(*groups.values()):
        view = bytearray(raw)
        for spans in inactive:
            for lo, hi in spans:
                view[lo:hi] = re.sub(rb"[^\n]+", lambda m: b" " * len(m[0]), raw[lo:hi])
        identities = []
        symbols = _extract(bytes(view), original, identities=identities, paired=paired)
        if symbols is None:
            return None
        required = []
        for sym, ident in zip(symbols, identities):
            if any(lo <= sym["start_byte"] and sym["end_byte"] <= hi for lo, hi in optional):
                if sym["kind"] != "method" or (sym["public"] and not sym["test"]):
                    return None
            else:
                required.append(ident)
            group = by_position.setdefault(sym["start_byte"], [])
            if sym not in group:
                group.append(sym)
        if expected is None:
            expected = required
        elif required != expected:
            return None
    return [s for start in sorted(by_position) for s in by_position[start]]


def analyze(path: str, text: str) -> dict:
    """Collect syntactic candidates across branches, not compiler-resolved bindings."""
    original = text.encode("utf-8")
    # The grammar hides #else bodies. Preserve byte positions when masking.
    directives = list(CONDITIONAL.finditer(original))
    if not directives:
        symbols = _extract(original, original)
    else:
        raw = CONDITIONAL.sub(lambda m: b" " * len(m[0]), original)
        native = Parser(LANGUAGE).parse(original).root_node
        # Flattening "int F() => A(); B();" can silently turn B into a
        # constructor. Conditional expression fragments require separate trees.
        fragments = any((part := _directive(native, d)) and (
            (d[1] == b"if" and part.parent.type in {"arrow_expression_clause", "variable_declarator"})
            or (d[1] == b"else" and part.parent.type in {"block", "method_declaration"}))
            for d in directives)
        symbols = None if fragments else _extract(raw, original)
        if symbols is None:
            symbols = _variants(raw, original, directives, native)
    return dict(path=path, error=symbols is None, symbols=symbols or [])
