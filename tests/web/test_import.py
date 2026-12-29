import csv
import io
import sqlite3
import time

import pytest

from betterreads.web import db as database
from betterreads.web.db import connect, migrate
from betterreads.web.goodreads import Entry, NotAnExport, best_match, read_export, search_words
from betterreads.web.openlibrary import Hit

from .conftest import picture

COLUMNS = (
    "Book Id,Title,Author,Author l-f,Additional Authors,ISBN,ISBN13,My Rating,Average Rating,"
    "Publisher,Binding,Number of Pages,Year Published,Original Publication Year,Date Read,"
    "Date Added,Bookshelves,Bookshelves with positions,Exclusive Shelf,My Review,Spoiler,"
    "Private Notes,Read Count,Owned Copies"
).split(",")
PIRANESI = {
    "Title": "Piranesi",
    "Author": "Susanna  Clarke",
    "ISBN13": '="9780000000001"',
    "ISBN": '=""',
    "My Rating": "4",
    "Date Read": "2021/03/09",
    "Date Added": "2021/01/02",
    "Exclusive Shelf": "read",
    "My Review": 'Lost <i>statues</i>,<br/><br/>&amp; tides. "Lovely"',
}
UNKNOWN = {
    "Title": "Nothing Like It (Obscure, #2)",
    "Author": "A. Nobody",
    "My Rating": "0",
    "Exclusive Shelf": "to-read",
    "My Review": "A gift",
}


def export(*rows) -> bytes:
    out = io.StringIO()
    writer = csv.DictWriter(out, COLUMNS, restval="")
    writer.writeheader()
    writer.writerows(rows)
    return b"\xef\xbb\xbf" + out.getvalue().encode()


def send(owner, *rows):
    answer = owner.post("/import", files={"export": ("x.csv", export(*rows), "text/csv")})
    assert answer.status_code == 200
    return settle(owner)


def settle(owner):
    for _ in range(200):
        text = owner.get("/import").text
        if "Done." in text:
            return text
        time.sleep(0.02)
    raise AssertionError("the import did not finish")


def query(owner, sql):
    db = connect(owner.app.state.config.database)
    try:
        return [tuple(r) for r in db.execute(sql)]
    finally:
        db.close()


def test_reading_the_file():
    [entry] = read_export(export(PIRANESI))
    assert entry.isbns == ["9780000000001"] and entry.half_stars == 8
    assert (entry.finished_on, entry.added_on) == ("2021-03-09", "2021-01-02")
    assert entry.review == 'Lost statues,\n\n& tides. "Lovely"'
    own = [
        {**UNKNOWN, "Exclusive Shelf": "DNF"},
        {**UNKNOWN, "Exclusive Shelf": "beach", "My Rating": "3"},
        {**UNKNOWN, "Exclusive Shelf": "beach", "My Review": "<spoiler>He dies</spoiler>"},
    ]
    entries = read_export(export(*own))
    assert [e.status for e in entries] == ["abandoned", "read", "want"]
    assert [e.spoiler for e in entries] == [False, False, True]


def test_ratings_as_decimals_and_ancient_books():
    ratings = {"0": None, "0.0": None, "5.0": 10, "4": 8, "4.5": 9, "": None, "x": None}
    rows = [{**PIRANESI, "My Rating": r, "Original Publication Year": "-800"} for r in ratings]
    entries = read_export(export(*rows))
    assert [e.half_stars for e in entries] == list(ratings.values())
    assert entries[0].year == -800


def test_a_later_export_completes_a_vague_date(owner):
    send(owner, {**PIRANESI, "Date Read": ""})
    form = {"finished_year": "2021", "finished_year_only": "1"}
    for data in ({}, form):
        owner.post("/book/OL1W/readings/1", data=data)
        send(owner, PIRANESI)
        assert query(owner, "SELECT finished_on FROM readings") == [("2021-03-09",)]
    send(owner, {**PIRANESI, "Date Read": "2023/01/01"})
    assert query(owner, "SELECT COUNT(*) FROM readings") == [(2,)]


