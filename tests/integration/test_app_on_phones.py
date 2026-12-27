"""Syllabix as an app on phones and computers: what the browsers read about it, and the card that offers it. (What the card does is in
tests/e2e/jsdom/install.test.js, how it all works in a browser in tests/e2e/install.e2e.js.)"""
import json
import re
import struct

import pytest


@pytest.fixture
def app_manifest(anon):
    answer = anon.get("/static/site.webmanifest")
    assert answer.status_code == 200
    return json.loads(answer.get_data(as_text=True))


def test_it_opens_like_an_app(app_manifest):
    assert app_manifest["name"] == app_manifest["short_name"] == "Syllabix" and app_manifest["display"] == "standalone"
    assert app_manifest["id"] == "/login"                               # with another one, everybody who has the app would get a second one
    assert app_manifest["start_url"] == "/login" and app_manifest["scope"] == "/"
    assert app_manifest["theme_color"] == app_manifest["background_color"] == "#09090B" and app_manifest["lang"] == "en"


def test_its_icons_are_there_in_the_size_they_say(anon, app_manifest):
    shapes = []
    for icon in app_manifest["icons"]:
        answer = anon.get(icon["src"])
        assert answer.status_code == 200 and answer.mimetype == icon["type"] == "image/png", icon
        width, height = struct.unpack(">II", answer.get_data()[16:24])
        assert icon["sizes"] == f"{width}x{height}", icon
        shapes.append((width, icon.get("purpose", "any")))
    assert sorted(shapes) == [(192, "any"), (512, "any"), (512, "maskable")]             # what Chrome asks for, and the one that Android cuts to shape


def test_its_shortcuts_lead_to_pages(app_manifest, client, anon):
    shortcuts = {shortcut["name"]: shortcut["url"] for shortcut in app_manifest["shortcuts"]}
    assert shortcuts == {"Planner": "/planner", "Calendar": "/calendar", "Focus Mode": "/focus"}
    for name, url in shortcuts.items():
        assert f"<title>{name} — Syllabix</title>" in client.get(url, xhr=False).get_data(as_text=True)
        assert "/login" in anon.get(url).headers["Location"]


OFFERS = ("/dashboard", "/planner")
OTHERS = ("/calendar", "/focus", "/analytics", "/ai", "/settings", "/docs", "/weekly-reset")


def card(html):
    """How often the card is in a page, whether it waits for its script, and where that is."""
    return len(re.findall(r'<aside class="install" id="installBanner"[^>]* hidden>', html)), html.count("/static/install.css"), html.count("/static/install.js")


def test_it_is_offered_where_students_are_not_busy(client, anon):
    for url in OFFERS:
        html = client.get(url, xhr=False).get_data(as_text=True)
        assert card(html) == (1, 1, 1), url
        assert html.index("/static/shell.js") < html.index("/static/notify.js") < html.index("/static/install.js"), url      # it asks them who is in front
        assert html.index("</main>") < html.index('id="installBanner"'), url
    assert card(anon.get("/").get_data(as_text=True)) == (1, 1, 1)
    for url in OTHERS:
        assert card(client.get(url, xhr=False).get_data(as_text=True)) == (0, 0, 0), url
    for url in "/login", "/signup", "/about", "/privacy":
        assert card(anon.get(url).get_data(as_text=True)) == (0, 0, 0), url


def test_every_page_knows_the_app(client, anon):
    for who, urls in ((client, OFFERS + OTHERS), (anon, ("/", "/login", "/signup", "/about", "/privacy", "/terms", "/contact"))):
        for url in urls:
            assert who.get(url, **({"xhr": False} if who is client else {})).get_data(as_text=True).count('<link rel="manifest" href="/static/site.webmanifest') == 1, url


def test_the_card_the_bell_and_the_guide_give_the_same_directions(client):
    def words(html):
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html))
    page = client.get("/dashboard", xhr=False).get_data(as_text=True)
    [iphone] = re.findall(r'<ol class="install-steps" data-steps="iphone".*?</ol>', page, re.S)
    steps = [words(step).strip() for step in re.findall(r"<li>(.*?)</li>", iphone, re.S)]
    bell = client.get("/static/notify.js").get_data(as_text=True)
    assert len(steps) == 3 and steps[0] in bell and steps[1] in bell
    guide = words(client.get("/docs", xhr=False).get_data(as_text=True))
    assert "tap Share, scroll down, choose “Add to Home Screen”" in guide and "it needs an internet connection" in guide
