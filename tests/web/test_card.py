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
