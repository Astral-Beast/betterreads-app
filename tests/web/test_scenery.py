import re


def test_each_page_has_a_scene_the_script_can_draw(app, owner):
    script = owner.get("/static/scenery.js").text
    drawn = set(re.search(r"const SCENES = \{ (.+?) \}", script)[1].split(", "))
    shown = {}
    for path in ("/", "/search", "/log", "/you", "/book/OL1W", "/missing"):
        shown[path] = re.search(r'<body data-scene="(\w+)">', owner.get(path).text)[1]
    assert set(shown.values()) == drawn
    assert (shown["/"], shown["/search"], shown["/log"]) == ("leaf", "puddle", "dunes")
    assert shown["/you"] == "waterfall"


def test_colours_are_chosen_before_the_page_is_drawn(owner):
    page = owner.get("/you").text
    assert page.index('<script src="/static/theme.js"></script>') < page.index("app.css")
    assert re.findall(r'name="theme" value="(\w*)"', page) == ["dark", "light", "device"]
