"""The web app: every page and every button."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from collections.abc import Iterator
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Annotated
from urllib.parse import parse_qs, quote, unquote, urlsplit

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import security, shelves
from .archive import keep_backing_up
from .catalog import Catalog, library_languages
from .config import Config
from .db import connect, migrate
from .genres import GENRES
from .goodreads import NotAnExport, read_export
from .importer import Importer, begin, progress
from .openlibrary import WORK_ID, OpenLibrary, Unavailable

HERE = Path(__file__).parent
COOKIE = "betterreads_session"
CAME_FROM = "betterreads_came_from"
DEVICE = "betterreads_device"
BROWSING = {"/", "/search", "/shelves", "/log", "/log/community", "/import"}
MAX_BODY = 15_000_000  # Only for the two forms that send a file.
MAX_FORM = 1_000_000
MAX_STRANGER_FORM = 10_000
MAX_REVIEW = 20_000
USERNAME = re.compile(r"[A-Za-z0-9_.-]{2,30}")
log = logging.getLogger("betterreads")

HEADERS = {
    # Pages can load nothing from any other site.
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data: blob:; object-src 'none'; "
    "base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
    "Referrer-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
    "X-Robots-Tag": "noindex",
}


class SignInNeeded(Exception):
    pass


def get_db(request: Request) -> Iterator[sqlite3.Connection]:
    db = connect(request.app.state.config.database)
    try:
        yield db
    finally:
        db.close()


Db = Annotated[sqlite3.Connection, Depends(get_db)]


def get_reader(request: Request, db: Db) -> sqlite3.Row:
    token = request.cookies.get(COOKIE)
    reader = security.reader_for(db, token) if token else None
    if reader is None:
        raise SignInNeeded
    return reader


Reader = Annotated[sqlite3.Row, Depends(get_reader)]


def get_book(request: Request, key: str, db: Db, reader: Reader) -> sqlite3.Row:
    book = request.app.state.catalog.book(db, key, reader["id"])
    if book is None:
        raise HTTPException(404)
    return book


Book = Annotated[sqlite3.Row, Depends(get_book)]
Text = Annotated[str, Form()]


async def whole_form(request: Request) -> FormData:
    return await request.form(max_files=0, max_fields=5000)


def is_https(request: Request) -> bool:
    # Tailscale and other proxies end HTTPS and say so in this header.
    return request.headers.get("x-forwarded-proto", request.url.scheme) == "https"


def proxied_address(request: Request) -> str:
    """The visitor's address as Tailscale reports it. Used only to limit sign-ins."""
    return request.headers.get("x-forwarded-for", "").split(",")[-1].strip()


def cross_site(request: Request) -> bool:
    """Whether a form was sent from some other website."""
    site = request.headers.get("sec-fetch-site")
    if site:
        return site not in ("same-origin", "none")
    origin = request.headers.get("origin")
    return origin is not None and urlsplit(origin).netloc != request.headers.get("host")


def is_signed_in(request: Request) -> bool:
    token = request.cookies.get(COOKIE)
    if not token:
        return False
    db = connect(request.app.state.config.database)
    try:
        return security.reader_for(db, token) is not None
    finally:
        db.close()


def go(path: str) -> RedirectResponse:
    return RedirectResponse(path, status_code=303)


def local_path(path: str) -> str:
    """Only ever send someone on to a page of this site."""
    return path if re.match(r"/(?![/\\])[^\x00-\x1f\\]*$", path) else "/"


def browsed_page(request: Request) -> str | None:
    """The list or search that a book was opened from, if it was one of ours."""
    came = urlsplit(request.headers.get("referer", ""))
    listed = came.path in BROWSING or came.path.startswith("/log/year/")
    if came.netloc != request.headers.get("host") or not listed:
        return None
    if "for" in parse_qs(came.query):
        return None  # Finding the match for a book, which is over once it's found.
    return came.path + (f"?{came.query}" if came.query else "")


