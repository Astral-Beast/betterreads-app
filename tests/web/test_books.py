import sys
from types import SimpleNamespace

import pytest

from betterreads.web import shelves
from betterreads.web.db import connect
from betterreads.web.openlibrary import english_cover, readable_name, readable_title, tidy_description

from .conftest import picture

BOOK = "/book/OL1W"


def readings(owner):
    db = connect(owner.app.state.config.database)
    rows = db.execute("SELECT started_on, finished_on FROM readings ORDER BY id").fetchall()
    db.close()
    return [tuple(r) for r in rows]


def test_search_then_open_a_book(owner, library):
    assert "Susanna Clarke" in owner.get("/search?q=piranesi").text
    page = owner.get(BOOK).text
    assert "A vast house." in page and "box set" not in page
    asked = len(library.asked)
    assert "Piranesi" in owner.get(BOOK).text
    assert len(library.asked) == asked, "a saved book is not fetched again"


def test_saved_books_survive_open_library_being_down(owner, library):
    owner.post(f"{BOOK}/shelf", data={"status": "reading"})
    library.down = True
    assert "Piranesi" in owner.get("/").text
    assert owner.get(BOOK).status_code == 200
    assert "isn’t answering" in owner.get("/search?q=dune").text
    assert owner.get("/book/OL9W").status_code == 503


def test_merged_and_missing_books(owner):
    assert owner.get("/book/OL2W").url.path == BOOK
    assert owner.get("/book/OL404W").status_code == 404
    assert owner.get("/book/nonsense").status_code == 404


def test_shelving_keeps_dates_and_undoes_a_mistaken_tap(owner):
    today = shelves.reader_today("").isoformat()

    def move(status):
        owner.post(f"{BOOK}/shelf", data={"status": status})
        return readings(owner)

    assert move("want") == []
    assert move("read") == [(None, None)]
    assert move("want") == []
    assert move("reading") == [(today, None)]
    assert move("read") == [(today, today)]
    assert move("reading") == [(today, None)]
    assert move("abandoned") == [(today, None)]
    assert move("reading") == [(today, None)]
    assert move("want") == []
    assert move("remove") == []


def test_starting_a_book_leads_to_the_reading_page(owner):
    answer = owner.post(f"{BOOK}/shelf", data={"status": "reading"})
    assert answer.url.path == "/" and "Reading now" in answer.text
    assert owner.post(f"{BOOK}/shelf", data={"status": "read"}).url.path == BOOK


def test_rereading_adds_a_second_reading(owner):
    owner.post(f"{BOOK}/shelf", data={"status": "reading"})
    owner.post(f"{BOOK}/shelf", data={"status": "read"})
    form = {"started": "2020-01-09", "finished": "2020-01-02"}
    owner.post(f"{BOOK}/readings/1", data=form)
    owner.post(f"{BOOK}/shelf", data={"status": "reading"})
    owner.post(f"{BOOK}/shelf", data={"status": "read"})
    assert len(readings(owner)) == 2
    assert readings(owner)[0] == ("2020-01-02", "2020-01-09")
    log = owner.get("/log").text
    assert "09 JAN 2020" in log and log.count("<h2>") == 2


def test_a_date_can_be_only_a_year(owner):
    owner.post(f"{BOOK}/shelf", data={"status": "read"})
    url = f"{BOOK}/readings/1"
    year = {"finished_year": "2019", "finished_year_only": "1"}
    owner.post(url, data={**year, "started": "2019-03-04"})
    assert readings(owner) == [("2019-03-04", "2019")]
    log = owner.get("/log").text
    assert "2019</time>" in log and "2019 <span" in log and "JAN" not in log
    owner.post(url, data={**year, "started_year": "2021", "started_year_only": "1"})
    assert readings(owner) == [("2019", "2021")]
    # The box decides which field counts, and a blank one clears the date.
    owner.post(url, data={"finished_year": "2019", "started_year_only": "1"})
    assert readings(owner) == [(None, None)]
    assert owner.post(url, data={**year, "finished_year": "19"}).status_code == 422


