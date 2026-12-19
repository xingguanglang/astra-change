"""A syntax reuse hit is never evidence about call targets in a different version."""
import unittest
from unittest.mock import patch

from astra.graph import Graph, impact
from astra.index import build
from astra import csharp


class MemoryCache(unittest.TestCase):
    def test_body_edits_missing_files_and_normalized_bytes(self):
        old = {"Model.cs": b"class Account {\n    public int Rate() => 1;\n}",
               "Cases.cs": b"class Cases { [Fact] void Test(){var a=new Account();a.Rate();} }",
               "Empty.cs": b"class Deleted {}"}
        new = {**old, "Model.cs": old["Model.cs"].replace(b"=> 1", b"=> 2")}
        del new["Empty.cs"]
        first = build(old)
        with patch.object(csharp, "analyze", wraps=csharp.analyze) as parse:
            second = build(new, previous=first)
            self.assertEqual(parse.call_count, 1)
        self.assertEqual(second.stats()["memory_hits"], 1)
        self.assertIs(second.files["Cases.cs"], first.files["Cases.cs"])
        self.assertNotIn("Empty.cs", second.files)
        self.assertIn("Empty.cs", first.files)
        baseline = Graph(first)
        self.assertEqual(impact(baseline, Graph(second)), impact(baseline, Graph(build(new))))
        crlf = b"\xef\xbb\xbf" + new["Model.cs"].replace(b"\n", b"\r\n")
        third = build(dict(new, **{"Model.cs": crlf}), previous=second)
        self.assertEqual((third.hits, third.memory_hits), (2, 2))
        moved = build({"Moved.cs": crlf}, previous=second)
        self.assertEqual(moved.hits, 0)

    def test_changed_callee_rebuilds_edges_even_for_cached_callers(self):
        src = {"C.cs":b"class C { public void M(int i) {} }",
               "T.cs":b"class T { [Fact] void Test(){var c=new C(); c.M(1);} }"}
        a = build(src)
        data = {**src, "C.cs":b"class C {public void M(int i){} public void M(string s){} }"}
        old = Graph(a)
        new = Graph(build(data,previous=a))
        self.assertEqual(old.ambiguous, 0)
        self.assertEqual(new.ambiguous, 1)
        self.assertEqual(new.snap.memory_hits, 1)
        self.assertEqual(new.outgoing, Graph(build(data)).outgoing)
        self.assertEqual(old.ambiguous, 0)

    def test_compiler_enrichment_is_never_used_as_raw_syntax(self):
        raw = {"M.cs":b"class C { public void T(){} }"}
        enriched = Graph(build(raw), dict(bindings=[], errors=0, external=0, unbound=0))
        fresh = build(raw, previous=enriched.snap)
        self.assertEqual(fresh.memory_hits, 0)
        self.assertIsNot(enriched.snap.files["M.cs"], fresh.files["M.cs"])
