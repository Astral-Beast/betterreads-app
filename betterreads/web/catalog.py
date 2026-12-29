"""Finding books and keeping a local copy of every one that is opened."""

from __future__ import annotations

import json
import logging
import re
import secrets
import sqlite3
import threading
import time
from collections import OrderedDict
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps

from . import shelves
from .archive import Archive, write_whole
from .config import Config
from .openlibrary import WORK_ID, Hit, OpenLibrary, Unavailable

log = logging.getLogger("betterreads")
COVERS_FRESH_SECONDS = 30 * 24 * 3600


class LocalIndex:
    """The typo-tolerant index, when its file has been installed."""

    def __init__(self, path: Path):
        self.path = path
        self._local = threading.local()

    def _open(self):
        try:
            from betterreads.search import BookIndex
        except ModuleNotFoundError:
            return None
        try:
            stat = self.path.stat()
        except FileNotFoundError:
            return None
        # The file is replaced each month: reopen it when that happens.
        stamp = (stat.st_ino, stat.st_mtime_ns)
        if getattr(self._local, "stamp", None) != stamp:
            if old := getattr(self._local, "index", None):
                old.close()
            self._local.index, self._local.stamp = BookIndex(self.path), stamp
        return self._local.index

    @property
    def installed(self) -> bool:
        return self._open() is not None

    def search(self, query: str, limit: int) -> list[Hit] | None:
        """None when there is no index to search."""
        index = self._open()
        if index is None:
            return None
        return [
            Hit(b.olid, b.title, list(b.authors), b.year, b.cover)
            for b in index.search(query, limit)
        ]