def way_back(request: Request) -> str:
    """Where the reader was before they opened a book."""
    return local_path(unquote(request.cookies.get(CAME_FROM, "/")))


def cover_url(book: sqlite3.Row, size: str = "M") -> str | None:
    """The cover this reader chose, or the usual one."""
    fields = book.keys()
    if "upload" in fields and book["upload"]:
        return f"/uploads/{book['upload']}"
    chosen = book["chosen_id"] if "chosen_id" in fields else None
    cover = chosen or book["cover_id"]
    return f"/covers/{cover}-{size}.jpg" if cover else None


def stamp(day: str) -> str:
    if len(day) == 4:
        return day  # Only the year is known.
    return date.fromisoformat(day).strftime("%d %b %Y").upper()


def year_name(year: int) -> str:
    return str(year) if year > 0 else f"{-year} BC"


templates = Jinja2Templates(directory=HERE / "templates")
templates.env.globals.update(cover_url=cover_url, statuses=shelves.STATUSES)
templates.env.filters.update(
    authors=lambda value: ", ".join(json.loads(value) if isinstance(value, str) else value),
    stamp=stamp,
    year=year_name,
    # One of six cloth colors for a book without a cover, always the same one.
    cloth=lambda title: sum(map(ord, title)) % 6,
    # How far to shrink the title on that cover, so its longest word fits on a line.
    long_word=lambda title: min(3, max(0, (max(map(len, title.split()), default=0) - 8) // 2)),
    stars=lambda half: f"{half / 2:g}",
)


def page(request: Request, name: str, http_status: int = 200, /, **context) -> HTMLResponse:
    return templates.TemplateResponse(request, name, context, status_code=http_status)


def create_app(config: Config | None = None, open_library: OpenLibrary | None = None) -> FastAPI:
    config = config or Config.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        migrate(config.database)
        app.state.catalog = Catalog(config, open_library or OpenLibrary(config.contact))
        db = connect(config.database)
        try:
            if code := security.first_run_invite(db):
                log.warning("Nobody has an account yet. Create yours at /join/%s", code)
        finally:
            db.close()
        backups = keep_backing_up(
            app.state.catalog.archive, config.database, config.uploads_dir
        )
        app.state.importer = Importer(app.state.catalog)
        app.state.importer.start()
        yield
        app.state.importer.stop()
        backups.set()
        app.state.catalog.open_library.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.config = config
    app.state.sign_ins = security.SignInLimit()
    app.state.password_changes = security.AttemptLimit()
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.method not in ("GET", "HEAD"):
            length = request.headers.get("content-length", "")
            if cross_site(request):
                return Response("This form was sent from another site.", 403)
            if not length.isdigit():
                return Response("The size of the form is missing.", 411)
            path = request.url.path
            sends_file = path == "/import" or path.endswith("/covers/upload")
            limit = MAX_BODY if sends_file else MAX_FORM
            if path == "/login" or path.startswith("/join/"):
                limit = MAX_STRANGER_FORM
            elif not await run_in_threadpool(is_signed_in, request):
                # Checked again by each page. Here, it saves reading a stranger's file.
                return go("/login")
            if int(length) > limit:
                return page(
                    request, "error.html", 413, title="That’s too big",
                    detail="Choose a file under 15 MB." if sends_file
                    else "Go back and shorten what you typed.",
                )  # fmt: skip
        response = await call_next(request)
        response.headers.update(HEADERS)
        if not request.url.path.startswith(("/static/", "/covers/", "/uploads/")):
            response.headers["Cache-Control"] = "no-store"
        elif request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.exception_handler(SignInNeeded)
    def sign_in_needed(request: Request, _):
        path = request.url.path
        if request.url.query:
            path += "?" + request.url.query
        plain = request.method != "GET" or path == "/"
        return go("/login" if plain else f"/login?next={quote(path)}")

    @app.exception_handler(Unavailable)
    def unavailable(request: Request, _):
        return page(
            request,
            "error.html",
            503,
            title="Open Library isn’t answering",
            detail="Your shelves still work. Try this again in a minute.",
        )

    @app.exception_handler(StarletteHTTPException)
    def http_error(request: Request, error: StarletteHTTPException):
        missing = error.status_code == 404
        return page(
            request,
            "error.html",
            error.status_code,
            title="There’s nothing here" if missing else "That didn’t work",
            detail="The link may be old, or the book may have been removed."
            if missing
            else "Go back and try again.",
        )

    add_account_routes(app)
    add_book_routes(app)
    return app


def add_account_routes(app: FastAPI) -> None:
    def remember_device(request: Request, response: Response, db, reader_id: int) -> None:
        response.set_cookie(
            DEVICE,
            security.device_mark(db, reader_id),
            max_age=2 * security.SESSION_SECONDS,
            httponly=True,
            samesite="lax",
            secure=is_https(request),
        )

    def signed_in(request: Request, db: sqlite3.Connection, reader_id: int, to: str) -> Response:
        response = go(to)
        response.set_cookie(
            COOKIE,
            security.start_session(db, reader_id),
            max_age=security.SESSION_SECONDS,
            httponly=True,
            samesite="lax",
            secure=is_https(request),
        )
        remember_device(request, response, db, reader_id)
        return response

    @app.get("/healthz")
    def health(db: Db):
        db.execute("SELECT 1 FROM readers LIMIT 1")
        return Response("ok")

    @app.get("/login")
    def login_page(request: Request, next: str = "/"):
        return page(request, "login.html", next=local_path(next))

    @app.post("/login")
    def login(
        request: Request, db: Db, username: Text = "", password: Text = "", next: Text = "/"
    ):
        username = username.strip()
        limit = request.app.state.sign_ins
        known = security.knows_device(db, username, request.cookies.get(DEVICE, ""))
        attempt = (username, proxied_address(request), known)
        if not limit.take(*attempt):
            error, status = "Too many attempts. Wait 15 minutes, then try again.", 429
        elif reader_id := security.sign_in(db, username, password):
            limit.clear(*attempt)
            return signed_in(request, db, reader_id, local_path(next))
        else:
            error, status = "That username and password don’t match.", 401
        return page(
            request, "login.html", status, next=local_path(next), username=username, error=error
        )

    @app.post("/logout")
    def logout(request: Request, db: Db):
        token = request.cookies.get(COOKIE, "")
        response = go("/login")
        if reader := security.reader_for(db, token):
            remember_device(request, response, db, reader["id"])
        security.end_session(db, token)
        response.delete_cookie(COOKIE)
        response.delete_cookie(CAME_FROM)
        return response

    @app.get("/join/{code}")
    def join_page(request: Request, db: Db, code: str):
        invite = security.open_invite(db, code)
        return page(request, "join.html", 200 if invite else 404, code=code, invite=invite)

    @app.post("/join/{code}")
    def join(
        request: Request,
        db: Db,
        code: str,
        username: Text = "",
        display_name: Text = "",
        password: Text = "",
    ):
        invite = security.open_invite(db, code)
        username, display_name = username.strip(), display_name.strip()[:60]
        error = None
        if invite is None:
            return page(request, "join.html", 404, code=code, invite=None)
        if not USERNAME.fullmatch(username):
            error = "Use 2 to 30 letters, numbers, dots, dashes or underscores for the username."
        elif error := password_problem(password):
            pass
        else:
            try:
                reader_id = security.join(db, code, username, display_name or username, password)
            except sqlite3.IntegrityError:
                error = "Someone already has that username."
            else:
                if reader_id is None:
                    return page(request, "join.html", 404, code=code, invite=None)
                return signed_in(request, db, reader_id, "/")
        return page(
            request, "join.html", 422, code=code, invite=invite, error=error,
            username=username, display_name=display_name,
        )  # fmt: skip

    def account(request: Request, db, reader, status: int = 200, **context) -> HTMLResponse:
        readers = db.execute(
            "SELECT username, display_name, is_owner FROM readers ORDER BY id"
        ).fetchall()
        private = db.execute(
            "SELECT count(*) FROM reviews WHERE reader_id = ? AND NOT shared "
            "AND (half_stars IS NOT NULL OR body <> '')",
            (reader["id"],),
        ).fetchone()[0]
        return page(
            request, "you.html", status, reader=reader, readers=readers, private=private, **context
        )

    @app.get("/you")
    def you(request: Request, db: Db, reader: Reader, saved: str = ""):
        return account(request, db, reader, saved=saved)

    @app.post("/you/activity")
    def share_activity(db: Db, reader: Reader, show: Text = ""):
        with db:
            db.execute(
                "UPDATE readers SET shows_activity = ? WHERE id = ?", (bool(show), reader["id"])
            )
        return go("/you?saved=activity#activity")

    @app.post("/you/share-reviews")
    def share_reviews(db: Db, reader: Reader):
        with db:
            db.execute("UPDATE reviews SET shared = 1 WHERE reader_id = ?", (reader["id"],))
        return go("/you?saved=reviews#activity")

    @app.post("/you/password")
    def change_password(
        request: Request, db: Db, reader: Reader, current: Text = "", password: Text = ""
    ):
        limit = request.app.state.password_changes
        if not limit.take(reader["username"]):
            error = "Too many attempts. Wait 15 minutes, then try again."
        elif not security.sign_in(db, reader["username"], current):
            error = "Your current password isn’t right."
        elif not (error := password_problem(password)):
            limit.clear(reader["username"])
            security.set_password(db, reader["id"], password)
            return signed_in(request, db, reader["id"], "/you?saved=password")
        return account(request, db, reader, 422, error=error)

    @app.post("/invites")
    def invite(request: Request, db: Db, reader: Reader):
        if not reader["is_owner"]:
            raise HTTPException(403)
        scheme = "https" if is_https(request) else "http"
        link = f"{scheme}://{request.headers.get('host')}/join/{security.create_invite(db)}"
        return account(request, db, reader, invite_link=link)


def password_problem(password: str) -> str | None:
    if len(password) < security.MIN_PASSWORD:
        return f"Use at least {security.MIN_PASSWORD} characters for the password."
    if len(password) > security.MAX_PASSWORD:
        return f"Use at most {security.MAX_PASSWORD} characters for the password."
    return None


def add_book_routes(app: FastAPI) -> None:
    @app.get("/")
    def home(request: Request, db: Db, reader: Reader):
        return page(
            request,
            "home.html",
            counts=shelves.counts(db, reader["id"]),
            reading=shelves.on_shelf(db, reader["id"], "reading"),
            want=shelves.on_shelf(db, reader["id"], "want"),
            finished=shelves.finished(db, reader["id"])[:3],
        )

    @app.get("/shelves")
    def shelves_page(request: Request, db: Db, reader: Reader, status: str = "want"):
        if status not in shelves.STATUSES:
            raise HTTPException(404)
        return page(
            request, "shelves.html", status=status, counts=shelves.counts(db, reader["id"]),
            groups=shelves.by_genre(db, reader["id"], status),
        )  # fmt: skip

    @app.get("/log")
    def reading_log(request: Request, db: Db, reader: Reader):
        years = shelves.by_year(shelves.finished(db, reader["id"]))
        gave_up = shelves.on_shelf(db, reader["id"], "abandoned")
        latest = next((year for year in years if year), None)
        summary = shelves.year_in_books(years[latest], {}) if latest else None
        return page(
            request, "log.html", years=years, gave_up=gave_up, latest=latest, summary=summary
        )

    @app.get("/log/year/{year}")
    def year_page(request: Request, db: Db, reader: Reader, year: str):
        years = shelves.by_year(shelves.finished(db, reader["id"]))
        undated = len(years.pop("", []))
        if year not in years:
            raise HTTPException(404)
        order = list(years)
        place = order.index(year)
        return page(
            request, "year.html", year=year, entries=years[year], undated=undated,
            summary=shelves.year_in_books(years[year], shelves.chosen_genres(db, reader["id"])),
            later=order[place - 1] if place else None,
            earlier=order[place + 1] if place + 1 < len(order) else None,
        )  # fmt: skip

    @app.get("/log/community")
    def community(request: Request, db: Db, reader: Reader):
        return page(
            request, "community.html", hidden=not reader["shows_activity"],
            reading=shelves.community_reading(db, reader["id"]),
            finished=shelves.community_finished(db, reader["id"]),
        )  # fmt: skip

    @app.get("/log/years")
    def years_page(request: Request, db: Db, reader: Reader):
        undated = [e for e in shelves.finished(db, reader["id"]) if not e["finished_on"]]
        return page(request, "years.html", reader=reader, undated=undated)

    @app.post("/log/years")
    def save_years(db: Db, reader: Reader, form: Annotated[FormData, Depends(whole_form)]):
        """Set the year finished for many undated books at once."""
        try:
            years = [
                (shelves.read_day("", str(year), True), int(reading_id))
                for reading_id, year in form.multi_items()
                if year
            ]
        except ValueError:
            raise HTTPException(422) from None
        with db:
            db.executemany(
                "UPDATE readings SET finished_on = ? WHERE id = ? AND reader_id = ? "
                "AND finished_on IS NULL",
                [(year, reading_id, reader["id"]) for year, reading_id in years],
            )
        return go("/log")

    @app.get("/search")
    def search(
        request: Request, db: Db, reader: Reader, q: str = "", source: str = "", part: str = "",
        replacing: Annotated[str, Query(alias="for")] = "",
    ):  # fmt: skip
        catalog: Catalog = request.app.state.catalog
        q = q.strip()[:200]
        hits, local, failed = [], catalog.index.installed, False
        if q:
            try:
                hits, local = catalog.search(q, everywhere=source == "openlibrary")
            except Unavailable:
                failed = True
        mine = {
            row["book_key"]: row["status"]
            for row in db.execute(
                "SELECT book_key, status FROM shelf WHERE reader_id = ?", (reader["id"],)
            )
        }
        # Set when the reader is finding the real book for one they added by hand.
        own = db.execute(
            "SELECT key, title FROM books WHERE key = ? AND added_by = ?", (replacing, reader["id"])
        ).fetchone()
        pattern = "%" + re.sub(r"([\\%_])", r"\\\1", q) + "%"
        by_hand = db.execute(
            "SELECT * FROM books WHERE added_by = ? AND (title LIKE ? ESCAPE '\\' "
            "OR authors LIKE ? ESCAPE '\\') LIMIT 5",
            (reader["id"], pattern, pattern),
        ).fetchall()
        return page(
            request, "_results.html" if part else "search.html", q=q, hits=hits, local=local,
            failed=failed, mine=mine, by_hand=by_hand if q and not own else [], replacing=own,
            installed=catalog.index.installed,
        )  # fmt: skip

    @app.get("/add")
    def add_page(request: Request, reader: Reader, title: str = ""):
        return page(request, "add.html", title=title[:300])

    @app.post("/add")
    def add(
        request: Request, db: Db, reader: Reader, title: Text = "", authors: Text = "", year: Text = ""
    ):
        title = title.strip()[:300]
        if not title:
            return page(request, "add.html", 422, error="Give the book a title.", authors=authors, year=year)  # fmt: skip
        names = [n.strip()[:100] for n in authors.split(",") if n.strip()][:10]
        published = int(year) if re.fullmatch(r"[0-9]{1,4}", year.strip()) else None
        with db:
            key = request.app.state.catalog.own_book(db, reader["id"], title, names, published)
        return go(f"/book/{key}")

    @app.get("/book/{key}")
    def book_page(request: Request, db: Db, reader: Reader, book: Book):
        key, me = book["key"], (reader["id"], book["key"])
        if key != request.path_params["key"]:
            return go(f"/book/{key}")  # Open Library merged two records.
        choice = db.execute(
            "SELECT cover_id AS chosen_id, upload, NULL AS cover_id FROM cover_choices "
            "WHERE reader_id = ? AND book_key = ?",
            me,
        ).fetchone()
        entry = db.execute(
            "SELECT status FROM shelf WHERE reader_id = ? AND book_key = ?", me
        ).fetchone()
        readings = db.execute(
            "SELECT * FROM readings WHERE reader_id = ? AND book_key = ? ORDER BY id DESC", me
        ).fetchall()
        review = db.execute(
            "SELECT * FROM reviews WHERE reader_id = ? AND book_key = ?", me
        ).fetchone()
        others = db.execute(
            "SELECT display_name, half_stars, body, spoiler FROM reviews "
            "JOIN readers ON readers.id = reader_id WHERE book_key = ? AND shared "
            "AND reader_id <> ? AND (half_stars IS NOT NULL OR body <> '') ORDER BY display_name",
            (key, reader["id"]),
        ).fetchall()
        chosen = db.execute(
            "SELECT genre FROM genre_choices WHERE reader_id = ? AND book_key = ?", me
        ).fetchone()
        response = page(
            request, "book.html", reader=reader, genres=GENRES, chosen_genre=chosen["genre"] if chosen else None,
            usual_genre=shelves.genres(db, reader["id"]).get(key), book=book, status=entry["status"] if entry else None,
            cover=cover_url(choice or book, "L"), readings=readings, review=review, others=others,
        )  # fmt: skip
        if came_from := browsed_page(request):
            # Kept until the browser closes, to go back there after a review.
            response.set_cookie(
                CAME_FROM, quote(came_from), httponly=True, samesite="lax", secure=is_https(request)
            )
        return response

    @app.get("/book/{key}/card")
    def card(request: Request, db: Db, reader: Reader, book: Book, saved: bool = False):
        """A picture of the reader's own review, drawn by card.js on their device."""
        me = (reader["id"], book["key"])
        choice = db.execute(
            "SELECT cover_id AS chosen_id, upload, NULL AS cover_id FROM cover_choices "
            "WHERE reader_id = ? AND book_key = ?",
            me,
        ).fetchone()
        review = db.execute(
            "SELECT half_stars, body, spoiler FROM reviews WHERE reader_id = ? AND book_key = ? "
            "AND (half_stars IS NOT NULL OR body <> '')",
            me,
        ).fetchone()
        finished = db.execute(
            "SELECT finished_on FROM readings JOIN shelf USING (reader_id, book_key) "
            "WHERE reader_id = ? AND book_key = ? AND finished_on IS NOT NULL "
            "AND status <> 'abandoned' ORDER BY readings.id DESC",
            me,
        ).fetchone()
        covers = [cover_url(choice or book, size) for size in ("L", "M")]
        return page(
            request, "card.html", book=book, review=review, back=way_back(request) if saved else None,
            finished=finished["finished_on"] if finished else None,
            covers=list(dict.fromkeys(url for url in covers if url)),
        )  # fmt: skip

    @app.post("/book/{key}/match")
    def match(request: Request, db: Db, reader: Reader, book: Book, olid: Text = ""):
        """Swap a book the reader added by hand for the same one on Open Library."""
        if book["added_by"] != reader["id"] or not WORK_ID.fullmatch(olid):
            raise HTTPException(422)
        found = request.app.state.catalog.book(db, olid, reader["id"])
        if found is None:
            raise HTTPException(404)
        upload = db.execute(
            "SELECT upload FROM cover_choices WHERE book_key = ?", (book["key"],)
        ).fetchone()
        with db:
            shelves.replace_book(db, book["key"], found["key"])
        request.app.state.importer.wake()
        if upload and upload["upload"]:
            name = upload["upload"]
            if not db.execute("SELECT 1 FROM cover_choices WHERE upload = ?", (name,)).fetchone():
                (request.app.state.config.uploads_dir / name).unlink(missing_ok=True)
        return go(f"/book/{found['key']}")

    @app.get("/import")
    def import_page(request: Request, db: Db, reader: Reader):
        return page(request, "import.html", work=progress(db, reader["id"]))

    @app.post("/import")
    def import_library(
        request: Request, db: Db, reader: Reader, export: Annotated[UploadFile, File()]
    ):
        try:
            entries = read_export(export.file.read())
        except NotAnExport:
            entries = []
        if not entries:
            return page(
                request, "import.html", 422, work=progress(db, reader["id"]),
                error="That isn’t a Goodreads export with books in it. Choose the file "
                "called goodreads_library_export.csv, just as Goodreads made it.",
            )  # fmt: skip
        if begin(db, reader["id"], entries):
            request.app.state.importer.wake()
        return go("/import")

    @app.post("/book/{key}/shelf")
    def move(request: Request, db: Db, reader: Reader, book: Book, status: Text = "", today: Text = ""):
        if status == "remove":
            shelves.remove(db, reader["id"], book["key"])
        elif status in shelves.STATUSES:
            day = shelves.reader_today(today)
            shelves.set_status(db, reader["id"], book["key"], status, day)
            request.app.state.importer.wake()  # To look up its genre.
            if status == "reading":
                return go("/")  # The list of what they're in the middle of.
        else:
            raise HTTPException(422)
        return go(f"/book/{book['key']}")

    @app.post("/book/{key}/genre")
    def choose_genre(db: Db, reader: Reader, book: Book, genre: Text = ""):
        me = (reader["id"], book["key"])
        if genre and genre not in GENRES:
            raise HTTPException(422)
        with db:
            db.execute("DELETE FROM genre_choices WHERE reader_id = ? AND book_key = ?", me)
            if genre:
                db.execute("INSERT INTO genre_choices VALUES (?, ?, ?)", (*me, genre))
        return go(f"/book/{book['key']}?saved=genre#genre")

    @app.post("/book/{key}/rating")
    def rate(request: Request, db: Db, reader: Reader, book: Book, half_stars: Text = ""):
        if not re.fullmatch(r"[1-9]|10|", half_stars):
            raise HTTPException(422)
        with db:
            db.execute(
                "INSERT INTO reviews (reader_id, book_key, half_stars, shared) VALUES (?, ?, ?, 1) "
                "ON CONFLICT DO UPDATE SET half_stars = excluded.half_stars",
                (reader["id"], book["key"], int(half_stars) if half_stars else None),
            )
        if "x-autosave" in request.headers:
            return Response(status_code=204)
        return go(f"/book/{book['key']}")

    @app.post("/book/{key}/review")
    def review(
        request: Request, db: Db, reader: Reader, book: Book, body: Text = "", spoiler: Text = "", shared: Text = ""
    ):
        body = body.replace("\r\n", "\n").strip()[:MAX_REVIEW]
        with db:
            before = db.execute(
                "SELECT body FROM reviews WHERE reader_id = ? AND book_key = ?",
                (reader["id"], book["key"]),
            ).fetchone()
            db.execute(
                "INSERT INTO reviews (reader_id, book_key, body, spoiler, shared) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT DO UPDATE SET body = excluded.body, "
                "spoiler = excluded.spoiler, shared = excluded.shared",
                (reader["id"], book["key"], body, bool(spoiler), bool(shared)),
            )
        if body and body != (before["body"] if before else ""):
            return go(f"/book/{book['key']}/card?saved=1")  # Asks whether to share it.
        return go(way_back(request))

    @app.post("/book/{key}/readings/{reading_id}")
    def change_dates(
        db: Db, reader: Reader, book: Book, reading_id: int,
        started: Text = "", started_year: Text = "", started_year_only: Text = "",
        finished: Text = "", finished_year: Text = "", finished_year_only: Text = "",
    ):  # fmt: skip
        try:
            start = shelves.read_day(started, started_year, bool(started_year_only))
            finish = shelves.read_day(finished, finished_year, bool(finished_year_only))
        except ValueError:
            raise HTTPException(422) from None
        start, finish = shelves.in_order(start, finish)
        with db:
            db.execute(
                "UPDATE readings SET started_on = ?, finished_on = ? "
                "WHERE id = ? AND reader_id = ? AND book_key = ?",
                (start, finish, reading_id, reader["id"], book["key"]),
            )
        return go(f"/book/{book['key']}")

    @app.get("/book/{key}/covers")
    def covers_page(request: Request, db: Db, reader: Reader, book: Book):
        languages = library_languages(request.headers.get("accept-language", ""))
        failed = False
        try:
            covers = request.app.state.catalog.covers(db, book, languages)
        except Unavailable:
            covers, failed = [], True
        choice = db.execute(
            "SELECT cover_id, upload FROM cover_choices WHERE reader_id = ? AND book_key = ?",
            (reader["id"], book["key"]),
        ).fetchone()
        return page(
            request, "covers.html", book=book, covers=covers, failed=failed, choice=choice,
            current=choice["cover_id"] if choice else book["cover_id"],
        )  # fmt: skip

    def choose(request, db, reader, book, cover_id: int | None, upload: str | None) -> Response:
        me = (reader["id"], book["key"])
        with db:
            old = db.execute(
                "SELECT upload FROM cover_choices WHERE reader_id = ? AND book_key = ?", me
            ).fetchone()
            db.execute(
                "INSERT INTO cover_choices VALUES (?, ?, ?, ?) ON CONFLICT (reader_id, book_key) "
                "DO UPDATE SET cover_id = excluded.cover_id, upload = excluded.upload",
                (*me, cover_id, upload),
            )
        if old and old["upload"]:
            (request.app.state.config.uploads_dir / old["upload"]).unlink(missing_ok=True)
        return go(f"/book/{book['key']}")

    @app.post("/book/{key}/covers")
    def choose_cover(request: Request, db: Db, reader: Reader, book: Book, cover_id: Text = ""):
        if not re.fullmatch(r"[1-9][0-9]{0,11}", cover_id):
            raise HTTPException(422)
        return choose(request, db, reader, book, int(cover_id), None)

    @app.post("/book/{key}/covers/upload")
    def upload_cover(
        request: Request, db: Db, reader: Reader, book: Book, image: Annotated[UploadFile, File()]
    ):
        try:
            name = request.app.state.catalog.save_upload(image.file.read())
        except ValueError:
            return page(
                request, "error.html", 422, title="That image couldn’t be read",
                detail="Try a JPEG, PNG or WebP file.",
            )  # fmt: skip
        return choose(request, db, reader, book, None, name)

    # Covers of a given ID never change, so browsers may keep them.
    KEEP = {"Cache-Control": "private, max-age=31536000, immutable"}

    @app.get("/covers/{cover_id}-{size}.jpg")
    def cover(request: Request, reader: Reader, cover_id: int, size: str):
        if size not in ("M", "L") or not 0 < cover_id < 10**12:
            raise HTTPException(404)
        try:
            image = request.app.state.catalog.cover_image(cover_id, size)
        except Unavailable:
            return Response(status_code=503)
        if image is None:
            return Response(status_code=404)
        return Response(image, media_type="image/jpeg", headers=KEEP)

    @app.get("/uploads/{name}")
    def upload(request: Request, db: Db, reader: Reader, name: str):
        mine = db.execute(
            "SELECT 1 FROM cover_choices WHERE upload = ? AND reader_id = ?", (name, reader["id"])
        ).fetchone()
        if not mine:
            raise HTTPException(404)
        path = request.app.state.config.uploads_dir / name
        return FileResponse(path, media_type="image/jpeg", headers=KEEP)