def test_adding_years_to_many_books(owner):
    ben = owner.join("ben")
    owner.post(f"{BOOK}/shelf", data={"status": "read"})
    assert 'name="1"' in owner.get("/log/years").text
    ben.post("/log/years", data={"1": "1999"})
    assert readings(owner) == [(None, None)]
    assert owner.post("/log/years", data={"1": "soon"}).status_code == 422
    owner.post("/log/years", data={"1": "2018", "77": ""})
    assert readings(owner) == [(None, "2018")]
    owner.post("/log/years", data={"1": "2001"})
    assert readings(owner) == [(None, "2018")], "only blank dates are filled"


def test_reader_date_is_trusted_only_within_a_day():
    today = shelves.reader_today("")
    assert shelves.reader_today("1999-01-01") == today
    assert shelves.reader_today("nonsense") == today


def test_rating_and_review_are_shared_unless_unticked(owner):
    ben = owner.join("ben")
    owner.post(f"{BOOK}/shelf", data={"status": "read"})
    saved = owner.post(f"{BOOK}/rating", data={"half_stars": "9"}, headers={"X-Autosave": "1"})
    assert saved.status_code == 204
    assert "4.5 out of 5" in ben.get(BOOK).text
    assert 'name="shared" value="1" checked' in owner.get(BOOK).text
    review = {"body": "Lovely <b>statues</b>"}
    owner.post(f"{BOOK}/review", data=review)
    page = ben.get(BOOK).text
    assert "statues" not in page and "4.5 out of 5" not in page
    assert 'name="shared" value="1">' in owner.get(BOOK).text
    owner.post(f"{BOOK}/review", data={**review, "shared": "1", "spoiler": "1"})
    page = ben.get(BOOK).text
    assert "Lovely &lt;b&gt;statues" in page and "Contains spoilers" in page
    assert "4.5 out of 5" in page
    owner.post(f"{BOOK}/rating", data={"half_stars": ""})
    assert "4.5 out of 5" not in ben.get(BOOK).text
    assert owner.post(f"{BOOK}/rating", data={"half_stars": "11"}).status_code == 422


def test_a_missing_cover_is_looked_up_by_isbn_once(owner, library):
    assert "/covers/13-L.jpg" in owner.get("/book/OL3W").text
    asked = len(library.asked)
    owner.get("/book/OL3W")
    assert len(library.asked) == asked


def test_cover_choice_is_personal(owner):
    ben = owner.join("ben")
    page = owner.get(f"{BOOK}/covers", headers={"Accept-Language": "de-DE,en;q=0.5"}).text
    order = [page.index(f"/covers/{n}-M.jpg") for n in (11, 13, 12)]
    assert order == sorted(order), "usual cover first, then the reader's language"
    owner.post(f"{BOOK}/covers", data={"cover_id": "13"})
    assert "/covers/13-L.jpg" in owner.get(BOOK).text
    assert "/covers/11-L.jpg" in ben.get(BOOK).text


def test_covers_are_kept_on_the_server(owner, library):
    first = owner.get("/covers/11-M.jpg")
    library.down = True
    assert owner.get("/covers/11-M.jpg").content == first.content == picture()
    assert owner.get("/covers/12-M.jpg").status_code == 503


@pytest.mark.parametrize("kind", ["JPEG", "PNG", "WEBP"])
def test_own_cover(owner, kind):
    ben = owner.join("ben")
    files = {"image": ("me.img", picture(kind, (3000, 4500)))}
    page = owner.post(f"{BOOK}/covers/upload", files=files).text
    path = page[page.index("/uploads/") :].split('"')[0]
    assert owner.get(path).headers["content-type"] == "image/jpeg"
    assert ben.get(path).status_code == 404
    owner.post(f"{BOOK}/covers", data={"cover_id": "12"})
    assert owner.get(path).status_code == 404
    assert not list(owner.app.state.config.uploads_dir.iterdir())


