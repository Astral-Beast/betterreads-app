import re
from io import BytesIO

import httpx2
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from betterreads.web import security
from betterreads.web.app import create_app
from betterreads.web.config import Config
from betterreads.web.openlibrary import OpenLibrary

PASSWORD = "correct horse battery"


def picture(kind="JPEG", size=(20, 30)) -> bytes:
    out = BytesIO()
    Image.new("RGB", size, "teal").save(out, kind)
    return out.getvalue()


class FakeOpenLibrary:
    """Answers like Open Library, and counts what it was asked."""

    def __init__(self):
        self.asked = []
        self.down = False

    def __call__(self, request):
        path = request.url.path
        self.asked.append(path)
        if self.down:
            raise httpx2.ConnectError("down")
        if path == "/search.json":
            doc = {
                "key": "/works/OL1W",
                "title": "Piranesi",
                "author_name": ["Susanna Clarke"],
                "first_publish_year": 2020,
                "cover_i": 11,
                "number_of_pages_median": 272,
                "subject": ["Fiction", "Fantasy fiction", "Magic"],
            }
            query = request.url.params["q"].casefold()
            found = "nothing" not in query and ("key:" not in query or "/works/ol1w" in query)
            return httpx2.Response(200, json={"docs": [doc] if found else []})
        if path == "/api/books":
            known = {"9780000000001": "Piranesi", "9780000000002": "Pais, filhos"}
            body = {
                f"ISBN:{isbn}": {
                    "details": {"title": title, "works": [{"key": "/works/OL1W"}], "covers": [12]}
                }
                for isbn, title in known.items()
                if isbn in request.url.params["bibkeys"]
            }
            return httpx2.Response(200, json=body)
        if path == "/works/OL1W.json":
            text = "A **vast** house.\r\n----------\r\nAlso in: a box set"
            return httpx2.Response(
                200, json={"title": "Piranesi", "description": {"value": text}, "covers": [11, -1]}
            )
        if path == "/works/OL3W.json":
            return httpx2.Response(200, json={"title": "Liminal"})
        if path == "/works/OL3W/editions.json":
            return httpx2.Response(200, json={"entries": [{"isbn_13": ["9780000000003"]}]})
        if path == "/b/isbn/9780000000003.json":
            return httpx2.Response(302, headers={"location": "https://covers.openlibrary.org/b/id/13.json"})
        if path == "/works/OL2W.json":
            return httpx2.Response(200, json={"location": "/works/OL1W"})
        if path == "/works/OL1W/editions.json":
            entries = [
                {"covers": [13], "languages": [{"key": "/languages/ger"}]},
                {"covers": [12, 11, -1], "languages": [{"key": "/languages/eng"}]},
                {},
            ]
            return httpx2.Response(200, json={"entries": entries})
        if re.fullmatch(r"/b/id/1[123]-[ML]\.jpg", path):
            return httpx2.Response(200, content=picture())
        return httpx2.Response(404)


@pytest.fixture
def library():
    return FakeOpenLibrary()


@pytest.fixture
def app(tmp_path, library, monkeypatch):
    # The real cost is right for a server and slow for a test run.
    monkeypatch.setattr(security, "_N", 2**4)
    config = Config(data_dir=tmp_path, index_path=tmp_path / "search.db")
    return create_app(config, OpenLibrary(transport=httpx2.MockTransport(library)))


@pytest.fixture
def owner(app):
    """The first reader, signed in."""
    with TestClient(app) as client:
        client.join = lambda name: join(app, name)
        code = invite_code(app, owner=True)
        answer = client.post(f"/join/{code}", data={"username": "ana", "password": PASSWORD})
        assert answer.url.path == "/"
        yield client


def invite_code(app, owner=False):
    from betterreads.web.db import connect

    db = connect(app.state.config.database)
    try:
        return security.first_run_invite(db) if owner else security.create_invite(db)
    finally:
        db.close()


def join(app, name):
    client = TestClient(app)
    answer = client.post(
        f"/join/{invite_code(app)}", data={"username": name, "password": PASSWORD}
    )
    assert answer.url.path == "/"
    return client
