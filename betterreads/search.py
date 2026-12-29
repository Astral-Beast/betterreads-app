"""Find books by title and author, forgiving typos and missing words.

python -m betterreads.search books.db "project hale mary"
"""

from __future__ import annotations

import argparse
import math
import sqlite3
import time
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path

from .build_index import form_key
from .text import STOPWORDS, allowed_edits, deletes, edit_distance, tokens

MAX_QUERY_WORDS = 10
SPELLINGS_PER_WORD = 12
CANDIDATES = 300


def is_minor(word: str) -> bool:
    """Words that should not decide whether a book matches.

    Initials are included, since T. S. Eliot may be listed as Thomas Stearns.
    """
    return word in STOPWORDS or (len(word) == 1 and word.isalpha())


@dataclass(frozen=True)
class Book:
    olid: str
    title: str
    authors: list[str]
    year: int | None
    cover: int | None
    readers: int
    score: float


class BookIndex:
    def __init__(self, path: Path | str):
        # Read-only, so searching can never damage the index.
        self.db = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)

    def close(self) -> None:
        self.db.close()

    def spellings(self, word: str) -> dict[str, float]:
        """Known words close to this one, each with a similarity up to 1."""
        found = {word: 1.0}
        limit = allowed_edits(word)
        if not limit or not word.isalpha():
            return found
        keys = [form_key(f) for f in deletes(word)]
        rows = self.db.execute(
            "SELECT DISTINCT word.word, weight FROM misspelling "
            "JOIN word ON word.id = misspelling.word "
            f"WHERE form IN ({','.join('?' * len(keys))})",
            keys,
        )
        close = []
        for other, weight in rows:
            distance = edit_distance(word, other, limit)
            if 0 < distance <= limit:
                similarity = 1 - distance / max(len(word), len(other))
                close.append((similarity + 0.03 * math.log10(weight), similarity, other))
        close.sort(reverse=True)
        found.update({other: sim for _, sim, other in close[:SPELLINGS_PER_WORD]})
        return found

    def _matching(self, groups: list[list[str]]) -> list[int]:
        """Books containing a word from every group, most-read first."""
        query = " AND ".join("(" + " OR ".join(group) + ")" for group in groups)
        rows = self.db.execute(
            "SELECT rowid FROM work_words WHERE work_words MATCH ? ORDER BY rowid LIMIT ?",
            (query, CANDIDATES),
        )
        return [rowid for (rowid,) in rows]

    def search(self, query: str, limit: int = 10) -> list[Book]:
        words = tokens(query)[:MAX_QUERY_WORDS]
        if not words:
            return []
        key_words = [w for w in dict.fromkeys(words) if not is_minor(w)] or words
        near = {w: self.spellings(w) for w in key_words}

        def exact(word: str) -> str:
            # The last word may still be being typed, so match its beginning too.
            return f'"{word}"*' if word == words[-1] and len(word) > 2 else f'"{word}"'

        def fuzzy(word: str) -> list[str]:
            return [exact(word), *(f'"{s}"' for s in near[word] if s != word)]

        candidates = set(self._matching([[exact(w)] for w in key_words]))
        candidates.update(self._matching([fuzzy(w) for w in key_words]))
        if len(candidates) < 5 and len(key_words) > 1:
            # Perhaps one word is wrong altogether: allow any one to be missing.
            for kept in combinations(key_words, len(key_words) - 1):
                candidates.update(self._matching([fuzzy(w) for w in kept]))
        if not candidates:
            return []

        marks = ",".join("?" * len(candidates))
        rows = self.db.execute(
            f"SELECT olid, titles, authors, year, cover, readers FROM work WHERE id IN ({marks})",
            list(candidates),
        )
        books = [self._score(words, near, row) for row in rows]
        books.sort(key=lambda b: (-b.score, -b.readers))
        return books[:limit]

    @staticmethod
    def _score(words: list[str], near: dict[str, dict[str, float]], row: tuple) -> Book:
        olid, titles, authors, year, cover, readers = row
        author_words = set(tokens(authors))

        def similarity(word: str, options: set[str]) -> float:
            if word in options:
                return 1.0
            best = max((s for o, s in near.get(word, {}).items() if o in options), default=0.0)
            starts = any(o.startswith(word) for o in options)
            if starts and len(word) == 1 and options is author_words:
                return 1.0  # an initial
            if starts and len(word) > 2 and word == words[-1]:
                return max(best, 0.9)  # still being typed
            return best

        weight = {w: 0.2 if is_minor(w) else 1.0 for w in words}
        total = sum(weight.values())
        by_author = {w: similarity(w, author_words) for w in weight}
        popularity = min(math.log10(readers + 1) / 4, 1)

        # When someone searches for just an author, rank that author's books by
        # popularity, ahead of books about them.
        name_scores = []
        for name in authors.split("\n"):
            parts = tokens(name)
            name_words = {w for w in parts if not is_minor(w)}
            shared = sum(similarity(w, name_words) for w in weight if not is_minor(w))
            # Initials count for half, so that "james" alone is not a full match
            # for E. L. James.
            full = len(name_words) + 0.5 * sum(len(w) == 1 for w in parts)
            name_scores.append(min(shared / full, 1) if full else 0)
        by_name = max(name_scores)

        best_score = -1.0
        all_titles = titles.split("\n")
        for title in all_titles:
            title_words = set(tokens(title))
            in_title = {w: similarity(w, title_words) for w in weight}
            # How much of the search the book explains.
            matched = sum(weight[w] * max(in_title[w], by_author[w]) for w in weight) / total
            # How much of the title the search explains, so that "Dune" beats
            # "The Making of Dune".
            title_weight = sum(0.2 if t in STOPWORDS else 1.0 for t in title_words)
            used = sum(weight[w] * in_title[w] for w in weight)
            complete = max(min(used / title_weight, 1) if title_weight else 0, by_name)
            score = matched + 0.25 * complete + 0.35 * popularity
            best_score = max(best_score, score)
        return Book(
            olid=f"OL{olid}W",
            title=all_titles[0],
            authors=authors.split("\n") if authors else [],
            year=year,
            cover=cover,
            readers=readers,
            score=best_score,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("index", type=Path)
    parser.add_argument("query")
    args = parser.parse_args()
    index = BookIndex(args.index)
    started = time.perf_counter()
    books = index.search(args.query)
    took = (time.perf_counter() - started) * 1000
    for book in books:
        year = f" ({book.year})" if book.year else ""
        print(f"{book.title}{year} by {', '.join(book.authors) or 'unknown'}  {book.olid}")
    print(f"{len(books)} results in {took:.0f} ms")


if __name__ == "__main__":
    main()
