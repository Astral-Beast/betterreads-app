"""What a reader has done with their books."""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter, defaultdict
from datetime import date, timedelta

STATUSES = {
    "want": "Want to read",
    "reading": "Reading",
    "read": "Read",
    "abandoned": "Did not finish",
}


def reader_today(sent: str) -> date:
    """The date where the reader is, which can be a day either side of the server's."""
    today = date.today()
    try:
        theirs = date.fromisoformat(sent)
    except ValueError:
        return today
    return theirs if abs(theirs - today) <= timedelta(days=1) else today


def read_day(day: str, year: str, year_only: bool) -> str | None:
    """A date as stored: a full date, only a year, or None for a blank.

    Raises ValueError for anything else.
    """
    if year_only:
        year = year.strip()
        if year and not re.fullmatch(r"(19|20)\d\d", year):
            raise ValueError("not a year")
        return year or None
    return date.fromisoformat(day).isoformat() if day else None


def in_order(start: str | None, finish: str | None) -> tuple[str | None, str | None]:
    """Swap dates that are the wrong way round, going only by what both say."""
    if start and finish:
        known = min(len(start), len(finish))
        if finish[:known] < start[:known]:
            return finish, start
    return start, finish


def set_status(db: sqlite3.Connection, reader_id: int, key: str, status: str, today: date) -> None:
    """Move a book to a shelf, keeping its reading dates in step.

    A mistaken tap is easy on a phone, so moving straight back undoes it.
    """
    me = (reader_id, key)
    day = today.isoformat()
    with db:
        before = db.execute(
            "SELECT status, changed_at > datetime('now', '-12 hours') AS recent "
            "FROM shelf WHERE reader_id = ? AND book_key = ?",
            me,
        ).fetchone()
        if before and before["status"] == status:
            return
        db.execute(
            "INSERT INTO shelf (reader_id, book_key, status) VALUES (?, ?, ?) "
            "ON CONFLICT DO UPDATE SET status = excluded.status, changed_at = CURRENT_TIMESTAMP",
            (*me, status),
        )
        last = db.execute(
            "SELECT * FROM readings WHERE reader_id = ? AND book_key = ? ORDER BY id DESC", me
        ).fetchone()
        was_read = before and before["status"] == "read"
        undated = last and last["started_on"] is None and last["finished_on"] is None
        if was_read and undated and before["recent"]:
            db.execute("DELETE FROM readings WHERE id = ?", (last["id"],))
            last = None
        unfinished = last and last["finished_on"] is None and not was_read
        undoing = last and was_read and last["finished_on"] == day

        if status in ("reading", "abandoned") and undoing:
            db.execute("UPDATE readings SET finished_on = NULL WHERE id = ?", (last["id"],))
        elif status == "reading" and not unfinished:
            db.execute(
                "INSERT INTO readings (reader_id, book_key, started_on) VALUES (?, ?, ?)", (*me, day)
            )
        elif status == "read" and unfinished:
            db.execute("UPDATE readings SET finished_on = ? WHERE id = ?", (day, last["id"]))
        elif status == "read" and not last:
            # Marked as read without being followed here: the dates are unknown.
            db.execute("INSERT INTO readings (reader_id, book_key) VALUES (?, ?)", me)
        elif status == "want" and unfinished:
            db.execute("DELETE FROM readings WHERE id = ?", (last["id"],))


def remove(db: sqlite3.Connection, reader_id: int, key: str) -> None:
    """Forget the shelf, dates, rating and review. A chosen cover stays chosen."""
    with db:
        for table in ("shelf", "reviews"):
            db.execute(f"DELETE FROM {table} WHERE reader_id = ? AND book_key = ?", (reader_id, key))


def fill(
    db: sqlite3.Connection,
    reader_id: int,
    key: str,
    status: str,
    added_on: str | None,
    finished_on: str | None,
    half_stars: int | None,
    review: str,
    spoiler: bool,
) -> None:
    """Add what another site knew about a book, changing nothing already here."""
    me = (reader_id, key)
    new = db.execute(
        "INSERT INTO shelf (reader_id, book_key, status, changed_at) "
        "VALUES (?, ?, ?, COALESCE(?, CURRENT_TIMESTAMP)) ON CONFLICT DO NOTHING RETURNING 1",
        (*me, status, added_on),
    ).fetchone()
    # A full date completes one that was blank or only a year.
    completed = finished_on and db.execute(
        "UPDATE readings SET finished_on = ?3 WHERE id = (SELECT readings.id FROM readings "
        "JOIN shelf USING (reader_id, book_key) WHERE reader_id = ?1 AND book_key = ?2 "
        "AND status = 'read' AND COALESCE(finished_on, substr(?3, 1, 4)) = substr(?3, 1, 4) "
        "ORDER BY finished_on IS NULL, readings.id LIMIT 1)",
        (*me, finished_on),
    ).rowcount
    if finished_on and not completed:
        db.execute(
            "INSERT INTO readings (reader_id, book_key, finished_on) SELECT ?1, ?2, ?3 "
            "WHERE NOT EXISTS (SELECT 1 FROM readings "
            "WHERE reader_id = ?1 AND book_key = ?2 AND finished_on = ?3)",
            (*me, finished_on),
        )
    elif new and status in ("read", "reading"):
        db.execute("INSERT INTO readings (reader_id, book_key) VALUES (?, ?)", me)
    if half_stars or review:
        # A spoiler warning belongs to the review it came with.
        db.execute(
            "INSERT INTO reviews (reader_id, book_key, half_stars, body, spoiler) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT DO UPDATE SET "
            "half_stars = COALESCE(half_stars, excluded.half_stars), "
            # Nobody has been asked about sharing this text, so it starts out private.
            "shared = CASE WHEN body = '' AND excluded.body <> '' THEN 0 ELSE shared END, "
            "spoiler = CASE WHEN body = '' THEN excluded.spoiler ELSE spoiler END, "
            "body = CASE WHEN body = '' THEN excluded.body ELSE body END",
            (*me, half_stars, review, spoiler),
        )