def test_no_date_is_made_up_and_the_to_read_order_is_kept(owner):
    rows = [
        {
            **UNKNOWN,
            "Title": f"Nothing {place}",
            "Date Added": "2026/01/05",
            "Bookshelves with positions": f"to-read (#{place})",
        }
        for place in (3, 1, 2)
    ]
    send(owner, {**PIRANESI, "Date Read": ""}, *rows)
    assert query(owner, "SELECT started_on, finished_on FROM readings") == [(None, None)]
    home = owner.get("/").text
    places = [home.index(f'aria-label="Nothing {n}"') for n in (1, 2, 3)]
    assert places == sorted(places, reverse=True), "the last one added comes first"


@pytest.mark.parametrize("data", [b"", b"a,b\n1,2", picture(), b"\xff\xfe\x00"])
def test_other_files_are_refused(owner, data):
    with pytest.raises(NotAnExport):
        read_export(data)
    answer = owner.post("/import", files={"export": ("x.csv", data)})
    assert answer.status_code == 422 and "isn’t a Goodreads export" in answer.text


def test_import_keeps_everything_and_lists_misses(owner):
    page = send(owner, PIRANESI, UNKNOWN)
    assert "1 of 2 books are linked" in page and "Nothing Like It" in page
    book = owner.get("/book/OL1W").text
    assert "09 MAR 2021" in book and "Lost statues" in book
    assert "/covers/12-L.jpg" in book, "the cover of the edition they own"
    assert "Nothing Like It" in owner.get("/").text
    assert query(owner, "SELECT shared FROM reviews") == [(0,), (0,)]


def test_a_wrong_isbn_is_caught(owner):
    other = {**PIRANESI, "Title": "Nothing Real", "Author": "B. Else", "ISBN13": "9780000000002"}
    page = send(owner, other)
    assert "0 of 1 books are linked" in page


def test_import_never_overwrites_and_can_be_repeated(owner):
    owner.post("/book/OL1W/shelf", data={"status": "reading"})
    owner.post("/book/OL1W/rating", data={"half_stars": "3"})
    owner.post("/book/OL1W/review", data={"body": "Mine"})
    owner.post("/book/OL1W/covers", data={"cover_id": "13"})
    for _ in range(2):
        send(owner, PIRANESI, UNKNOWN)
    assert query(owner, "SELECT status FROM shelf ORDER BY book_key DESC") == [("reading",), ("want",)]
    assert query(owner, "SELECT half_stars, body FROM reviews WHERE book_key = 'OL1W'") == [(3, "Mine")]
    assert query(owner, "SELECT cover_id FROM cover_choices") == [(13,)]
    assert query(owner, "SELECT COUNT(*) FROM readings") == [(2,)]
    assert query(owner, "SELECT COUNT(*) FROM books") == [(2,)]


def test_fixing_a_miss_moves_everything_and_is_remembered(owner):
    ben = owner.join("ben")
    send(owner, UNKNOWN)
    [(key,)] = query(owner, "SELECT key FROM books WHERE added_by IS NOT NULL")
    owner.post(f"/book/{key}/shelf", data={"status": "read"})
    owner.post(f"/book/{key}/covers/upload", files={"image": ("a", picture())})
    assert f'action="/book/{key}/match"' in owner.get(f"/search?q=piranesi&for={key}").text
    assert "/match" not in ben.get(f"/search?q=piranesi&for={key}").text
    assert ben.post(f"/book/{key}/match", data={"olid": "OL1W"}).status_code == 404
    answer = owner.post(f"/book/{key}/match", data={"olid": "OL1W"})
    assert answer.url.path == "/book/OL1W"
    assert "A gift" in answer.text and "/uploads/" in answer.text
    assert owner.get(f"/book/{key}").status_code == 404
    page = send(owner, UNKNOWN)
    assert "1 of 1 books are linked" in page
    assert query(owner, "SELECT key FROM books") == [("OL1W",)]


