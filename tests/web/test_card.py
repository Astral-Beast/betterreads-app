from .test_community import BOOK, finish

CARD = f"{BOOK}/card"


def test_a_card_has_the_readers_own_review(app, owner):
    assert "Add stars or a review" in owner.get(CARD).text
    finish(owner)
    owner.post(f"{BOOK}/rating", data={"half_stars": "9"})
    owner.post(f"{BOOK}/review", data={"body": "Lovely <b>tides</b> \"&\"", "shared": "1"})
    page = owner.get(CARD).text
    assert 'data-title="Piranesi"' in page and 'data-stars="9"' in page
    assert "<template>Lovely &lt;b&gt;tides" in page
    assert "/covers/11-L.jpg" in page and "/covers/11-M.jpg" in page
    assert " checked" in page
    assert "Add stars or a review" in owner.join("ben").get(CARD).text


def test_a_card_leaves_out_what_is_missing(app, owner):
    owner.post(f"{BOOK}/shelf", data={"status": "read"})
    owner.post(f"{BOOK}/review", data={"body": "The end", "spoiler": "1"})
    page = owner.get(CARD).text
    assert 'data-finished=""' in page and 'data-stars="0"' in page
    assert "which has spoilers" in page and " checked" not in page
    dates = {"finished_year": "2019", "finished_year_only": "1"}
    owner.post(f"{BOOK}/readings/1", data=dates)
    assert 'data-finished="2019"' in owner.get(CARD).text


def test_a_new_or_changed_review_is_offered_as_a_picture(app, owner):
    def save(**data):
        answer = owner.post(f"{BOOK}/review", data=data)
        return "Share it as a picture?" in answer.text, answer

    owner.post(f"{BOOK}/shelf", data={"status": "read"})
    owner.get(BOOK, headers={"referer": "http://testserver/search?q=pira"})
    asked, answer = save(body="Tides")
    assert asked and 'href="/search?q=pira">Not now' in answer.text
    for same in ({"body": "Tides", "shared": "1"}, {"body": ""}):
        asked, answer = save(**same)
        assert not asked and str(answer.url).endswith("/search?q=pira")
    assert save(body="Statues")[0]
    assert "Not now" not in owner.get(CARD).text, "opened from the book instead"
