"""Bringing in a Goodreads library and sorting books by genre, in the background.

Progress is kept in the database, so an import carries on after a restart.
Importing only ever adds: whatever a reader already entered here stays.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from dataclasses import asdict, replace

from . import shelves
from .catalog import Catalog
from .db import connect
from .genres import VERSION, genre
from .goodreads import (
    Entry,
    best_match,
    same_author,
    same_title,
    search_words,
    without_series,
)
from .openlibrary import Edition, Hit, Unavailable

log = logging.getLogger("betterreads")
BATCH = 40


def begin(db: sqlite3.Connection, reader_id: int, entries: list[Entry]) -> bool:
    """Queue an import. False if this reader already has one running."""
    with db:
        # Matches from last time still stand, including those the reader fixed.
        known = {
            (old["title"], old["author"], *old["isbns"]): key
            for old, key in (
                (json.loads(row["entry"]), row["book_key"])
                for row in db.execute(
                    "SELECT entry, book_key FROM import_rows JOIN imports ON imports.id = import_id "
                    "WHERE reader_id = ? AND state IN ('matched', 'guessed') "
                    "AND book_key IS NOT NULL",
                    (reader_id,),
                )
            )
        }
        db.execute("DELETE FROM imports WHERE reader_id = ? AND done", (reader_id,))
        started = db.execute(
            "INSERT INTO imports (reader_id) VALUES (?) ON CONFLICT DO NOTHING RETURNING id",
            (reader_id,),
        ).fetchone()
        if started is None:
            return False
        db.executemany(
            "INSERT INTO import_rows (import_id, entry, book_key) VALUES (?, ?, ?)",
            [
                (started["id"], json.dumps(asdict(e)), known.get((e.title, e.author, *e.isbns)))
                for e in entries
            ],
        )
    return True


def progress(db: sqlite3.Connection, reader_id: int) -> dict | None:
    """How the reader's latest import is going, or went."""
    current = db.execute("SELECT * FROM imports WHERE reader_id = ?", (reader_id,)).fetchone()
    if current is None:
        return None
    rows = db.execute(
        "SELECT entry, state, books.key, books.title, books.authors, "
        "books.cover_id, chosen.cover_id AS chosen_id, chosen.upload "
        "FROM import_rows LEFT JOIN books ON books.key = import_rows.book_key "
        "LEFT JOIN cover_choices AS chosen ON chosen.book_key = books.key "
        "AND chosen.reader_id = ? WHERE import_id = ? ORDER BY import_rows.id",
        (reader_id, current["id"]),
    ).fetchall()
    return {
        "done": current["done"],
        "waiting": current["waiting"],
        "total": len(rows),
        "handled": sum(r["state"] not in ("new", "by_title") for r in rows),
        "matched": sum(r["state"] in ("matched", "guessed") for r in rows),
        "own_shelf": sum(
            bool(e["own_shelf"]) and e["status"] != "abandoned"
            for e in (json.loads(r["entry"]) for r in rows)
        ),
        "guessed": [r for r in rows if r["state"] == "guessed" and r["key"]],
        "unmatched": [r for r in rows if r["state"] == "unmatched" and r["key"]],
    }


