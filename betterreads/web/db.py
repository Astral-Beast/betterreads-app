"""The reader database: one SQLite file."""

from __future__ import annotations

import sqlite3
from pathlib import Path

# Each entry upgrades the database by one version. Only ever add to the end.
MIGRATIONS = [
    """
    CREATE TABLE readers (
        id INTEGER PRIMARY KEY,
        username TEXT NOT NULL UNIQUE COLLATE NOCASE,
        display_name TEXT NOT NULL,
        password_hash TEXT NOT NULL,
        is_owner INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE sessions (
        token_hash TEXT PRIMARY KEY,
        reader_id INTEGER NOT NULL REFERENCES readers ON DELETE CASCADE,
        expires_at INTEGER NOT NULL
    );
    CREATE TABLE invites (
        code TEXT PRIMARY KEY,
        makes_owner INTEGER NOT NULL DEFAULT 0,
        expires_at INTEGER NOT NULL,
        used_by INTEGER REFERENCES readers ON DELETE SET NULL,
        used_at INTEGER
    );
    -- key is an Open Library work ID (OL27448W), or M... for a book that a
    -- reader added by hand. Those are visible only to that reader.
    CREATE TABLE books (
        key TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        authors TEXT NOT NULL DEFAULT '[]',
        year INTEGER,
        description TEXT NOT NULL DEFAULT '',
        cover_id INTEGER,
        covers TEXT,
        covers_at INTEGER,
        complete INTEGER NOT NULL DEFAULT 0,
        added_by INTEGER REFERENCES readers ON DELETE CASCADE
    );
    CREATE TABLE shelf (
        reader_id INTEGER NOT NULL REFERENCES readers ON DELETE CASCADE,
        book_key TEXT NOT NULL REFERENCES books ON DELETE CASCADE,
        status TEXT NOT NULL CHECK (status IN ('want', 'reading', 'read', 'abandoned')),
        changed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (reader_id, book_key)
    );
    CREATE TABLE readings (
        id INTEGER PRIMARY KEY,
        reader_id INTEGER NOT NULL,
        book_key TEXT NOT NULL,
        -- YYYY-MM-DD, or only YYYY when that's all the reader remembers.
        started_on TEXT,
        finished_on TEXT,
        FOREIGN KEY (reader_id, book_key) REFERENCES shelf ON DELETE CASCADE
    );
    CREATE INDEX readings_by_book ON readings (reader_id, book_key);
    CREATE TABLE reviews (
        reader_id INTEGER NOT NULL REFERENCES readers ON DELETE CASCADE,
        book_key TEXT NOT NULL REFERENCES books ON DELETE CASCADE,
        half_stars INTEGER CHECK (half_stars BETWEEN 1 AND 10),
        body TEXT NOT NULL DEFAULT '',
        spoiler INTEGER NOT NULL DEFAULT 0,
        shared INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (reader_id, book_key)
    );
    CREATE TABLE cover_choices (
        reader_id INTEGER NOT NULL REFERENCES readers ON DELETE CASCADE,
        book_key TEXT NOT NULL REFERENCES books ON DELETE CASCADE,
        cover_id INTEGER,
        upload TEXT UNIQUE,
        CHECK ((cover_id IS NULL) <> (upload IS NULL)),
        PRIMARY KEY (reader_id, book_key)
    );
    """,
    """
    -- One import for each reader: a new one replaces the last.
    CREATE TABLE imports (
        id INTEGER PRIMARY KEY,
        reader_id INTEGER NOT NULL UNIQUE REFERENCES readers ON DELETE CASCADE,
        done INTEGER NOT NULL DEFAULT 0,
        waiting INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE import_rows (
        id INTEGER PRIMARY KEY,
        import_id INTEGER NOT NULL REFERENCES imports ON DELETE CASCADE,
        entry TEXT NOT NULL,
        state TEXT NOT NULL DEFAULT 'new'
            CHECK (state IN ('new', 'by_title', 'matched', 'guessed', 'unmatched')),
        book_key TEXT REFERENCES books ON DELETE SET NULL
    );
    CREATE INDEX import_rows_by_state ON import_rows (import_id, state);
    CREATE INDEX import_rows_by_book ON import_rows (book_key);
    """,
    """
    -- genre_version says which edition of the rules in genres.py worked out the
    -- genre. 0 means that nobody has looked yet.
    ALTER TABLE books ADD COLUMN genre TEXT;
    ALTER TABLE books ADD COLUMN genre_version INTEGER NOT NULL DEFAULT 0;
    CREATE TABLE genre_choices (
        reader_id INTEGER NOT NULL REFERENCES readers ON DELETE CASCADE,
        book_key TEXT NOT NULL REFERENCES books ON DELETE CASCADE,
        genre TEXT NOT NULL,
        PRIMARY KEY (reader_id, book_key)
    );
    -- Goodreads gives the latest book the highest position, but imports put them
    -- the other way round. Books that were moved since then stay where they are.
    CREATE TEMP TABLE turned AS
        SELECT import_rows.id, reader_id, book_key,
               json_extract(entry, '$.added_on') AS was,
               datetime(json_extract(entry, '$.added_on'), '-1 day',
                        '+' || (2 * json_extract(entry, '$.position')) || ' seconds') AS new
        FROM import_rows JOIN imports ON imports.id = import_id
        WHERE json_extract(entry, '$.position') IS NOT NULL
          AND json_extract(entry, '$.added_on') IS NOT NULL;
    UPDATE shelf SET changed_at = turned.new FROM turned
        WHERE turned.reader_id = shelf.reader_id AND turned.book_key = shelf.book_key
          AND turned.was = shelf.changed_at AND status = 'want';
    UPDATE import_rows SET entry = json_set(entry, '$.added_on', turned.new) FROM turned
        WHERE turned.id = import_rows.id;
    DROP TABLE turned;
    """,
    """
    -- Whether others see what this reader is reading and has finished.
    ALTER TABLE readers ADD COLUMN shows_activity INTEGER NOT NULL DEFAULT 1;
    """,
    """
    -- Typical for the book's editions. Looked up along with its genre.
    ALTER TABLE books ADD COLUMN pages INTEGER;
    """,
]


def connect(path: Path) -> sqlite3.Connection:
    # A web request may hop between threads, but never uses two at once.
    db = sqlite3.connect(path, timeout=10, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def migrate(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = connect(path)
    try:
        db.execute("PRAGMA journal_mode = WAL")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if 0 < version < len(MIGRATIONS):
            # An upgrade can't be undone, so keep the database as it was.
            before = sqlite3.connect(path.with_name(f"{path.stem}-version-{version}.db"))
            try:
                db.backup(before)
            finally:
                before.close()
        for number, script in enumerate(MIGRATIONS[version:], version + 1):
            db.executescript(f"BEGIN; {script} PRAGMA user_version = {number}; COMMIT;")
    finally:
        db.close()
