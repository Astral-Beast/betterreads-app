"""Build the book search index from Open Library's monthly downloads.

    python -m betterreads.build_index DOWNLOADS_FOLDER books.db

The folder needs these files from https://openlibrary.org/developers/dumps,
named works.gz, editions.gz, authors.gz, redirects.gz, reading-log.gz and
ratings.gz. Only books that at least one Open Library reader has shelved or
rated are kept, which drops most of the catalogue but few books people look for.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import shutil
import sqlite3
import time
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

from .text import STOPWORDS, deletes, is_latin, tokens

MAX_TITLES = 12  # alternative titles kept for each book
MIN_WORD_WEIGHT = 5  # readers a word needs before it is offered as a correction

_WORK_KEY = re.compile(rb'"/works/OL(\d+)W"')
_KEY = re.compile(r"/(?:works|authors)/OL(\d+)[WA]")
_ROMAN = re.compile(r"[IVX]+")
_YEAR = re.compile(r"\b(1[4-9]\d\d|20\d\d)\b")

SCHEMA = """
CREATE TABLE work (
    id INTEGER PRIMARY KEY,   -- popularity rank: 1 is the most-read book
    olid INTEGER NOT NULL,    -- 45883 means Open Library work OL45883W
    titles TEXT NOT NULL,     -- one per line, the one to show first
    authors TEXT NOT NULL,    -- one per line
    year INTEGER,
    cover INTEGER,            -- Open Library cover ID
    readers INTEGER NOT NULL
);
CREATE VIRTUAL TABLE work_words USING fts5(
    words, content='', detail=none, columnsize=0,
    tokenize="unicode61 remove_diacritics 0"
);
CREATE TABLE word (id INTEGER PRIMARY KEY, word TEXT NOT NULL, weight INTEGER NOT NULL);
CREATE TABLE misspelling (form INTEGER, word INTEGER, PRIMARY KEY (form, word)) WITHOUT ROWID;
CREATE TABLE info (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

STAGING = """
CREATE TABLE raw_work (olid INTEGER PRIMARY KEY, title TEXT, authors TEXT, cover INTEGER);
CREATE TABLE raw_edition (work INTEGER, title TEXT, english INTEGER, cover INTEGER, year INTEGER);
CREATE TABLE raw_author (olid INTEGER PRIMARY KEY, name TEXT);
"""


def form_key(form: str) -> int:
    """A stable 63-bit number for a word form, much smaller to store than text."""
    digest = hashlib.blake2b(form.encode(), digest_size=8).digest()
    return int.from_bytes(digest, "big") >> 1


def olid(key: object) -> int | None:
    """The number in an Open Library key such as /works/OL45883W.

    A few records have malformed keys, which give None.
    """
    match = _KEY.fullmatch(key) if isinstance(key, str) else None
    return int(match[1]) if match else None


def line_olid(line: bytes, column: int) -> int | None:
    return olid(line.split(b"\t", column + 1)[column].decode())


def lines(path: Path) -> Iterator[bytes]:
    with gzip.open(path, "rb") as f:
        yield from f


def record(line: bytes) -> dict:
    return json.loads(line.split(b"\t", 4)[4])


def first_cover(rec: dict) -> int | None:
    return next((c for c in rec.get("covers") or [] if isinstance(c, int) and c > 0), None)


def author_ids(rec: dict) -> list[int]:
    found = []
    for role in rec.get("authors") or []:
        author = role.get("author") if isinstance(role, dict) else None
        key = author.get("key") if isinstance(author, dict) else author
        if (number := olid(key)) is not None:
            found.append(number)
    return list(dict.fromkeys(found))


def calm(name: str) -> str:
    """Turn catalogue capitals into normal case: MURAKAMI Haruki, Murakami Haruki."""
    return " ".join(
        w.capitalize()
        if len(w) > 2 and w.isalpha() and w.isupper() and not _ROMAN.fullmatch(w)
        else w
        for w in name.split()
    )


def author_name(rec: dict) -> str | None:
    """The author's name, in Latin letters if Open Library has such a form."""
    name = rec.get("name") or rec.get("personal_name")
    if not isinstance(name, str):
        return None
    if is_latin(name):
        return calm(name)
    options = [rec.get("personal_name"), *(rec.get("alternate_names") or [])]
    latin = [
        o.strip() for o in options if isinstance(o, str) and is_latin(o) and o.strip()[:1].isupper()
    ]
    # "Murakami, Haruki" is a catalogue form; prefer one written naturally.
    latin.sort(key=lambda o: "," in o)
    return f"{calm(latin[0])} ({name})" if latin else name


def count_readers(folder: Path) -> Counter[int]:
    """How many times each book was shelved or rated, following merged records."""
    merged: dict[int, int] = {}
    for line in lines(folder / "redirects.gz"):
        if b"\t/works/" in line:
            rec = record(line)
            old, new = olid(rec.get("key")), olid(rec.get("location"))
            if old is not None and new is not None:
                merged[old] = new

    readers: Counter[int] = Counter()
    for name in ("reading-log.gz", "ratings.gz"):
        for line in lines(folder / name):
            work = line_olid(line, 0)
            if work is not None:
                for _ in range(5):  # a merged record can point at another one
                    if work not in merged:
                        break
                    work = merged[work]
                readers[work] += 1
    return readers


def load_works(db: sqlite3.Connection, folder: Path, readers: Counter[int]) -> set[int]:
    needed_authors: set[int] = set()

    def rows():
        for line in lines(folder / "works.gz"):
            work = line_olid(line, 1)
            if work not in readers:
                continue
            rec = record(line)
            title = rec.get("title")
            if not isinstance(title, str) or not tokens(title):
                continue
            authors = author_ids(rec)
            needed_authors.update(authors)
            yield work, title, json.dumps(authors), first_cover(rec)

    db.executemany("INSERT OR REPLACE INTO raw_work VALUES (?,?,?,?)", rows())
    return needed_authors


def load_editions(db: sqlite3.Connection, folder: Path, readers: Counter[int]) -> None:
    def rows():
        for line in lines(folder / "editions.gz"):
            match = _WORK_KEY.search(line)
            if not match or int(match[1]) not in readers:
                continue
            rec = record(line)
            title = rec.get("title")
            if not isinstance(title, str):
                continue
            prefix = rec.get("title_prefix")
            if isinstance(prefix, str) and prefix.strip():
                title = f"{prefix.strip()} {title}"
            languages = [
                entry.get("key") for entry in rec.get("languages") or [] if isinstance(entry, dict)
            ]
            year = _YEAR.search(str(rec.get("publish_date") or ""))
            yield (
                int(match[1]),
                title,
                int("/languages/eng" in languages),
                first_cover(rec),
                int(year[0]) if year else None,
            )

    db.executemany("INSERT INTO raw_edition VALUES (?,?,?,?,?)", rows())
    db.execute("CREATE INDEX staging.raw_edition_work ON raw_edition (work)")


def load_authors(db: sqlite3.Connection, folder: Path, needed: set[int]) -> None:
    def rows():
        for line in lines(folder / "authors.gz"):
            author = line_olid(line, 1)
            if author in needed and (name := author_name(record(line))):
                yield author, name

    db.executemany("INSERT OR REPLACE INTO raw_author VALUES (?,?)", rows())


def choose_titles(work_title: str, editions: list[tuple[str, int]]) -> list[str]:
    """Pick the titles to index for a book, with the one to display first.

    Many books are filed under a foreign title. They are shown under their most
    common English edition title instead, if there is one.
    """
    english: Counter[str] = Counter()
    count: Counter[str] = Counter()
    written: dict[str, Counter[str]] = {}
    for title, is_english in [(work_title, 0), *editions]:
        title = " ".join(title.split())
        key = " ".join(tokens(title))
        if key:
            count[key] += 1
            english[key] += is_english
            # Prefer the usual way of writing it, and avoid ALL CAPITALS.
            written.setdefault(key, Counter())[title] += 1 if title.isupper() else 100

    own = " ".join(tokens(work_title))
    show = own
    # One English edition may just be mislabelled, so a title in Latin letters
    # is only replaced when two or more agree.
    needed = 2 if is_latin(work_title) else 1
    best = max(count, key=lambda k: (english[k], count[k]))
    # Also move on from an English title that later editions dropped, such as
    # "The Psychology of Everyday Things".
    # A longer form of the same title, such as "Dune (Deluxe Edition)", is no better.
    longer = set(own.split()) <= set(best.split())
    if not english[own] or (english[best] >= 3 * english[own] and not longer):
        if english[best] >= needed:
            show = best
        elif not is_latin(work_title):
            show = max(count, key=lambda k: (is_latin(k), count[k]))
    ordered = sorted(count, key=lambda k: (-english[k], -count[k]))
    keys = list(dict.fromkeys([show, own, *ordered]))
    return [written[k].most_common(1)[0][0] for k in keys[:MAX_TITLES]]


def assemble(db: sqlite3.Connection, readers: Counter[int]) -> Counter[str]:
    """Write the final book rows, most-read first, and count word weights."""
    weights: Counter[str] = Counter()
    present = [w for (w,) in db.execute("SELECT olid FROM raw_work")]
    present.sort(key=lambda w: (-readers[w], w))
    for rank, work in enumerate(present, 1):
        title, authors, cover = db.execute(
            "SELECT title, authors, cover FROM raw_work WHERE olid = ?", (work,)
        ).fetchone()
        editions = db.execute(
            "SELECT title, english, cover, year FROM raw_edition WHERE work = ?", (work,)
        ).fetchall()
        titles = choose_titles(title, [(t, e) for t, e, _, _ in editions])
        names = []
        for author in json.loads(authors):
            row = db.execute("SELECT name FROM raw_author WHERE olid = ?", (author,)).fetchone()
            if row:
                names.append(" ".join(row[0].split()))
        if cover is None:
            cover = next((c for want in (1, 0) for _, e, c, _ in editions if c and e == want), None)
        year = min((y for *_, y in editions if y), default=None)
        words = set(tokens(" ".join([*titles, *names])))
        db.execute(
            "INSERT INTO work VALUES (?,?,?,?,?,?,?)",
            (rank, work, "\n".join(titles), "\n".join(names), year, cover, readers[work]),
        )
        db.execute("INSERT INTO work_words (rowid, words) VALUES (?,?)", (rank, " ".join(words)))
        for word in words:
            weights[word] += readers[work]
    return weights


def add_spelling(db: sqlite3.Connection, weights: Counter[str]) -> None:
    known = [
        (w, n)
        for w, n in weights.most_common()
        if n >= MIN_WORD_WEIGHT
        and 3 <= len(w) <= 24
        and w not in STOPWORDS
        and w.isalpha()
        and is_latin(w)
    ]
    db.executemany(
        "INSERT INTO word VALUES (?,?,?)", ((i, w, n) for i, (w, n) in enumerate(known, 1))
    )
    db.execute("CREATE TEMP TABLE form (form INTEGER, word INTEGER)")
    db.executemany(
        "INSERT INTO form VALUES (?,?)",
        ((form_key(f), i) for i, (w, _) in enumerate(known, 1) for f in deletes(w)),
    )
    db.execute("INSERT OR IGNORE INTO misspelling SELECT form, word FROM form ORDER BY form, word")


class CheckFailed(Exception):
    """The new index looks wrong, so the current one was left in place."""


def book_count(path: Path) -> int:
    db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        return int(db.execute("SELECT value FROM info WHERE key = 'books'").fetchone()[0])
    finally:
        db.close()


def check(new: Path, current: Path) -> None:
    """Refuse a new index that is damaged, much smaller, or cannot find its own books."""
    from .search import BookIndex  # imported here because search.py uses this module

    books = book_count(new)
    if not books:
        raise CheckFailed("The new index has no books")
    if current.exists() and books < 0.9 * (before := book_count(current)):
        raise CheckFailed(f"The new index has {books:,} books, down from {before:,}")
    index = BookIndex(new)
    try:
        sample = index.db.execute("SELECT olid, titles, authors FROM work ORDER BY id LIMIT 50")
        rows = sample.fetchall()
        found = sum(
            any(
                hit.olid == f"OL{number}W"
                for hit in index.search(
                    f"{titles.splitlines()[0]} {authors.splitlines()[0] if authors else ''}"
                )
            )
            for number, titles, authors in rows
        )
    finally:
        index.close()
    if found < 0.8 * len(rows):
        raise CheckFailed(f"The new index found only {found} of its {len(rows)} most-read books")


def build(folder: Path, out: Path, previous: Path | None = None) -> None:
    """Build an index at out. If previous is a folder, keep the replaced index there."""
    started = time.monotonic()

    def log(message: str) -> None:
        print(f"[{time.monotonic() - started:6.0f}s] {message}", flush=True)

    # Build beside the target and swap at the end, so that a failed build never
    # replaces a working index.
    partial = out.with_name(out.name + ".partial")
    staging = out.with_name(out.name + ".staging")
    for path in (partial, staging):
        path.unlink(missing_ok=True)

    db = sqlite3.connect(partial)
    db.executescript("PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; PRAGMA cache_size=-500000;")
    db.execute("ATTACH ? AS staging", (str(staging),))
    db.executescript("PRAGMA staging.journal_mode=OFF; PRAGMA staging.synchronous=OFF;")
    db.executescript(SCHEMA)
    db.executescript(STAGING.replace("CREATE TABLE ", "CREATE TABLE staging."))

    log("Counting readers")
    readers = count_readers(folder)
    log(f"{len(readers):,} books have readers. Reading titles")
    needed = load_works(db, folder, readers)
    log("Reading editions")
    load_editions(db, folder, readers)
    log("Reading authors")
    load_authors(db, folder, needed)
    log("Writing books")
    weights = assemble(db, readers)
    log("Writing spelling data")
    add_spelling(db, weights)
    books = db.execute("SELECT count(*) FROM work").fetchone()[0]
    db.executemany(
        "INSERT INTO info VALUES (?,?)",
        [("built", time.strftime("%Y-%m-%d")), ("books", str(books))],
    )
    db.execute("INSERT INTO work_words (work_words) VALUES ('optimize')")
    db.commit()
    db.execute("DETACH staging")
    db.close()
    staging.unlink()
    log("Checking")
    check(partial, out)
    if previous and out.exists():
        # Copy to a temporary name first, so a full or lost NAS cannot leave a
        # half-written copy in place of a good one.
        previous.mkdir(parents=True, exist_ok=True)
        kept = previous / "previous.db"
        shutil.copyfile(out, kept.with_name("previous.db.partial"))
        kept.with_name("previous.db.partial").replace(kept)
    os.replace(partial, out)
    log(f"Done: {books:,} books, {out.stat().st_size / 1e9:.2f} GB")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("downloads", type=Path, help="folder holding the Open Library files")
    parser.add_argument("output", type=Path, help="index file to write, such as books.db")
    parser.add_argument("--keep-previous", type=Path, help="folder for the index being replaced")
    args = parser.parse_args()
    build(args.downloads, args.output, args.keep_previous)


if __name__ == "__main__":
    main()