def test_an_outage_only_delays_an_import(owner, library):
    owner.app.state.importer.pause = 0.05
    library.down = True
    owner.post("/import", files={"export": ("x.csv", export(PIRANESI))})
    for _ in range(100):
        page = owner.get("/import").text
        if "isn’t answering" in page:
            break
        time.sleep(0.02)
    assert "isn’t answering" in page and "0 of 1" in page.replace("</strong>", "").replace("<strong>", "")
    library.down = False
    assert "1 of 1 books are linked" in settle(owner)


def test_matching_is_careful():
    def matches(title, author, year, hit_title, hit_author, hit_year):
        return bool(best_match(Entry(title, author, year), [Hit("OL1W", hit_title, [hit_author], hit_year)]))

    yes = [
        ("The Fifth Season (The Broken Earth, #1)", "N.K. Jemisin", 2015, "The fifth season", "N. K. Jemisin", 2015),
        ("Sapiens: A Brief History of Humankind", "Yuval Noah Harari", 2011, "Sapiens", "Yuval Noah Harari", 2012),
        ("Les Misérables", "Victor Hugo", 1862, "Les Miserables", "Victor Hugo", 1862),
        ("Mistborn: The Final Empire (Mistborn, #1)", "Brandon Sanderson", 2006, "The Final Empire", "Brandon Sanderson", 2006),
        ("The Hobbit, or There and Back Again", "J.R.R. Tolkien", 1937, "The Hobbit", "J.R.R. Tolkien", 1937),
        ("Love & Friendship", "Jane Austen", 1790, "Love and Friendship", "Jane Austen", 1922),
    ]
    no = [
        ("Dune", "Frank Herbert", 1965, "Dune Messiah", "Frank Herbert", 1969),
        ("Saga, Volume 1", "Brian K. Vaughan", 2012, "Saga, Volume 2", "Brian K. Vaughan", 2013),
        ("Star Wars: Thrawn", "Timothy Zahn", 2017, "Star Wars: Heir to the Empire", "Timothy Zahn", 1991),
        ("Star Wars: Thrawn", "Timothy Zahn", 2017, "Star Wars", "Timothy Zahn", 1991),
        ("Piranesi", "Susanna Clarke", 2020, "Piranesi", "John Wilton-Ely", 1978),
    ]
    translated = Hit("OL1W", "L’étranger", ["Albert Camus"], 1942, None, "The Stranger")
    assert best_match(Entry("The Stranger", "Albert Camus", 1942), [translated])
    lattes = Entry("Legends & Lattes (Legends & Lattes, #1)", "Travis Baldree Jr.")
    assert search_words(lattes) == ["legends and lattes baldree"]
    assert [matches(*case) for case in yes] == [True] * len(yes)
    assert [matches(*case) for case in no] == [False] * len(no)


def test_upgrading_keeps_readers_and_a_copy(tmp_path, monkeypatch):
    path = tmp_path / "betterreads.db"
    with monkeypatch.context() as old:
        old.setattr(database, "MIGRATIONS", database.MIGRATIONS[:1])
        migrate(path)
    db = connect(path)
    db.execute("INSERT INTO readers (username, display_name, password_hash) VALUES ('a', 'A', '')")
    db.commit()
    db.close()
    migrate(path)
    migrate(path)
    for name in ("betterreads.db", "betterreads-version-1.db"):
        copy = sqlite3.connect(tmp_path / name)
        assert copy.execute("SELECT username FROM readers").fetchall() == [("a",)]
        copy.close()


def test_a_merged_book_brings_its_shelf_along(owner):
    db = connect(owner.app.state.config.database)
    with db:
        db.execute("INSERT INTO books (key, title) VALUES ('OL2W', 'Old')")
        db.execute("INSERT INTO shelf (reader_id, book_key, status) VALUES (1, 'OL2W', 'want')")
    db.close()
    assert owner.get("/book/OL2W").url.path == "/book/OL1W"
    assert query(owner, "SELECT book_key, status FROM shelf") == [("OL1W", "want")]
