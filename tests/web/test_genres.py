import re
import time

from betterreads.web import db as database
from betterreads.web.db import connect, migrate
from betterreads.web.genres import GENRES, VERSION, genre


def shelf(owner, status="want"):
    """What the page shows: each genre with the books under it."""
    page = owner.get(f"/shelves?status={status}").text
    return {
        re.match(r"[^<]*", part)[0].strip(): re.findall(r'aria-label="([^"]*)"', part)
        for part in page.split("<h2>")[1:]
    }


def sorted_shelf(owner, status="want"):
    for _ in range(200):
        found = shelf(owner, status)
        if "Not sorted yet" not in found:
            return found
        time.sleep(0.02)
    raise AssertionError("the books were never sorted")


def add(owner, *books):
    db = connect(owner.app.state.config.database)
    with db:
        for number, (title, author, known) in enumerate(books):
            db.execute(
                "INSERT INTO books (key, title, authors, genre, genre_version) "
                "VALUES (?, ?, json_array(?), ?, ?)",
                (f"OL9{number}W", title, author, known, VERSION),
            )
            db.execute(
                "INSERT INTO shelf VALUES (1, ?, 'want', datetime('2026-01-01', ?))",
                (f"OL9{number}W", f"+{number} days"),
            )
    db.close()


def test_genres_come_from_subjects():
    assert genre(["Fiction", "Fantasy fiction", "Magic"], [], 2001) == "Fantasy"
    assert genre(["genre:horror", "Fiction", "Ghosts"], [], 2010) == "Horror"
    assert genre(["Fiction", "Domestic fiction"], ["823.8"], 1861) == "Classics"
    assert genre(["Stoics", "Ethics"], ["188"], 1990) == "Philosophy"
    assert genre(["Military art and science"], ["355.02"], 1500) == "History"
    assert genre([], [], None) is None
    assert len(set(GENRES)) == len(GENRES)


def test_a_shelved_book_is_sorted_and_can_be_corrected(app, owner):
    owner.post("/book/OL1W/shelf", data={"status": "want"})
    assert sorted_shelf(owner) == {"Fantasy": ["Piranesi"]}
    assert shelf(owner, "read") == {}

    ben = owner.join("ben")
    ben.post("/book/OL1W/shelf", data={"status": "want"})
    answer = owner.post("/book/OL1W/genre", data={"genre": "Mystery & thriller"})
    assert "Fantasy (automatic)" in answer.text and "Saved" in answer.text
    assert shelf(owner) == {"Mystery &amp; thriller": ["Piranesi"]}
    assert shelf(ben) == {"Fantasy": ["Piranesi"]}, "a correction is the reader's own"
    owner.post("/book/OL1W/genre", data={"genre": ""})
    assert shelf(owner) == {"Fantasy": ["Piranesi"]}
    assert owner.post("/book/OL1W/genre", data={"genre": "Nonsense"}).status_code == 422
    assert owner.get("/shelves?status=nonsense").status_code == 404


def test_an_outage_only_delays_sorting(owner, library):
    owner.app.state.importer.pause = 0.02
    owner.get("/book/OL1W")
    library.down = True
    owner.post("/book/OL1W/shelf", data={"status": "read"})
    assert shelf(owner, "read") == {"Not sorted yet": ["Piranesi"]}
    library.down = False
    assert sorted_shelf(owner, "read") == {"Fantasy": ["Piranesi"]}


def test_order_of_shelves_and_the_five_latest(owner):
    add(
        owner, ("One", "A", "History"), ("Two", "B", "Fantasy"), ("Three", "B", "Fantasy"),
        ("Four", "B", None), ("Five", "C", None), ("Six", "D", "Arts"),
    )  # fmt: skip
    assert shelf(owner) == {
        "Fantasy": ["Four", "Three", "Two"],  # Four goes by its author's other books.
        "Arts": ["Six"],
        "History": ["One"],
        "Not sorted yet": ["Five"],
    }
    assert list(shelf(owner)) == ["Fantasy", "Arts", "History", "Not sorted yet"]
    home = owner.get("/").text
    assert re.findall(r'aria-label="(\w+)"><', home) == ["Six", "Five", "Four", "Three", "Two"]
    assert "See all 6 by genre" in home


def test_upgrading_turns_an_imported_list_the_right_way_round(tmp_path, monkeypatch):
    path = tmp_path / "betterreads.db"
    with monkeypatch.context() as old:
        old.setattr(database, "MIGRATIONS", database.MIGRATIONS[:2])
        migrate(path)
    db = connect(path)
    with db:
        db.execute("INSERT INTO readers VALUES (1, 'a', 'A', '', 1, '')")
        db.execute("INSERT INTO imports VALUES (1, 1, 1, 0)")
        for place in (1, 2, 3):
            was = f"2026-01-05 23:59:{60 - place}"
            db.execute("INSERT INTO books (key, title) VALUES (?, '')", (f"OL{place}W",))
            db.execute("INSERT INTO shelf VALUES (1, ?, 'want', ?)", (f"OL{place}W", was))
            db.execute(
                "INSERT INTO import_rows VALUES (?, 1, json_object('position', ?, 'added_on', ?), "
                "'matched', ?)",
                (place, place, was, f"OL{place}W"),
            )
        db.execute("UPDATE shelf SET changed_at = '2026-01-09 10:00:00' WHERE book_key = 'OL2W'")
    db.close()
    migrate(path)
    db = connect(path)
    assert [tuple(r) for r in db.execute("SELECT book_key, changed_at FROM shelf ORDER BY 1")] == [
        ("OL1W", "2026-01-05 00:00:01"),
        ("OL2W", "2026-01-09 10:00:00"),  # Moved by the reader since.
        ("OL3W", "2026-01-05 00:00:03"),
    ]
    db.close()


def test_every_shelf_is_one_tap_from_the_reading_page(owner):
    assert "/shelves?status=" not in owner.get("/").text, "nothing to show a newcomer"
    owner.post("/book/OL1W/shelf", data={"status": "abandoned"})
    home = owner.get("/").text
    assert '<a href="/" aria-current="page">All</a>' in home
    assert '<a href="/">All</a>' in owner.get("/shelves?status=abandoned").text
    for status in ("want", "reading", "read", "abandoned"):
        assert f'href="/shelves?status={status}"' in home
    assert 'Did not finish <span class="count">1<' in home