class Importer:
    def __init__(self, catalog: Catalog):
        self.catalog = catalog
        self.pause = 60
        self._wake = threading.Event()
        self._stop = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._loop, name="imports", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def wake(self) -> None:
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._wake.clear()
            db = connect(self.catalog.config.database)
            wait = None
            try:
                while not self._stop.is_set() and self._step(db):
                    pass
            except Unavailable:
                # Never call a book missing because Open Library was down.
                with db:
                    db.execute("UPDATE imports SET waiting = 1 WHERE NOT done")
                wait = self.pause
            except Exception:
                log.exception("Background work stopped and will be tried again")
                wait = self.pause
            finally:
                db.close()
            self._wake.wait(wait)

    def _step(self, db: sqlite3.Connection) -> bool:
        """Do a little of the oldest import. False when there is nothing left."""
        current = db.execute("SELECT * FROM imports WHERE NOT done ORDER BY id").fetchone()
        if current is None:
            return self._sort_by_genre(db)
        rows = db.execute(
            "SELECT id, entry, book_key FROM import_rows WHERE import_id = ? AND state = 'new' "
            "ORDER BY id LIMIT ?",
            (current["id"], BATCH),
        ).fetchall()
        if rows:
            self._by_isbn(db, current["reader_id"], rows)
        else:
            row = db.execute(
                "SELECT id, entry FROM import_rows WHERE import_id = ? AND state = 'by_title' "
                "ORDER BY id LIMIT 1",
                (current["id"],),
            ).fetchone()
            if row is None:
                with db:
                    db.execute(
                        "UPDATE imports SET done = 1, waiting = 0 WHERE id = ?", (current["id"],)
                    )
                return True
            self._by_title(db, current["reader_id"], row)
        if current["waiting"]:
            with db:
                db.execute("UPDATE imports SET waiting = 0 WHERE id = ?", (current["id"],))
        return True

    def _sort_by_genre(self, db: sqlite3.Connection) -> bool:
        """Look up the genre and length of some books that readers have.

        False when all are done.
        """
        books = {
            row["key"]: row["year"]
            for row in db.execute(
                "SELECT key, year FROM books WHERE genre_version < ? AND added_by IS NULL "
                "AND key IN (SELECT book_key FROM shelf) ORDER BY key LIMIT ?",
                (VERSION, BATCH),
            )
        }
        if not books:
            return False
        about = self.catalog.open_library.about(list(books))
        found = []
        for key, year in books.items():
            doc = about.get(key, {})
            year = year or doc.get("first_publish_year")
            name = genre(doc.get("subject") or [], doc.get("ddc") or [], year)
            found.append((name, doc.get("number_of_pages_median"), VERSION, key))
        with db:
            db.executemany(
                "UPDATE books SET genre = ?, pages = ?, genre_version = ? WHERE key = ?", found
            )
        return True

    def _by_isbn(self, db: sqlite3.Connection, reader_id: int, rows: list[sqlite3.Row]) -> None:
        entries = {}
        for row in rows:
            entry = Entry(**json.loads(row["entry"]))
            if row["book_key"]:
                with db:
                    self._record(db, reader_id, row["id"], entry, row["book_key"], "matched")
            else:
                entries[row["id"]] = entry
        found = self._look_up(list(entries.values()))
        for (row_id, entry), (hit, cover) in zip(entries.items(), found, strict=True):
            with db:
                # Open Library sometimes files an edition under the wrong book, so
                # unless the title agrees too, see whether a search does better.
                if hit and best_match(entry, [hit]):
                    self._add(db, reader_id, row_id, entry, hit, cover, "matched")
                else:
                    db.execute("UPDATE import_rows SET state = 'by_title' WHERE id = ?", (row_id,))

    def _look_up(self, entries: list[Entry]) -> list[tuple[Hit | None, int | None]]:
        """The book and cover for each entry's ISBN, where they plausibly agree."""
        library = self.catalog.open_library
        editions = library.editions([i for e in entries for i in e.isbns])
        works = library.find_all(list({e.work for e in editions.values()}))
        found = []
        for entry in entries:
            known = (editions[i] for i in entry.isbns if i in editions)
            fits = (
                (works[e.work], e.cover)
                for e in known
                if e.work in works and is_same(entry, e, works[e.work])
            )
            found.append(next(fits, (None, None)))
        return found

    def _by_title(self, db: sqlite3.Connection, reader_id: int, row: sqlite3.Row) -> None:
        entry = Entry(**json.loads(row["entry"]))
        hit = cover = None
        state = "guessed"
        for query in search_words(entry):
            hits, local = self.catalog.search(query, limit=10)
            hit = best_match(entry, hits)
            if hit is None and local:
                hits, _ = self.catalog.search(query, everywhere=True, limit=10)
                hit = best_match(entry, hits)
            if hit:
                break
        if hit is None and entry.isbns:
            [(hit, cover)] = self._look_up([entry])
            state = "matched"
        with db:
            self._add(
                db, reader_id, row["id"], entry, hit, cover, state if hit else "unmatched"
            )

    def _add(
        self,
        db: sqlite3.Connection,
        reader_id: int,
        row_id: int,
        entry: Entry,
        hit: Hit | None,
        cover: int | None,
        state: str,
    ) -> None:
        title, authors = without_series(entry.title), [entry.author] if entry.author else []
        if hit:
            key = hit.olid
            # Goodreads' titles, names and years are tidier than Open Library's.
            names = authors if same_author(entry.author, hit.authors) else hit.authors
            self.catalog.keep(
                db, replace(hit, title=title, authors=names, year=entry.year or hit.year)
            )
            if own := self.catalog.find_own(db, reader_id, title, authors):
                shelves.replace_book(db, own, key)  # Not found last time, but now it is.
        else:
            # Kept as a book of the reader's own, so nothing they wrote is lost.
            key = self.catalog.own_book(db, reader_id, title, authors, entry.year)
        self._record(db, reader_id, row_id, entry, key, state)
        if cover:
            db.execute(
                "INSERT INTO cover_choices (reader_id, book_key, cover_id) VALUES (?, ?, ?) "
                "ON CONFLICT DO NOTHING",
                (reader_id, key, cover),
            )

    @staticmethod
    def _record(
        db: sqlite3.Connection, reader_id: int, row_id: int, entry: Entry, key: str, state: str
    ) -> None:
        shelves.fill(
            db, reader_id, key, entry.status, entry.added_on, entry.finished_on,
            entry.half_stars, entry.review, entry.spoiler,
        )  # fmt: skip
        db.execute(
            "UPDATE import_rows SET state = ?, book_key = ? WHERE id = ?", (state, key, row_id)
        )


def is_same(entry: Entry, edition: Edition, hit: Hit) -> bool:
    """Guards against a wrong ISBN, on either site."""
    return (
        same_author(entry.author, [*edition.authors, *hit.authors])
        or same_title(entry, edition.title, hit.year)
        or same_title(entry, hit.title, hit.year)
    )
