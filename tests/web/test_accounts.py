import re

from fastapi.testclient import TestClient

from .conftest import PASSWORD


def test_strangers_see_only_the_sign_in_page(app, owner):
    stranger = TestClient(app)
    for path in ("/", "/log", "/you", "/search?q=x", "/book/OL1W", "/covers/11-M.jpg", "/add"):
        answer = stranger.get(path, follow_redirects=False)
        assert answer.status_code == 303 and answer.headers["location"].startswith("/login"), path
    assert stranger.post("/invites", follow_redirects=False).headers["location"] == "/login"


def test_sign_out_and_back_in(owner):
    owner.post("/logout")
    assert owner.get("/").url.path == "/login"
    answer = owner.post(
        "/login", data={"username": "ANA", "password": PASSWORD, "next": "/log"}
    )
    assert answer.url.path == "/log"


def test_next_never_leaves_the_site(owner):
    for bad in ("//evil.example", "https://evil.example", "/\\evil.example", "/a\n//b"):
        answer = owner.post(
            "/login",
            data={"username": "ana", "password": PASSWORD, "next": bad},
            follow_redirects=False,
        )
        assert answer.headers["location"] == "/"


def test_repeated_guesses_are_stopped(app, owner):
    stranger = TestClient(app)
    codes = [
        stranger.post("/login", data={"username": "ana", "password": "x"}).status_code
        for _ in range(9)
    ]
    assert codes == [401] * 8 + [429]
    # Even the right password waits, or the limit would confirm a guess.
    right = stranger.post("/login", data={"username": "ana", "password": PASSWORD})
    assert right.status_code == 429
    assert owner.get("/").url.path == "/"


def test_one_address_cannot_try_many_usernames(app, owner):
    def attempt(address, n):
        return TestClient(app).post(
            "/login",
            data={"username": f"user{n}", "password": "x"},
            headers={"X-Forwarded-For": f"1.1.1.1, {address}"},
        )

    assert [attempt("203.0.113.5", n).status_code for n in range(31)] == [401] * 30 + [429]
    assert attempt("203.0.113.6", 1).status_code == 401


def test_an_invite_works_once(app, owner):
    page = owner.post("/invites").text
    path = re.search(r"/join/[\w-]+", page)[0]
    ben = TestClient(app)
    details = {"username": "ben", "password": PASSWORD}
    assert ben.post(path, data={**details, "username": "Ana"}).status_code == 422
    assert ben.post(path, data={**details, "password": "short"}).status_code == 422
    assert ben.post(path, data=details).url.path == "/"
    assert TestClient(app).post(path, data={**details, "username": "cat"}).status_code == 404
    assert ben.post("/invites").status_code == 403


def test_changing_the_password_signs_out_other_devices(app, owner):
    phone = TestClient(app)
    phone.post("/login", data={"username": "ana", "password": PASSWORD})
    new = {"current": PASSWORD, "password": "a different password"}
    assert owner.post("/you/password", data={**new, "current": "wrong"}).status_code == 422
    assert owner.post("/you/password", data=new).url.path == "/you"
    assert phone.get("/").url.path == "/login"


def test_forms_from_other_sites_are_refused(owner):
    for headers in ({"Sec-Fetch-Site": "cross-site"}, {"Origin": "https://evil.example"}):
        assert owner.post("/logout", headers=headers).status_code == 403
    same = owner.post("/logout", headers={"Origin": "http://testserver"})
    assert same.url.path == "/login"


def test_cookie_is_locked_down_behind_https(owner):
    answer = owner.post(
        "/login",
        data={"username": "ana", "password": PASSWORD},
        headers={"X-Forwarded-Proto": "https"},
        follow_redirects=False,
    )
    cookie = answer.headers["set-cookie"].lower()
    assert "secure" in cookie and "httponly" in cookie and "samesite=lax" in cookie


def sign_in(client, password, address="203.0.113.5", username="ana"):
    return client.post(
        "/login",
        data={"username": username, "password": password},
        headers={"X-Forwarded-For": address},
    )


def test_a_stranger_cannot_lock_a_reader_out(app, owner):
    stranger = TestClient(app)
    assert [sign_in(stranger, "x").status_code for _ in range(9)][-1] == 429
    # Neither a new phone elsewhere nor a signed-in reader notices.
    assert sign_in(TestClient(app), PASSWORD, "198.51.100.7").url.path == "/"
    new = {"current": PASSWORD, "password": "a different password"}
    assert owner.post("/you/password", data=new).url.path == "/you"


def test_a_known_device_gets_in_whatever_strangers_do(app, owner):
    owner.post("/logout")
    # Guesses from many addresses stop when the username's total is reached.
    codes = [sign_in(TestClient(app), "x", f"198.51.100.{n}").status_code for n in range(101)]
    assert codes == [401] * 100 + [429]
    assert sign_in(TestClient(app), PASSWORD, "192.0.2.1").status_code == 429
    assert sign_in(owner, PASSWORD, "198.51.100.1").url.path == "/"


def test_a_known_device_is_limited_too(app, owner):
    owner.post("/logout")
    codes = [sign_in(owner, "x", f"198.51.100.{n}").status_code for n in range(9)]
    assert codes == [401] * 8 + [429]


def test_a_device_is_known_only_for_its_own_reader_and_password(app, owner):
    ben = owner.join("ben")
    codes = [sign_in(ben, "x").status_code for _ in range(9)]
    assert codes[-1] == 429
    assert sign_in(ben, PASSWORD).status_code == 429
    phone = TestClient(app)
    sign_in(phone, PASSWORD, "192.0.2.9")
    phone.post("/logout")
    owner.post("/you/password", data={"current": PASSWORD, "password": "a different password"})
    assert [sign_in(phone, "x", "192.0.2.10").status_code for _ in range(9)][-1] == 429
    assert sign_in(owner, "a different password", "192.0.2.10").url.path == "/"


def test_ipv6_neighbours_count_as_one_visitor(app, owner):
    codes = [sign_in(TestClient(app), "x", f"2001:db8::{n:x}").status_code for n in range(1, 10)]
    assert codes == [401] * 8 + [429]


def test_strangers_files_are_refused_unread(app, owner, monkeypatch):
    from starlette.formparsers import FormParser, MultiPartParser

    def unread(*_, **__):
        raise AssertionError("the form was read")

    monkeypatch.setattr(MultiPartParser, "__init__", unread)
    monkeypatch.setattr(FormParser, "__init__", unread)
    stranger = TestClient(app, follow_redirects=False)
    stranger.cookies.set("betterreads_session", "made-up")
    for path in ("/import", "/book/OL1W/covers/upload"):
        answer = stranger.post(path, files={"image": ("a.jpg", b"x" * 100_000, "image/jpeg")})
        assert (answer.status_code, answer.headers["location"]) == (303, "/login")
    for path in ("/login", "/join/abc"):
        assert stranger.post(path, data={"username": "x" * 20_000}).status_code == 413
    assert owner.post("/add", data={"title": "x" * 1_100_000}).status_code == 413