def replace_book(db: sqlite3.Connection, old: str, new: str) -> None:
    """Move everything readers recorded about one book to another, then drop it."""
    both = (new, old)
    db.execute(
        "INSERT INTO shelf (reader_id, book_key, status, changed_at) "
        "SELECT reader_id, ?, status, changed_at FROM shelf WHERE book_key = ? "
        "ON CONFLICT DO NOTHING",
        both,
    )
    db.execute("UPDATE readings SET book_key = ? WHERE book_key = ?", both)
    # If both were reviewed, keep both texts. Sharing stays as private as either was.
    db.execute(
        "INSERT INTO reviews (reader_id, book_key, half_stars, body, spoiler, shared) "
        "SELECT reader_id, ?, half_stars, body, spoiler, shared FROM reviews WHERE book_key = ? "
        "ON CONFLICT DO UPDATE SET half_stars = COALESCE(half_stars, excluded.half_stars), "
        "body = trim(body || char(10, 10) || excluded.body, char(10)), "
        "spoiler = max(spoiler, excluded.spoiler), shared = min(shared, excluded.shared)",
        both,
    )
    for table in ("cover_choices", "genre_choices"):
        db.execute(f"UPDATE OR IGNORE {table} SET book_key = ? WHERE book_key = ?", both)
    db.execute(
        "UPDATE import_rows SET book_key = ?, state = 'matched' WHERE book_key = ?", both
    )
    db.execute("DELETE FROM books WHERE key = ?", (old,))


# Every list of a reader's books shows the cover and rating that they chose.
_ENTRY = """
    SELECT books.key, title, authors, year, books.cover_id, status,
           cover_choices.cover_id AS chosen_id, upload, half_stars
    FROM shelf JOIN books ON books.key = shelf.book_key
    LEFT JOIN cover_choices USING (reader_id, book_key)
    LEFT JOIN reviews USING (reader_id, book_key)
"""


def on_shelf(db: sqlite3.Connection, reader_id: int, status: str) -> list[sqlite3.Row]:
    return db.execute(
        _ENTRY + "WHERE shelf.reader_id = ? AND status = ? ORDER BY changed_at DESC, books.key",
        (reader_id, status),
    ).fetchall()


def counts(db: sqlite3.Connection, reader_id: int) -> dict[str, int]:
    """How many books are on each shelf that has any."""
    query = "SELECT status, count(*) FROM shelf WHERE reader_id = ? GROUP BY status"
    return dict(db.execute(query, (reader_id,)).fetchall())


def finished(db: sqlite3.Connection, reader_id: int) -> list[sqlite3.Row]:
    """One row for each time a book was read, latest first and undated last."""
    columns = "SELECT readings.id AS reading_id, finished_on, pages, "
    query = _ENTRY.replace("SELECT ", columns, 1) + (
        "JOIN readings ON readings.reader_id = shelf.reader_id "
        "AND readings.book_key = shelf.book_key "
        "WHERE shelf.reader_id = ? AND (finished_on IS NOT NULL OR status = 'read') "
        # A date on a book they gave up on is the day they stopped.
        "AND NOT (status = 'abandoned' AND readings.id = (SELECT max(id) FROM readings AS last "
        "WHERE last.reader_id = shelf.reader_id AND last.book_key = shelf.book_key)) "
        "ORDER BY finished_on DESC NULLS LAST, readings.id DESC"
    )
    return db.execute(query, (reader_id,)).fetchall()


