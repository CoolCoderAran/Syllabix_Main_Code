"""The settings page and the list of settings (settings_store.SETTINGS) say the same: one control for each, in its section, with exactly
the choices and the limits that the server accepts."""
import json
import re
from html.parser import HTMLParser

import pytest

import settings_store
from settings_store import SETTINGS

VOID = {"meta", "link", "input", "br", "img", "use"}


class Page(HTMLParser):
    """Every element as a dict of its attributes, with ``tag``, ``text`` (its own) and ``parents``."""

    def __init__(self, html):
        super().__init__()
        self.all, self.open = [], []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        node = {"tag": tag, "text": "", "parents": tuple(self.open), **{name: value or "" for name, value in attrs}}
        self.all.append(node)
        if tag not in VOID:
            self.open.append(node)

    def handle_startendtag(self, tag, attrs):
        self.all.append({"tag": tag, "text": "", "parents": tuple(self.open), **{name: value or "" for name, value in attrs}})

    def handle_endtag(self, tag):
        while self.open and self.open.pop()["tag"] != tag:
            pass

    def handle_data(self, data):
        if self.open:
            self.open[-1]["text"] += data

    def having(self, name, inside=None):
        return [node for node in self.all if name in node and (inside is None or inside in node["parents"])]


@pytest.fixture(scope="module")
def html(make_client):
    return make_client().get("/settings", xhr=False).get_data(as_text=True)


@pytest.fixture(scope="module")
def page(html):
    return Page(html)


@pytest.fixture(scope="module")
def controls(page):
    """``{setting: its control}``"""
    return {key: node for node in page.having("data-setting") for key in node["data-setting"].split()}


def around(node, name):
    return next(parent[name] for parent in reversed(node["parents"]) if name in parent)


def test_every_setting_has_one_control_in_its_section(page, controls):
    keys = [key for node in page.having("data-setting") for key in node["data-setting"].split()]
    assert sorted(keys) == sorted(SETTINGS)
    wrong = {key: around(node, "data-section") for key, node in controls.items() if around(node, "data-section") != SETTINGS[key]["section"]}
    assert wrong == {}


@pytest.mark.parametrize("key", [key for key, spec in SETTINGS.items() if spec["type"] == "choice"])
def test_a_choice_offers_what_the_server_takes(page, controls, key):
    node = controls[key]
    offered = [option.get("value", option.get("data-value")) for option in page.all if node in option["parents"] and (option["tag"] == "option" or option.get("role") == "radio")]
    assert sorted(offered) == sorted(SETTINGS[key]["choices"])


@pytest.mark.parametrize("key", [key for key, spec in SETTINGS.items() if spec["type"] == "int" and key != "default_priority"])
def test_a_number_has_the_limits_of_the_server(controls, key):
    node = controls[key]
    assert (node["type"] in ("number", "range"), int(node["min"]), int(node["max"])) == (True, SETTINGS[key]["min"], SETTINGS[key]["max"])
    assert int(node["step"]) and (SETTINGS[key]["default"] - SETTINGS[key]["min"]) % int(node["step"]) == 0           # a slider can go back to it


def test_the_priority_has_a_button_for_each(page, controls):
    offered = [int(node["data-value"]) for node in page.having("data-value", inside=controls["default_priority"])]
    assert offered == list(range(SETTINGS["default_priority"]["min"], SETTINGS["default_priority"]["max"] + 1))


@pytest.mark.parametrize("key", [key for key, spec in SETTINGS.items() if spec["type"] == "text"])
def test_a_text_can_be_as_long_as_the_server_takes(controls, key):
    assert int(controls[key]["maxlength"]) == SETTINGS[key]["maxlen"]


def test_a_switch_for_what_is_on_or_off(controls):
    assert {controls[key].get("type") for key, spec in SETTINGS.items() if spec["type"] == "bool"} == {"checkbox"}


def test_every_id_is_there_once_and_every_name_is_an_address(page):
    """/settings#focus opens a section, /settings#focus_sound a row. So no two may have the same name."""
    ids = [node["id"] for node in page.having("id")]
    assert sorted(set(ids)) == sorted(ids)
    sections, rows = [node["data-section"] for node in page.having("data-section")], [node["data-row"] for node in page.having("data-row")]
    assert len(set(sections + rows)) == len(sections + rows)
    assert [node["data-nav"] for node in page.having("data-nav")] == sections                               # the list has them in the same order
    assert not {key for key in SETTINGS if key in sections}


def test_everything_a_label_or_a_description_points_to_is_there(page):
    ids = {node["id"] for node in page.having("id")}
    missing = {f'{name}="{node[name]}"' for name in ("for", "aria-labelledby", "aria-describedby", "aria-controls", "list")
               for node in page.having(name) for target in node[name].split() if target not in ids}
    assert missing == set()


def test_what_depends_on_another_setting_names_a_real_one(page):
    for node in page.having("data-needs"):
        key, _, value = node["data-needs"].partition("=")
        assert (value in SETTINGS[key]["choices"]) if value else SETTINGS[key]["type"] == "bool", node["data-needs"]


def test_the_buttons_that_set_several_at_once_set_something_valid(page, make_client):
    presets = [json.loads(node["data-preset"]) for node in page.having("data-preset")]
    assert len(presets) == 6
    for values in presets:
        user = make_client()
        answer = user.post("/api/settings", json={"changes": values})
        assert answer.status_code == 200, answer.get_json()
        assert {key: answer.get_json()["settings"][key] for key in values} == values


def test_the_page_knows_the_values_and_what_to_go_back_to(html):
    data = json.loads(re.search(r'<script type="application/json" id="settings-data">(.*?)</script>', html, re.S).group(1))
    assert set(data["settings"]) == {*SETTINGS, "username", "member_since", "new_email"}
    assert data["defaults"] == settings_store.RESTORABLE


def test_the_week_starts_on_the_students_first_day(make_client):
    user = make_client()
    def days():                                                                                             # noqa: E306
        return "".join(node["data-day"] for node in Page(user.get("/settings", xhr=False).get_data(as_text=True)).having("data-day"))
    assert days() == "6012345"
    user.post("/api/settings", json={"changes": {"week_start": "monday"}})
    assert days() == "0123456"