def test_not_an_image(owner):
    files = {"image": ("x.jpg", b"<svg onload=alert(1)>")}
    assert owner.post(f"{BOOK}/covers/upload", files=files).status_code == 422


def test_books_added_by_hand_are_private(owner):
    ben = owner.join("ben")
    form = {"title": "Family 100% recipes", "authors": "Gran, Mum", "year": "1987"}
    answer = owner.post("/add", data=form)
    assert "Gran, Mum" in answer.text
    assert "Family" in owner.get("/search", params={"q": "100%"}).text
    assert ben.get(answer.url.path).status_code == 404
    assert "Family" not in ben.get("/search", params={"q": "100%"}).text


def test_uses_the_local_index_when_installed(owner, library, monkeypatch):
    class BookIndex:
        def __init__(self, path):
            pass

        def close(self):
            pass

        def search(self, query, limit=10):
            return [SimpleNamespace(olid="OL1W", title="Piranesi!", authors=["S"], year=None, cover=None)]

    monkeypatch.setitem(sys.modules, "betterreads.search", SimpleNamespace(BookIndex=BookIndex))
    owner.app.state.config.index_path.write_bytes(b"x")
    page = owner.get("/search?q=peranesi").text
    assert "Piranesi!" in page and "data-live" in page
    assert library.asked == [], "searches stay on the server"
    assert "<html" not in owner.get("/search?q=peranesi&part=1").text
    owner.get("/search?q=peranesi&source=openlibrary")
    assert library.asked == ["/search.json"]


def test_tidying_open_library_text():
    assert tidy_description("*Dune* is __big__.\n\n([source][1])\n[1]: http://x") == "Dune is big."
    assert tidy_description("snake_case_name 2 * 3 * 4") == "snake_case_name 2 * 3 * 4"
    assert tidy_description({"value": "[Emma](http://x) again"}) == "Emma again"
    assert readable_name("村上春樹", ["Murakami, Haruki", "Haruki Murakami"]) == "Haruki Murakami"
    listed = ["MURAKAMI Haruki", "Murakami Kharuki", "Murakami Haruki", "Haruki Murakami"]
    assert readable_name("村上春樹", listed) == "Haruki Murakami"
    assert readable_name("村上春樹", []) == "村上春樹"
    english = {"docs": [{"title": "Kafka on the Shore"}]}
    assert readable_title({"title": "海辺のカフカ", "editions": english}) == "Kafka on the Shore"
    editions = [{"language": ["ita"], "cover_i": 5}, {"language": ["eng"], "cover_i": 6}]
    assert english_cover({"cover_i": 5, "editions": {"docs": editions}}) == 6
    assert english_cover({"cover_i": 5}) is None
    assert readable_title({"title": "海辺のカフカ"}) == "海辺のカフカ"


def test_saving_a_review_returns_to_the_page_the_book_was_opened_from(owner):
    def review():
        data = {"body": "Tides", "spoiler": "1"}
        return owner.post("/book/OL1W/review", data=data, follow_redirects=False)

    def open_book(came_from):
        owner.get("/book/OL1W", headers={"referer": came_from})

    assert review().headers["location"] == "/book/OL1W/card?saved=1", "offers to share it"
    assert review().headers["location"] == "/", "the text is the same, so nothing to ask"
    open_book("http://testserver/search?q=pira%26nesi+%C3%A9")
    open_book("http://testserver/book/OL1W/covers")
    assert review().headers["location"] == "/search?q=pira%26nesi+%C3%A9"
    for elsewhere in ("http://evil.example/log", "http://testserver/search?q=x&for=M1"):
        open_book(elsewhere)
        assert review().headers["location"].startswith("/search?q=pira")
    open_book("http://testserver/shelves?status=read")
    assert review().headers["location"] == "/shelves?status=read"
