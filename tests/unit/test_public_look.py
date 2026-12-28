"""The public pages look like the app: the same colors, buttons, fields and typeface. They can't load hub.css, which would restyle them, so
static/landing-home.css repeats what they need. These tests notice when the app changes and the public pages don't."""
import os
import re

import pytest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
PUBLIC_STYLES = ("landing-home.css", "try_plan.css", "auth.css", "about.css", "legal.css")
PUBLIC_PAGES = ("home.html", "about.html", "simple_base.html", "legal_base.html", "auth_base.html")


def read(*path):
    with open(os.path.join(ROOT, *path), encoding="utf-8") as fh:
        return re.sub(r"/\*.*?\*/", "", fh.read(), flags=re.S)


def declarations(css, selector):
    """What a rule says, without its alternatives for other themes."""
    body = re.search(rf"^{re.escape(selector)} \{{(.*?)\}}", css, re.S | re.M)[1]
    return dict(re.findall(r"([\w-]+):\s*([^;]+);", " ".join(body.split())))


@pytest.fixture(scope="module")
def public():
    return read("static", "landing-home.css")


def test_the_colors_are_those_of_the_default_theme(public):
    app = declarations(read("static", "hub.css"), ':root, [data-theme="obsidian"]')
    ours = {name: value for name, value in declarations(public, ":root").items() if name not in ("--ink", "--panel", "--hair", "--fg", "--mute")}
    assert len(ours) > 15 and ours == {name: app.get(name) for name in ours}
    tailwind = dict(re.findall(r"^\s+(\w+): '(#\w+)'", read("tailwind.config.js"), re.M))
    assert tailwind == {"ink": app["--bg-canvas"], "panel": app["--bg-surface"], "raised": app["--bg-elevated"], "fg": app["--text-primary"], "mute": app["--text-secondary"],
                        "accent": app["--accent-primary"], "link": app["--accent-text"], "ok": app["--success"], "bad": app["--danger"]}


@pytest.mark.parametrize("selector", [".btn", ".btn:hover", ".btn-primary", ".btn-primary:hover", ".btn-ghost", ".btn-ghost:hover", ".btn-lg", ".btn:disabled"])
def test_the_buttons_are_those_of_the_app(public, selector):
    app = declarations(read("static", "shell.css"), selector)
    app.pop("backdrop-filter", None)                                    # only the glass theme has one
    assert declarations(public, selector) == app


@pytest.mark.parametrize("name", PUBLIC_STYLES)
def test_no_public_style_has_a_color_of_its_own(name):
    css = read("static", name).split("@media print")[0]
    css = re.sub(r":root \{.*?\}|\.sx-x \{.*?\}", "", css, flags=re.S)                         # the list of the colors, and the logo
    assert re.findall(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgb|hsl)a?\([^)]*\)", css) == []


@pytest.mark.parametrize("name", PUBLIC_PAGES)
def test_every_public_page_has_the_typeface_of_the_app_and_no_other(name):
    assert re.findall(r"family=([\w+]+)", read("templates", name)) == ["Plus+Jakarta+Sans"]
    assert "font-family" not in "".join(read("static", style) for style in PUBLIC_STYLES)
