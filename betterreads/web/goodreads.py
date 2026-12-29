"""Reading a Goodreads export file, and judging whether two books are the same."""

from __future__ import annotations

import csv
import html
import io
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher

from .openlibrary import Hit

MAX_ROWS = 20_000
SHELVES = {"to-read": "want", "currently-reading": "reading", "read": "read"}
# Goodreads has no shelf for this, so readers make their own.
GAVE_UP = {
    "abandoned", "did-not-finish", "didn-t-finish", "didnt-finish", "dnf", "gave-up",
    "not-finished", "unfinished",
}  # fmt: skip


class NotAnExport(ValueError):
    pass


@dataclass
class Entry:
    """One book as Goodreads had it."""

    title: str
    author: str
    year: int | None = None
    isbns: list[str] = field(default_factory=list)
    status: str = "want"
    own_shelf: str = ""
    half_stars: int | None = None
    finished_on: str | None = None
    added_on: str | None = None
    position: int | None = None  # In the reader's own to-read order.
    review: str = ""
    spoiler: bool = False


def read_export(data: bytes) -> list[Entry]:
    try:
        rows = csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""))
        if not {"Title", "Author", "Exclusive Shelf", "My Rating"} <= set(rows.fieldnames or []):
            raise NotAnExport("wrong columns")
        entries = []
        for row in rows:
            row = {k: v.strip() for k, v in row.items() if k and isinstance(v, str)}
            if row.get("Title"):
                entries.append(_entry(row))
            if len(entries) > MAX_ROWS:
                raise NotAnExport("too many books")
        _keep_order(entries)
    except (UnicodeDecodeError, csv.Error) as error:
        raise NotAnExport("not a CSV file") from error
    return entries


def _entry(row: dict[str, str]) -> Entry:
    shelf = row.get("Exclusive Shelf", "").lower()
    finished = _day(row.get("Date Read", ""))
    # "4" in older files and "4.0" in newer ones. 0 means that it wasn't rated.
    rating = row.get("My Rating", "")
    half_stars = round(float(rating) * 2) if re.fullmatch(r"[0-5](\.\d+)?", rating) else 0
    half_stars = half_stars if 1 <= half_stars <= 10 else None
    if shelf in GAVE_UP:
        status = "abandoned"
    else:
        status = SHELVES.get(shelf) or ("read" if finished or half_stars else "want")
    review, has_spoiler = _plain(row.get("My Review", ""))
    place = re.search(r"(?:^|, )to-read \(#(\d{1,6})\)", row.get("Bookshelves with positions", ""))
    year = row.get("Original Publication Year") or row.get("Year Published") or ""
    return Entry(
        title=row["Title"][:300],
        author=re.sub(r"\s+", " ", row.get("Author", ""))[:100],
        year=int(year) if re.fullmatch(r"-?\d{1,4}", year) else None,
        isbns=[i for i in (_isbn(row.get(c, "")) for c in ("ISBN13", "ISBN")) if i],
        status=status,
        own_shelf="" if shelf in SHELVES else shelf,
        half_stars=half_stars,
        finished_on=finished if status == "read" else None,
        added_on=_day(row.get("Date Added", "")),
        position=int(place[1]) if status == "want" and place else None,
        review=review,
        spoiler=has_spoiler or row.get("Spoiler", "").lower() == "true",
    )


def _keep_order(entries: list[Entry]) -> None:
    """Goodreads gives only the day that a book was added, but numbers the to-read
    books from the first added to the last. Count that as seconds into the day."""
    for entry in entries:
        if entry.position and entry.added_on:
            start = datetime.fromisoformat(entry.added_on)
            entry.added_on = str(start + timedelta(seconds=min(entry.position, 86399)))


def _day(text: str) -> str | None:
    match = re.fullmatch(r"(\d{4})[/-](\d{1,2})[/-](\d{1,2})", text)
    try:
        return date(*map(int, match.groups())).isoformat() if match else None
    except ValueError:
        return None


def _isbn(text: str) -> str:
    # Goodreads writes ="9780441478125", so that spreadsheets keep it whole.
    digits = re.sub(r'[="\s-]', "", text).upper()
    return digits if re.fullmatch(r"\d{13}|\d{9}[\dX]", digits) else ""


def _plain(review: str) -> tuple[str, bool]:
    """A review without its HTML, and whether any of it was hidden as a spoiler."""
    text = re.sub(r"<br\s*/?>|</p\s*>", "\n", review, flags=re.I)
    spoiler = re.search(r"<spoiler>", text, re.I) is not None
    text = html.unescape(re.sub(r"</?[a-z][^<>]*>", "", text, flags=re.I))
    return re.sub(r"\n{3,}", "\n\n", text.replace("\r\n", "\n")).strip(), spoiler


def without_series(title: str) -> str:
    """'The Fifth Season (The Broken Earth, #1)' without its last part."""
    return re.sub(r"\s*\([^()]*#[^()]*\)\s*$", "", title) or title


def _words(text: str) -> list[str]:
    plain = unicodedata.normalize("NFKD", text.replace("&", " and ").replace("’", "'"))
    plain = "".join(c for c in plain if not unicodedata.combining(c)).casefold()
    return re.findall(r"\w+", plain.replace("'", ""))


_SUFFIXES = {"jr", "sr", "ii", "iii", "phd"}


def same_author(author: str, others: list[str]) -> bool:
    names = [w for w in _words(author) if w not in _SUFFIXES]
    return bool(names) and any(names[-1] in _words(other) for other in others)


def _alike(a: str, b: str) -> bool:
    left, right = _words(a), _words(b)
    if left[:1] in (["the"], ["a"], ["an"]):
        left = left[1:]
    if right[:1] in (["the"], ["a"], ["an"]):
        right = right[1:]
    # "Volume 1" and "Volume 2" look alike but are different books.
    if [w for w in left if w.isdigit()] != [w for w in right if w.isdigit()]:
        return False
    return bool(left) and SequenceMatcher(None, " ".join(left), " ".join(right)).ratio() >= 0.88


def _parts(title: str) -> tuple[str, str]:
    """A title and its subtitle, as in 'The Hobbit, or There and Back Again'."""
    main, _, sub = re.sub(r", or,? ", ": ", without_series(title), count=1).partition(":")
    return main, sub


def same_title(entry: Entry, title: str, year: int | None) -> bool:
    if _alike(without_series(entry.title), without_series(title)):
        return True
    (main, sub), (their_main, their_sub) = _parts(entry.title), _parts(title)
    if bool(sub) == bool(their_sub):
        return False
    # Only one side has two parts, and it may be "Sapiens: A Brief History" or
    # "Mistborn: The Final Empire". Many books could share one part, so the year
    # has to agree too.
    fits = _alike(main, their_main) or _alike(sub or main, their_sub or their_main)
    return fits and None not in (entry.year, year) and abs(entry.year - year) <= 2


def search_words(entry: Entry) -> list[str]:
    """Searches to try, best first. Initials and symbols only put Open Library off."""
    author = [w for w in _words(entry.author) if w not in _SUFFIXES][-1:]
    full = without_series(entry.title)
    return list(dict.fromkeys(" ".join(_words(t) + author) for t in (full, _parts(full)[0])))


def best_match(entry: Entry, hits: list[Hit]) -> Hit | None:
    """A search result that is surely this book, or None. A wrong guess is worse
    than none, because the reader is told only about books that weren't found."""
    for hit in hits:
        titles = (t for t in (hit.title, hit.edition_title) if t)
        if same_author(entry.author, hit.authors) and any(
            same_title(entry, title, hit.year) for title in titles
        ):
            return hit
    return None
