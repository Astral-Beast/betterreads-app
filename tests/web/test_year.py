import re

from betterreads.web.db import connect
from betterreads.web.genres import VERSION

BOOKS = [  # title, pages, genre, half stars, finished, status
    ("One", 300, "Fantasy", 8, "2024-03-01", "read"),
    ("Two", 1200, "Fantasy", 9, "2024", "read"),
    ("Three", None, "History", None, "2024-05-05", "read"),
    ("Four", 100, None, 2, "2021-05-05", "read"),
    ("Five", 100, "Arts", 10, None, "read"),
    ("Six", 100, "Arts", 10, "2024-06-06", "abandoned"),
]


def fill(owner):
    db = connect(owner.app.state.config.database)
    with db:
        for n, (title, pages, genre, stars, finished, status) in enumerate(BOOKS):
            key = f"OL9{n}W"
            db.execute(
                "INSERT INTO books (key, title, pages, genre, genre_version) VALUES (?, ?, ?, ?, ?)",
                (key, title, pages, genre, VERSION),
            )
            db.execute("INSERT INTO shelf (reader_id, book_key, status) VALUES (1, ?, ?)", (key, status))
            db.execute(
                "INSERT INTO readings (reader_id, book_key, finished_on) VALUES (1, ?, ?)",
                (key, finished),
            )
            db.execute(
                "INSERT INTO reviews (reader_id, book_key, half_stars) VALUES (1, ?, ?)", (key, stars)
            )
    db.close()


def test_a_year_adds_up(app, owner):
    fill(owner)
    log = owner.get("/log").text
    assert "Your 2024 in books" in log and "3 books · 1,500 pages" in log
    page = owner.get("/log/year/2024").text
    assert re.findall(r"<dd>([^<]*)</dd>", page) == ["3", "1,500", "4.2"]
    assert "1 book has no page count" in page
    assert re.search(r'Fantasy <span class="count">2.*History <span class="count">1', page)
    assert set(re.findall(r'aria-label="(\w+)">', page)) >= {"One", "Two", "Three"}
    assert "Six" not in page, "given up on"
    assert "1 book you’ve read has no date" in page
    assert 'href="/log/year/2021"' in page and "the year after" not in page
    assert "the year after" in owner.get("/log/year/2021").text


def test_only_years_with_books_have_a_page(app, owner):
    assert "in books" not in owner.get("/log").text
    fill(owner)
    assert owner.get("/log/year/2020").status_code == 404
    assert owner.join("ben").get("/log/year/2024").status_code == 404


def test_giving_up_on_a_reread_keeps_the_first_reading(app, owner):
    fill(owner)
    for status in ("reading", "abandoned"):
        owner.post("/book/OL90W/shelf", data={"status": status})
    assert "One" in owner.get("/log/year/2024").text
