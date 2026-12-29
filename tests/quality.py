"""Measure how well a real index finds books. Not a unit test: it needs a full index.

    python -m tests.quality books.db

Reads quality.tsv, then also makes its own typos: for every exact search it
drops, doubles, swaps or replaces one letter in two different words.
"""

import argparse
import random
import statistics
import time
from pathlib import Path

from betterreads.search import BookIndex
from betterreads.text import STOPWORDS, tokens


def garble(text: str, rng: random.Random) -> str:
    words = tokens(text)
    choices = [i for i, w in enumerate(words) if len(w) > 3 and w not in STOPWORDS]
    for i in rng.sample(choices, min(2, len(choices))):
        w = words[i]
        p = rng.randrange(1, len(w) - 1)
        words[i] = rng.choice(
            [
                w[:p] + w[p + 1 :],
                w[:p] + w[p] + w[p:],
                w[:p] + w[p + 1] + w[p] + w[p + 2 :],
                w[:p] + rng.choice("aeiourstln") + w[p + 1 :],
            ]
        )
    return " ".join(words)


def is_expected(book, title: str, author: str) -> bool:
    want = [w for w in tokens(title) if w not in STOPWORDS]
    got = set(tokens(book.title))
    surname = tokens(author)[-1]
    names = set(tokens(" ".join(book.authors)))
    by_author = surname in names or tokens(author)[0] in names
    # A box set or a "making of" is not the book, so limit the extra words.
    return by_author and set(want) <= got and len(got) <= len(want) + 6


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("index", type=Path)
    args = parser.parse_args()
    index = BookIndex(args.index)

    rows = []
    for line in Path(__file__).with_name("quality.tsv").read_text().splitlines():
        if line and not line.startswith("#"):
            rows.append(line.split("\t"))
    rng = random.Random(2026)
    rows += [["garbled", garble(q, rng), t, a] for k, q, t, a in rows if k == "exact"]
    rows += [["garbled title", garble(t, rng), t, a] for k, _, t, a in rows if k == "exact"]

    results: dict[str, list] = {}
    for kind, query, title, author in rows:
        started = time.perf_counter()
        books = index.search(query)
        took = (time.perf_counter() - started) * 1000
        rank = next((i for i, b in enumerate(books, 1) if is_expected(b, title, author)), None)
        results.setdefault(kind, []).append((rank, took, bool(rank and books[rank - 1].cover)))
        if rank is None or rank > 5:
            top = "; ".join(f"{b.title} ({b.readers})" for b in books[:3])
            print(f"MISS [{kind}] {query!r} wanted {title!r}, rank {rank}: {top}")

    for kind, found in results.items():
        times = [t for _, t, _ in found]
        first = sum(r == 1 for r, _, _ in found)
        five = sum(bool(r and r <= 5) for r, _, _ in found)
        covers = sum(c for _, _, c in found)
        print(
            f"{kind}: first {first}/{len(found)}, top five {five}/{len(found)}, "
            f"with cover {covers}, median {statistics.median(times):.0f} ms, "
            f"slowest {max(times):.0f} ms"
        )


if __name__ == "__main__":
    main()
