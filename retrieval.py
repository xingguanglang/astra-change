"""Small, deterministic file retriever shared by local search and Git replay."""
import math
import re
from collections import Counter
from functools import lru_cache


TOKENS = re.compile(r"[\u3400-\u9fff]+|[a-zA-Z]+|\d+(?:\.\d+)?")
CAMEL = re.compile(r"[A-Z]+(?=[A-Z][a-z]|$)|[A-Z]?[a-z]+|[A-Z]+")
ROW = re.compile(r"^\s*\|\s*[\x60]?([^|\x60]+?\.cs)[\x60]?\s*\|(.+)$", re.M)
METHODS = ("source", "map", "fusion")


def terms(text):
    """Index CJK characters and overlapping pairs, identifiers and their parts."""
    for word in TOKENS.findall(text):
        if not word.isascii():
            yield from word
            for i in range(len(word) - 1):
                yield word[i:i+2]
        else:
            yield word.lower()
            if not word.islower() and word.isalpha():
                parts = CAMEL.findall(word)
                if len(parts) > 1:
                    yield from (part.lower() for part in parts)


def map_rows(documents, paths):
    """Join only rows that point at a source file present in this snapshot."""
    rows = {}
    for doc in documents:
        for path, body in ROW.findall(doc):
            if path in paths:
                rows.setdefault(path, {})[body.strip()] = None
    return {p: " ".join(values) for p, values in rows.items()}


@lru_cache(maxsize=4096)
def row_terms(path, body):
    return Counter(terms(path + "\n" + body))


def rank(scores):
    return sorted(scores, key=lambda p: (-scores[p], p))


def bm25(corpus, query, k1=1.2, b=0.75):
    """Positive-IDF BM25. Do not fill the list with zero-score documents."""
    if not corpus:
        return []
    lengths = {p: sum(counts.values()) for p, counts in corpus.items()}
    n = len(lengths)
    avg = sum(lengths.values()) / n or 1
    scores = Counter()
    for token in sorted(set(terms(query))):
        hits = [(p, counts[token]) for p, counts in corpus.items() if token in counts]
        idf = math.log((n + 1) / (len(hits) + 0.5))
        for path, tf in hits:
            norm = 1 - b + b * lengths[path] / avg
            scores[path] += idf * (k1 + 1) * tf / (tf + k1 * norm)
    return rank(scores)


def retrieve(sources, rows, query, k):
    """Fuse full positive rankings before limiting the number of results."""
    source = bm25(sources, query)
    mapping = bm25({p: row_terms(p, body) for p, body in rows.items()}, query)
    votes = Counter()
    for order in (source, mapping):
        for i, path in enumerate(order, start=1):
            votes[path] += 1 / (60 + i)
    return {"source": source[:k], "map": mapping[:k], "fusion": rank(votes)[:k]}


def evaluate(cases):
    metrics = {}
    for method in METHODS:
        hits, recalls, rr = [], [], []
        for case in cases:
            truth = set(case["targets"])
            ranks = [i for i, p in enumerate(case["rankings"][method], 1) if p in truth]
            hits.append(bool(ranks))
            recalls.append(len(ranks) / len(truth))
            rr.append(1 / ranks[0] if ranks else 0)
        metrics[method] = {name: sum(values) / len(cases) for name, values in
                           [("hit", hits), ("recall", recalls), ("mrr", rr)]}
    return metrics
