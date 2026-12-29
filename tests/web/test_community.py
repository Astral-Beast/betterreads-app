from datetime import date, timedelta

from fastapi.testclient import TestClient

from .conftest import PASSWORD, invite_code
from .test_import import PIRANESI, send

BOOK = "/book/OL1W"
LOG = "/log/community"
FINISHED = "Books that readers here finish"


def finish(client):
    for status in ("reading", "read"):
        client.post(f"{BOOK}/shelf", data={"status": status, "today": str(date.today())})


def test_others_see_what_is_being_read_and_finished(app, owner):
    ben = owner.join("ben")
    owner.post(f"{BOOK}/shelf", data={"status": "reading"})
    assert "ana is reading Piranesi" in ben.get(LOG).text
    assert "<b>ana</b> finished" not in ben.get(LOG).text

    finish(owner)
    owner.post(f"{BOOK}/rating", data={"half_stars": "9"})
    owner.post(f"{BOOK}/review", data={"body": "Lovely <b>tides</b>"})
    page = ben.get(LOG).text
    assert "<b>ana</b> finished" in page and "ana is reading" not in page
    assert "tides" not in page and "out of 5" not in page, "not shared"
    owner.post(f"{BOOK}/review", data={"body": "Lovely <b>tides</b>", "shared": "1"})
    page = ben.get(LOG).text
    assert "Lovely &lt;b&gt;tides" in page and "4.5 out of 5" in page
    owner.post(f"{BOOK}/review", data={"body": "Tides", "shared": "1", "spoiler": "1"})
    assert "Review with spoilers" in ben.get(LOG).text


def test_only_readers_here_can_look(app, owner):
    finish(owner)
    owner.cookies.clear()
    assert owner.get(LOG).url.path == "/login"


def test_a_reader_can_hide_their_activity(app, owner):
    ben = owner.join("ben")
    finish(owner)
    assert "checked> Show other readers" in owner.get("/you").text
    owner.post("/you/activity")
    assert "ana" not in ben.get(LOG).text and FINISHED in ben.get(LOG).text
    assert "Your own books are hidden" in owner.get(LOG).text
    owner.post("/you/activity", data={"show": "1"})
    assert "<b>ana</b> finished" in ben.get(LOG).text


def test_private_and_undated_books_stay_out(app, owner):
    ben = owner.join("ben")
    mine = owner.post("/add", data={"title": "Family recipes"}).url.path
    owner.post(f"{mine}/shelf", data={"status": "reading"})
    owner.post(f"{BOOK}/shelf", data={"status": "read"})  # Read at some time, not just now.
    page = ben.get(LOG).text
    assert "Family recipes" not in page and "ana" not in page


def test_imported_books_are_not_news_but_later_finishes_are(app, owner):
    ben = owner.join("ben")
    day = date.today() - timedelta(days=9)
    send(owner, {**PIRANESI, "Date Read": day.strftime("%Y/%m/%d")})
    assert FINISHED in ben.get(LOG).text
    owner.post(f"{BOOK}/shelf", data={"status": "reading"})
    owner.post(f"{BOOK}/shelf", data={"status": "read"})
    assert ben.get(LOG).text.count("<b>ana</b> finished") == 1


def test_imported_reviews_wait_to_be_shared_all_at_once(app, owner):
    ben = owner.join("ben")
    send(owner, PIRANESI)
    assert "Lost statues" not in ben.get(BOOK).text
    assert "Your stars or review for 1 book is private" in owner.get("/you").text
    page = owner.post("/you/share-reviews").text
    assert "now shared" in page and "is private" not in page
    assert "Lost statues" in ben.get(BOOK).text


def test_a_book_given_up_on_was_not_finished(app, owner):
    ben = owner.join("ben")
    finish(owner)
    owner.post(f"{BOOK}/shelf", data={"status": "abandoned", "today": str(date.today())})
    assert FINISHED in ben.get(LOG).text
    assert 'aria-label="Piranesi"' in owner.get("/shelves?status=abandoned").text
    assert 'aria-label="Piranesi"' not in owner.get("/shelves?status=read").text
    log = owner.get("/log").text
    assert "Did not finish" in log and log.count("<strong>Piranesi") == 1


def test_readers_go_by_their_display_name(app, owner):
    code = invite_code(app)
    zoe = TestClient(app)
    zoe.post(f"/join/{code}", data={"username": "zq77", "display_name": "Zoë", "password": PASSWORD})
    zoe.post(f"{BOOK}/shelf", data={"status": "reading"})
    page = owner.get(LOG).text
    assert "Zoë is reading Piranesi" in page and "zq77" not in page
    finish(zoe)
    zoe.post(f"{BOOK}/rating", data={"half_stars": "8"})
    for path in (LOG, BOOK, "/you"):
        page = owner.get(path).text
        assert "Zoë" in page and "zq77" not in page