class Catalog:
    def __init__(self, config: Config, open_library: OpenLibrary):
        self.config = config
        self.open_library = open_library
        self.archive = Archive(config.archive_dir)
        self.index = LocalIndex(config.index_path)
        # Recent results, so opening one needs no second lookup of its authors.
        self._recent: OrderedDict[str, Hit] = OrderedDict()
        self._lock = threading.Lock()

    def _remember(self, hits: list[Hit]) -> None:
        with self._lock:
            for hit in hits:
                self._recent[hit.olid] = hit
                self._recent.move_to_end(hit.olid)
            while len(self._recent) > 2000:
                self._recent.popitem(last=False)

    def search(self, query: str, everywhere: bool = False, limit: int = 20) -> tuple[list[Hit], bool]:
        """Matching books, and whether they came from the local index."""
        hits = None
        if not everywhere:
            try:
                hits = self.index.search(query, limit)
            except sqlite3.Error:
                log.exception("The search index could not be read")
        local = hits is not None
        if hits is None:
            hits = self.open_library.search(query, limit)
        self._remember(hits)
        return hits, local

    def book(self, db: sqlite3.Connection, key: str, reader_id: int) -> sqlite3.Row | None:
        """A book, fetched from Open Library the first time anyone opens it."""
        row = db.execute(
            "SELECT * FROM books WHERE key = ? AND (added_by IS NULL OR added_by = ?)",
            (key, reader_id),
        ).fetchone()
        if not WORK_ID.fullmatch(key):
            return row
        if row and row["complete"]:
            return self._with_cover(db, row)
        hit = self._recent.get(key)
        if row and not hit:
            hit = Hit(key, row["title"], json.loads(row["authors"]), row["year"], row["cover_id"])
        try:
            work = self.open_library.work(key)
            if work is None:
                return row
            if work.olid != key:
                merged = self.book(db, work.olid, reader_id)
                if merged and row:
                    with db:
                        shelves.replace_book(db, key, merged["key"])
                return merged
            hit = hit or self.open_library.find(key)
        except Unavailable:
            if row or not hit:
                if row:
                    return row
                raise
            self._save(db, hit, hit.title, "", [], complete=False)
        else:
            hit = hit or Hit(key, work.title)
            self._save(db, hit, hit.title or work.title, work.description, work.covers, True)
        row = db.execute("SELECT * FROM books WHERE key = ?", (key,)).fetchone()
        return self._with_cover(db, row) if row["complete"] else row

    def _with_cover(self, db: sqlite3.Connection, book: sqlite3.Row) -> sqlite3.Row:
        """Look among the editions for a cover, if the book itself has none."""
        fresh = book["covers"] and time.time() - book["covers_at"] < COVERS_FRESH_SECONDS
        if book["cover_id"] or fresh:
            return book
        try:
            covers = self.covers(db, book, ["eng"])
        except Unavailable:
            return book
        if not covers:
            return book
        with db:
            db.execute("UPDATE books SET cover_id = ? WHERE key = ?", (covers[0], book["key"]))
        return db.execute("SELECT * FROM books WHERE key = ?", (book["key"],)).fetchone()

    @staticmethod
    def _save(db, hit: Hit, title: str, description: str, covers: list[int], complete: bool):
        cover = hit.cover or (covers[0] if covers else None)
        with db:
            db.execute(
                "INSERT INTO books (key, title, authors, year, description, cover_id, complete) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (key) DO UPDATE SET "
                "title = excluded.title, authors = excluded.authors, year = excluded.year, "
                "description = excluded.description, cover_id = excluded.cover_id, "
                "complete = excluded.complete WHERE NOT books.complete",
                (hit.olid, title, json.dumps(hit.authors), hit.year, description, cover, complete),
            )

    @staticmethod
    def keep(db: sqlite3.Connection, hit: Hit) -> None:
        """Save a search result. Its description is fetched when someone opens it."""
        db.execute(
            "INSERT INTO books (key, title, authors, year, cover_id) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT DO NOTHING",
            (hit.olid, hit.title, json.dumps(hit.authors), hit.year, hit.cover),
        )

    @staticmethod
    def find_own(
        db: sqlite3.Connection, reader_id: int, title: str, authors: list[str]
    ) -> str | None:
        row = db.execute(
            "SELECT key FROM books WHERE added_by = ? AND title = ? AND authors = ?",
            (reader_id, title, json.dumps(authors)),
        ).fetchone()
        return row["key"] if row else None

    @staticmethod
    def own_book(
        db: sqlite3.Connection, reader_id: int, title: str, authors: list[str], year: int | None
    ) -> str:
        """A book only this reader sees. Adding the same one again changes nothing."""
        if known := Catalog.find_own(db, reader_id, title, authors):
            return known
        key = "M" + secrets.token_hex(8)
        db.execute(
            "INSERT INTO books (key, title, authors, year, complete, added_by) "
            "VALUES (?, ?, ?, ?, 1, ?)",
            (key, title, json.dumps(authors), year, reader_id),
        )
        return key

    def covers(self, db: sqlite3.Connection, book: sqlite3.Row, languages: list[str]) -> list[int]:
        """Every cover for a book, those in the reader's languages first."""
        if not WORK_ID.fullmatch(book["key"]):
            return []
        saved = json.loads(book["covers"]) if book["covers"] else None
        if saved is None or time.time() - book["covers_at"] > COVERS_FRESH_SECONDS:
            try:
                saved = self.open_library.edition_covers(book["key"])
            except Unavailable:
                if saved is None:
                    raise
            else:
                with db:
                    db.execute(
                        "UPDATE books SET covers = ?, covers_at = ? WHERE key = ?",
                        (json.dumps(saved), int(time.time()), book["key"]),
                    )
        rank = {code: i for i, code in enumerate(languages)}
        ordered = sorted(saved, key=lambda c: rank.get(c[1], len(rank) + (c[1] == "")))
        ids = [cover for cover, _ in ordered]
        if book["cover_id"]:
            ids = [book["cover_id"], *(i for i in ids if i != book["cover_id"])]
        return ids

    def cover_image(self, cover_id: int, size: str) -> bytes | None:
        """The server's own copy of a cover, so browsers never contact Open Library.

        Full-size covers go to the archive when there is one. The medium ones
        that fill most pages always stay on the server's own disk.
        """
        name = f"{cover_id}-{size}.jpg"
        path = self.config.covers_dir / name
        archived = size == "L" and self.archive.root is not None
        if path.exists():
            return path.read_bytes()
        if archived and (data := self.archive.read(f"covers/{name}")):
            return data
        data = self.open_library.cover(cover_id, size)
        if data and archived:
            self.archive.write(f"covers/{name}", data)
        elif data:
            write_whole(path, data)
        return data

    def save_upload(self, data: bytes) -> str:
        """Store a reader's own cover image. Raises ValueError if it isn't one."""
        try:
            with Image.open(BytesIO(data), formats=["JPEG", "PNG", "WEBP", "GIF", "AVIF"]) as image:
                if image.width * image.height > 50_000_000:
                    raise ValueError("too large")
                image.draft("RGB", (1600, 1600))
                upright = ImageOps.exif_transpose(image).convert("RGB")
                upright.thumbnail((1000, 1500))
                out = BytesIO()
                # Saving afresh drops the location and camera details in a photo.
                upright.save(out, "JPEG", quality=85)
        except (OSError, SyntaxError, Image.DecompressionBombError) as error:
            raise ValueError("not an image") from error
        name = secrets.token_hex(16) + ".jpg"
        write_whole(self.config.uploads_dir / name, out.getvalue())
        return name


# Browsers send two-letter codes; Open Library uses library (MARC) codes.
_MARC = dict(
    en="eng", es="spa", fr="fre", de="ger", it="ita", pt="por", nl="dut", sv="swe", da="dan",
    no="nor", nb="nor", fi="fin", pl="pol", cs="cze", ru="rus", uk="ukr", tr="tur", el="gre",
    he="heb", ar="ara", hi="hin", ja="jpn", zh="chi", ko="kor", hu="hun", ro="rum",
)  # fmt: skip


def library_languages(accept_language: str) -> list[str]:
    codes = [c.lower() for c in re.findall(r"(?:^|,)\s*([A-Za-z]{2})\b", accept_language)]
    return list(dict.fromkeys(_MARC[c] for c in codes if c in _MARC)) or ["eng"]
