"""A polite Open Library client: spaced-out requests, retries, no reader details."""

from __future__ import annotations

import re
import threading
import time
from collections import Counter
from dataclasses import dataclass, field

import httpx2

SITE = "https://openlibrary.org"
COVERS = "https://covers.openlibrary.org"
WORK_ID = re.compile(r"OL[1-9]\d{0,11}W")
MAX_COVER_BYTES = 8_000_000


class Unavailable(Exception):
    """Open Library did not answer properly."""


@dataclass(frozen=True)
class Hit:
    olid: str
    title: str
    authors: list[str] = field(default_factory=list)
    year: int | None = None
    cover: int | None = None
    # The title of the edition that best fits the search: "The Stranger" where
    # the work is "L'étranger".
    edition_title: str = ""


@dataclass(frozen=True)
class Work:
    olid: str
    title: str
    description: str
    covers: list[int]


@dataclass(frozen=True)
class Edition:
    work: str
    title: str
    authors: list[str]
    cover: int | None


def _latin(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and all(ord(c) < 0x250 for c in letters)


def readable_name(name: str, others: list[str]) -> str:
    """Prefer 'Haruki Murakami' to '村上春樹' when Open Library has both."""
    if _latin(name):
        return name
    options = [o for o in others if _latin(o) and "," not in o and " " in o]
    if not options:
        return name
    # Go by the commonest spelling. Entries like "MURAKAMI Haruki" are a last
    # resort, but do show which word is the surname, to put it at the end.
    words = {o: frozenset(o.casefold().split()) for o in options}
    spellings = Counter(words.values())
    capitals = {o: [w for w in o.split() if len(w) > 2 and w.isupper()] for o in options}
    surnames = {w.casefold() for o in options if not o.isupper() for w in capitals[o]}
    return min(
        options,
        key=lambda o: (
            bool(capitals[o]),
            -spellings[words[o]],
            o.split()[-1].casefold() not in surnames,
        ),
    )


def readable_title(doc: dict) -> str:
    """Prefer 'Kafka on the Shore' to '海辺のカフカ' when there is an English edition."""
    if not _latin(doc["title"]):
        for edition in (doc.get("editions") or {}).get("docs", []):
            if _latin(edition.get("title") or ""):
                return edition["title"]
    return doc["title"]


def tidy_description(value: object) -> str:
    """Open Library descriptions are loose Markdown with source notes at the end."""
    if isinstance(value, dict):
        value = value.get("value")
    if not isinstance(value, str):
        return ""
    text = value.replace("\r\n", "\n")
    text = re.split(r"\n\s*-{4,}|\n\s*\(?\[source\]|\n\s*\[\d+\]:", text, flags=re.I)[0]
    text = re.sub(r"\(?\[([^\]]+)\](\([^)]*\)|\[\d+\])\)?", r"\1", text)
    text = re.sub(r"(\*\*|__)(.+?)\1", r"\2", text)
    text = re.sub(r"(?<!\w)([*_])(\S(?:.*?\S)?)\1(?!\w)", r"\2", text)
    return text.strip()


def english_cover(doc: dict) -> int | None:
    for edition in (doc.get("editions") or {}).get("docs", []):
        if "eng" in (edition.get("language") or []) and edition.get("cover_i"):
            return edition["cover_i"]
    return None


class OpenLibrary:
    def __init__(self, contact: str = "", transport: httpx2.BaseTransport | None = None):
        agent = f"BetterReads/0.1 ({contact})" if contact else "BetterReads/0.1"
        self.http = httpx2.Client(
            headers={"User-Agent": agent},
            timeout=15,
            follow_redirects=True,
            transport=transport,
        )
        self.gap = 0 if transport else (0.35 if contact else 1.0)
        self._lock = threading.Lock()
        self._next = 0.0

    def close(self) -> None:
        self.http.close()

    def _wait_turn(self) -> None:
        with self._lock:
            start = max(time.monotonic(), self._next)
            self._next = start + self.gap
        time.sleep(max(0, start - time.monotonic()))

    def _json(self, path: str, **params: str | int) -> dict | None:
        """The parsed answer, or None when Open Library has no such thing."""
        for attempt in range(3):
            self._wait_turn()
            try:
                answer = self.http.get(SITE + path, params=params)
                if answer.status_code == 404:
                    return None
                if answer.status_code == 429 or answer.status_code >= 500:
                    raise Unavailable(answer.status_code)
                if answer.status_code != 200:
                    break
                body = answer.json()
                return body if isinstance(body, dict) else None
            except (httpx2.TransportError, ValueError, Unavailable):
                time.sleep(self.gap * attempt)
        raise Unavailable(path)

    def search(self, query: str, limit: int = 20) -> list[Hit]:
        fields = (
            "key,title,author_name,author_alternative_name,first_publish_year,cover_i,"
            "editions,editions.title,editions.language,editions.cover_i"
        )
        body = self._json("/search.json", q=query, limit=limit, fields=fields, lang="en") or {}
        hits = []
        for doc in body.get("docs", []):
            olid = str(doc.get("key", "")).removeprefix("/works/")
            if not WORK_ID.fullmatch(olid) or not doc.get("title"):
                continue
            names = doc.get("author_name") or []
            # Alternative names are not matched to an author, so they are only
            # safe to use when the book has just one.
            others = doc.get("author_alternative_name") or [] if len(names) == 1 else []
            # The work's own cover can come from any translation, so an English
            # edition's is better when there is one.
            cover = english_cover(doc) or doc.get("cover_i")
            hits.append(
                Hit(
                    olid=olid,
                    title=readable_title(doc),
                    authors=[readable_name(n, others) for n in names[:4]],
                    year=doc.get("first_publish_year"),
                    cover=cover if isinstance(cover, int) and cover > 0 else None,
                    edition_title=next(
                        (e.get("title") or "" for e in (doc.get("editions") or {}).get("docs", [])),
                        "",
                    ),
                )
            )
        return hits

    def find(self, olid: str) -> Hit | None:
        hits = self.search(f"key:/works/{olid}", limit=1)
        return hits[0] if hits else None

    def find_all(self, olids: list[str]) -> dict[str, Hit]:
        if not olids:
            return {}
        keys = " OR ".join(f'"/works/{olid}"' for olid in olids)
        return {hit.olid: hit for hit in self.search(f"key:({keys})", limit=len(olids))}

    def about(self, olids: list[str]) -> dict[str, dict]:
        """The subjects, Dewey numbers, first year and usual length of each book."""
        if not olids:
            return {}
        keys = " OR ".join(f'"/works/{olid}"' for olid in olids)
        fields = "key,subject,ddc,first_publish_year,number_of_pages_median"
        body = self._json("/search.json", q=f"key:({keys})", limit=len(olids), fields=fields) or {}
        return {
            str(doc.get("key", "")).removeprefix("/works/"): doc for doc in body.get("docs", [])
        }

    def editions(self, isbns: list[str]) -> dict[str, Edition]:
        """The edition behind each ISBN that Open Library knows."""
        if not isbns:
            return {}
        keys = ",".join(f"ISBN:{isbn}" for isbn in isbns)
        body = self._json("/api/books", bibkeys=keys, jscmd="details", format="json") or {}
        found = {}
        for key, value in body.items():
            details = value.get("details") or {}
            works = details.get("works") or [{}]
            work = str(works[0].get("key", "")).removeprefix("/works/")
            if WORK_ID.fullmatch(work):
                covers = [c for c in details.get("covers") or [] if isinstance(c, int) and c > 0]
                found[key.removeprefix("ISBN:")] = Edition(
                    work=work,
                    title=details.get("title") or "",
                    authors=[a["name"] for a in details.get("authors") or [] if a.get("name")],
                    cover=covers[0] if covers else None,
                )
        return found

    def work(self, olid: str) -> Work | None:
        for _ in range(3):
            body = self._json(f"/works/{olid}.json")
            if not body:
                return None
            moved = str(body.get("location", "")).removeprefix("/works/")
            if not WORK_ID.fullmatch(moved):
                break
            olid = moved  # Open Library merged this work into another.
        if not body.get("title"):
            return None
        covers = [c for c in body.get("covers") or [] if isinstance(c, int) and c > 0]
        return Work(olid, body["title"], tidy_description(body.get("description")), covers)

    def edition_covers(self, olid: str) -> list[tuple[int, str]]:
        """(cover ID, language code) for every edition that has a cover."""
        body = self._json(f"/works/{olid}/editions.json", limit=500) or {}
        editions = body.get("entries", [])
        found: dict[int, str] = {}
        for edition in editions:
            languages = edition.get("languages") or [{}]
            language = str(languages[0].get("key", "")).removeprefix("/languages/")
            for cover in edition.get("covers") or []:
                if isinstance(cover, int) and cover > 0:
                    found.setdefault(cover, language)
        if not found:
            # The same edition can be recorded twice, with the cover only on the
            # other copy. Its ISBN finds that one.
            isbns = [i for e in editions for i in (e.get("isbn_13") or e.get("isbn_10") or [])[:1]]
            for isbn in isbns[:5]:
                if cover := self._cover_by_isbn(isbn):
                    return [(cover, "")]
        return list(found.items())

    def _cover_by_isbn(self, isbn: str) -> int | None:
        if not re.fullmatch(r"[\dXx]{10,13}", isbn):
            return None
        self._wait_turn()  # These lookups are limited to 100 every 5 minutes.
        try:
            answer = self.http.get(f"{COVERS}/b/isbn/{isbn}.json", follow_redirects=False)
        except httpx2.TransportError:
            return None
        match = re.search(r"/b/id/([1-9]\d*)\.json", answer.headers.get("location", ""))
        return int(match[1]) if match else None

    def cover(self, cover_id: int, size: str) -> bytes | None:
        """A JPEG, or None if there is no such cover."""
        url = f"{COVERS}/b/id/{cover_id}-{size}.jpg"
        for _ in range(2):
            try:
                with self.http.stream("GET", url, params={"default": "false"}) as answer:
                    if answer.status_code == 404:
                        return None
                    if answer.status_code != 200:
                        continue
                    data = b""
                    for chunk in answer.iter_bytes():
                        data += chunk
                        if len(data) > MAX_COVER_BYTES:
                            return None
                    return data if data.startswith(b"\xff\xd8") else None
            except httpx2.TransportError:
                continue
        raise Unavailable(url)