def genres(db: sqlite3.Connection, reader_id: int) -> dict[str, str | None]:
    """The genre of every book a reader has, before any that they chose themselves.

    When Open Library says too little about a book, it goes with the author's others.
    """
    rows = db.execute(
        "SELECT key, authors, books.genre, genre_choices.genre AS chosen "
        "FROM shelf JOIN books ON books.key = shelf.book_key "
        "LEFT JOIN genre_choices USING (reader_id, book_key) "
        "WHERE shelf.reader_id = ? ORDER BY key",
        (reader_id,),
    ).fetchall()
    usual: defaultdict[str, Counter[str]] = defaultdict(Counter)
    author = {row["key"]: next(iter(json.loads(row["authors"])), "") for row in rows}
    for row in rows:
        if author[row["key"]] and (known := row["chosen"] or row["genre"]):
            usual[author[row["key"]]][known] += 1
    return {
        row["key"]: row["genre"]
        or next((name for name, _ in usual[author[row["key"]]].most_common(1)), None)
        for row in rows
    }


def chosen_genres(db: sqlite3.Connection, reader_id: int) -> dict[str, str | None]:
    """The genre of every book a reader has, with their own choices first."""
    return genres(db, reader_id) | {
        row["book_key"]: row["genre"]
        for row in db.execute(
            "SELECT book_key, genre FROM genre_choices WHERE reader_id = ?", (reader_id,)
        )
    }


def by_genre(
    db: sqlite3.Connection, reader_id: int, status: str
) -> list[tuple[str | None, list[sqlite3.Row]]]:
    """A shelf's books by genre, the fullest first and those without one last."""
    genre = chosen_genres(db, reader_id)
    groups: defaultdict[str | None, list[sqlite3.Row]] = defaultdict(list)
    for book in on_shelf(db, reader_id, status):
        groups[genre[book["key"]]].append(book)
    return sorted(groups.items(), key=lambda g: (g[0] is None, -len(g[1]), g[0] or ""))


# What the readers here are doing, for any of them to see. It leaves out those who
# hide it and books added by hand, which are private. Covers are the viewer's own.
_COMMUNITY = """
    SELECT books.key, title, authors, books.cover_id, display_name,
           cover_choices.cover_id AS chosen_id, upload {columns}
    FROM shelf JOIN books ON books.key = shelf.book_key
    JOIN readers ON readers.id = shelf.reader_id
    LEFT JOIN cover_choices ON cover_choices.book_key = books.key AND cover_choices.reader_id = :viewer
    {joins}
    WHERE shows_activity AND added_by IS NULL
"""


def community_reading(db: sqlite3.Connection, viewer: int) -> list[sqlite3.Row]:
    """What everyone is in the middle of, latest first."""
    query = _COMMUNITY.format(columns="", joins="")
    return db.execute(
        query + "AND status = 'reading' ORDER BY changed_at DESC, display_name, books.key LIMIT 60",
        {"viewer": viewer},
    ).fetchall()


def community_finished(db: sqlite3.Connection, viewer: int) -> list[sqlite3.Row]:
    """Books finished in the last three months, latest first.

    Ratings and reviews are there only if their writer shared them. Dates that
    came with an import are left out, since those aren't news.
    """
    query = _COMMUNITY.format(
        columns=", finished_on, half_stars, body, spoiler",
        joins="JOIN readings ON readings.reader_id = shelf.reader_id "
        "AND readings.book_key = shelf.book_key "
        "LEFT JOIN reviews ON reviews.reader_id = shelf.reader_id "
        "AND reviews.book_key = shelf.book_key AND shared",
    )
    return db.execute(
        query + "AND status <> 'abandoned' AND length(finished_on) = 10 "
        "AND finished_on BETWEEN date('now', '-90 days') AND date('now', '+1 day') "
        "AND NOT EXISTS (SELECT 1 FROM import_rows JOIN imports ON imports.id = import_id "
        "WHERE imports.reader_id = shelf.reader_id AND import_rows.book_key = shelf.book_key "
        "AND json_extract(entry, '$.finished_on') = finished_on) "
        "ORDER BY finished_on DESC, readings.id DESC LIMIT 40",
        {"viewer": viewer},
    ).fetchall()


def by_year(entries: list[sqlite3.Row]) -> dict[str, list[sqlite3.Row]]:
    """Finished books by year, latest first. Those without a date come under ""."""
    years: dict[str, list[sqlite3.Row]] = {}
    for entry in entries:
        years.setdefault((entry["finished_on"] or "")[:4], []).append(entry)
    return years


def year_in_books(entries: list[sqlite3.Row], genre: dict[str, str | None]) -> dict:
    """The figures for one year's finished books."""
    lengths = [e["pages"] for e in entries if e["pages"]]
    ratings = {e["key"]: e["half_stars"] for e in entries if e["half_stars"]}
    return {
        "books": len(entries),
        "pages": sum(lengths),
        "without_pages": len(entries) - len(lengths),
        "rating": round(sum(ratings.values()) / len(ratings) / 2, 1) if ratings else None,
        "rated": len(ratings),
        "genres": Counter(g for e in entries if (g := genre.get(e["key"]))).most_common(3),
    }
