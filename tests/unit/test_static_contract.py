"""Static front-end contract, no server needed: the four themes define the full semantic token
set, themed stylesheets use tokens instead of literal colours, required assets exist, and the
production build checks for them."""
import json
import os
import re
import shutil
import subprocess

import pytest

import settings_store

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
THEMES = ("obsidian", "modern", "glass", "midnight")
TOKENS = ["--bg-canvas", "--bg-surface", "--bg-elevated", "--border-hairline", "--text-primary", "--text-secondary",
          "--accent-primary", "--accent-soft"]
LITERAL_COLOUR = r"#[0-9a-fA-F]{3,8}\b|rgba?\("


def read(path):
    with open(os.path.join(ROOT, path), encoding="utf-8") as fh:
        return fh.read()


def test_exactly_four_themes_with_obsidian_as_the_default():
    assert settings_store.THEMES == THEMES and settings_store.DEFAULT_THEME == "obsidian"


@pytest.mark.parametrize("theme", THEMES)
def test_every_theme_defines_the_full_semantic_contract(theme):
    css = read("static/hub.css")
    block = re.search(r'(?:^|\n)(?:[^\n{]*\[data-theme="%s"\][^\n{]*)\{(.*?)\n\}' % theme, css, re.S).group(1)
    assert [v for v in TOKENS if v + ":" not in block] == []


def _colour(css):
    if css.startswith("#"):
        return [int(css[i:i + 2], 16) for i in (1, 3, 5)] + [1.0]
    parts = [float(n) for n in re.findall(r"[\d.]+", css)]
    return parts if len(parts) == 4 else parts + [1.0]


def _over(top, under):
    return [top[i] * top[3] + under[i] * (1 - top[3]) for i in range(3)] + [1.0]


def _contrast(a, b):
    def light(colour):
        r, g, b = (v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in (c / 255 for c in colour[:3]))
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    hi, lo = sorted((light(a), light(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _rule(selector):
    """What hub.css sets for a selector: ``{"--text-muted": "#90909B", ...}``"""
    block = re.search(r"(?m)^(?:[^\n{]*, )?%s(?:,[^\n{]*)? \{(.*?)\}(?=\n)" % re.escape(selector), read("static/hub.css"), re.S).group(1)
    return {name: value.strip() for name, value in re.findall(r"(--[\w-]+):\s*([^;]+);", block)}


def _looks():
    """Every theme with every accent, with and without more contrast."""
    accents = settings_store.SETTINGS["accent"]["choices"]
    return [pytest.param(theme, accent, more, id=" ".join(filter(None, (theme, accent, "more contrast" * more)))) for theme in THEMES for accent in accents for more in (False, True)]


@pytest.mark.parametrize("theme, accent, more", _looks())
def test_text_tokens_are_readable_on_every_layer(theme, accent, more):
    """WCAG AA (4.5:1) for the pairs hub.css promises, with transparent layers laid on each other the way the pages do it and
    on every colour of a gradient. tests/e2e/a11y.e2e.js looks at the rendered pages."""
    here = '[data-theme="modern"]' if theme == "modern" else ""
    css = {**_rule(f'[data-theme="{theme}"]'), **(_rule(f'{here}[data-accent="{accent}"]') if accent != "theme" else {}),
           **(_rule(f'{here}[data-high-contrast="true"]') if more else {})}
    token = {name: _colour(value) for name, value in css.items() if re.match(r"#|rgba?\(", value)}
    canvas = [_colour(c) for c in re.findall(r"#[0-9A-Fa-f]{6}", css["--canvas-image"])] or [token["--bg-canvas"]]
    surface = [_over(token["--bg-surface"], c) for c in canvas]
    raised = [_over(token["--bg-elevated"], c) for c in surface]
    layers = canvas + surface + raised
    weak = []

    def expect(text, backgrounds, what, least=4.5):
        worst = min(_contrast(token[text], b) for b in backgrounds)
        if worst < least:
            weak.append(f"{text} on {what}: {worst:.2f}:1")
    for text in ("--text-primary", "--text-secondary", "--text-muted", "--accent-text"):
        expect(text, layers, "the page, a panel or a raised box")
        expect(text, [_over(token["--accent-soft"], b) for b in layers], "an accent tint")
    for status in ("--success", "--warning", "--danger"):
        expect(status, layers + [_over(token[status + "-soft"], b) for b in layers], "a layer or its own tint")
    expect("--on-accent", [token["--accent-primary"], token["--accent-hover"]], "a button")
    expect("--accent-primary", canvas + surface, "the page (a bar or a switch)", 3)
    assert weak == []


def test_an_accent_never_looks_like_a_status():
    """In the calendar green, yellow and grey are other calendars, and red is for errors."""
    from colorsys import rgb_to_hls
    for theme in THEMES:
        here = '[data-theme="modern"]' if theme == "modern" else ""
        hue = lambda css: rgb_to_hls(*(v / 255 for v in _colour(css)[:3]))[0] * 360                      # noqa: E731
        taken = [hue(_rule(f'[data-theme="{theme}"]')[status]) for status in ("--success", "--warning", "--danger")]
        for accent in settings_store.SETTINGS["accent"]["choices"][1:-1]:                                # (graphite has no hue)
            mine = hue(_rule(f'{here}[data-accent="{accent}"]')["--accent-primary"])
            assert min(min(abs(mine - other), 360 - abs(mine - other)) for other in taken) > 20, (theme, accent)


def test_the_whole_look_is_there_before_the_first_paint():
    """The size and the motion used to be set by a script at the end of the page: everything jumped when it had loaded."""
    look = read("templates/partials/look.html")
    for key in [*(key for key, spec in settings_store.SETTINGS.items() if spec["section"] == "appearance")]:
        assert f'data-{key.replace("_", "-")}="{{{{ user_prefs.{key}' in look, key
    for page in ("ai", "analytics", "calendar", "dashboard", "docs", "planner", "settings", "study", "weekly_reset"):
        html = read(f"templates/{page}.html")
        assert """<html lang="en" {% include 'partials/look.html' %}>""" in html and html.index("theme-boot.js") < html.index("hub.css"), page


def test_pages_measure_the_window_by_the_interface_size():
    """With "Large" everything is a tenth larger, and 100vh was as well: the message field of Syllabix AI lay below the window."""
    for name in ("ai", "analytics", "calendar", "dashboard", "docs", "hub", "planner-workspace", "settings", "shell", "study", "tour", "weekly_reset"):
        css = re.sub(r"/\*.*?\*/", "", read(f"static/{name}.css"), flags=re.S).replace("--vh100: calc(100vh / var(--size)); --vw100: calc(100vw / var(--size));", "")
        assert not re.search(r"\b100(vh|vw|dvh)\b", css), name


def test_nothing_is_reserved_for_a_mouse():
    """What a stylesheet shows on :hover alone, a finger or a keyboard never finds. (What the pages make of it: a11y.e2e.js.)"""
    lost = []
    for name in sorted(os.listdir(os.path.join(ROOT, "static"))):
        if not name.endswith(".css") or name == "landing-tailwind.css":
            continue
        css = re.sub(r"/\*.*?\*/", "", read("static/" + name), flags=re.S)
        for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
            if ":hover" in selector and re.search(r"(?<![\w-])(opacity: 1|visibility: visible|width: auto|display: (?!none))", body):
                if ":focus" not in selector:
                    lost.append(f"{name}: {selector.strip()}")
    assert lost == []


def test_obsidian_matches_the_brief():
    css = read("static/hub.css")
    for token in ("--bg-canvas: #09090B", "--bg-surface: #111114", "--border-hairline: rgba(255, 255, 255, 0.08)",
                  "--text-primary: #FAFAFA", "--text-secondary: #A1A1AA"):
        assert token in css


def test_dashboard_and_shell_css_only_use_literal_colours_for_the_theme_swatches():
    css = read("static/dashboard.css") + read("static/shell.css")
    assert len(re.findall(LITERAL_COLOUR, css)) == 8            # the 4 theme-preview swatches x 2 stops


@pytest.mark.parametrize("sheet", ["static/tour.css", "static/analytics.css", "static/docs.css"])
def test_feature_stylesheets_are_fully_theme_driven(sheet):
    css = read(sheet)
    assert "var(--" in css
    assert re.findall(LITERAL_COLOUR, css) == []


def test_tour_css_uses_the_semantic_tokens():
    tour = read("static/tour.css")
    assert all(t in tour for t in ("var(--bg-elevated)", "var(--border-hairline)", "var(--text-primary)",
                                   "var(--accent-primary)"))


@pytest.mark.parametrize("path", [
    "static/vendor/driver/driver.js.iife.js", "static/vendor/driver/driver.css", "static/vendor/driver/LICENSE",
    "static/onboarding.js", "static/tour.js", "templates/partials/onboarding_modal.html",
    "templates/partials/sample_banner.html", "backend/sample_seeder.py", "backend/terra_context.py",
    "backend/onboarding.py", "static/planner_nlp.js", "static/analytics.js", "static/study.js",
    "static/vendor/alpine/alpine.min.js", "static/vendor/alpine/LICENSE", "static/site.js", "static/ticker.js",
])
def test_required_files_exist(path):
    assert os.path.isfile(os.path.join(ROOT, path))


def test_the_build_fails_fast_when_a_runtime_file_is_missing():
    build = read("build.sh")
    for path in ("static/tour.js", "static/vendor/driver/driver.js.iife.js", "templates/partials/onboarding_modal.html",
                 "backend/sample_seeder.py", "backend/terra_context.py", "backend/guide.py", "templates/docs.html",
                 "templates/partials/shortcuts.html", "static/shortcuts.js", "static/vendor/alpine/alpine.min.js", "static/site.js",
                 "templates/partials/site_links.html", "static/ticker.js", "templates/partials/focus_pill.html"):
        assert path in build


def test_tailwind_scans_the_partials_and_scripts_that_use_its_classes():
    config = read("tailwind.config.js")
    assert all(x in config for x in ("partials/onboarding_modal.html", "partials/sample_banner.html",
                                     "static/onboarding.js", "static/tour.js"))


def test_no_test_scripts_ship_inside_the_backend_package():
    assert not [n for n in os.listdir(os.path.join(ROOT, "backend")) if re.search(r"(smoke|_test)\.py$|^test_", n)]


def test_tests_wait_on_conditions_never_on_fixed_sleeps():
    """A fixed sleep is either too short on a slow machine (a flake) or too long everywhere else. Tests wait
    on conditions: Playwright's waits, tests/e2e/jsdom/wait.js, or a polling loop with a deadline."""
    polling_loops = {os.path.join("tests", "support", "dbtools.py"),      # polls the pool until idle, with a deadline
                     os.path.join("tests", "smoke.py"),                   # asks the containers until they answer, with a deadline
                     os.path.join("tests", "e2e", "jsdom", "wait.js"),    # the condition-wait helpers themselves
                     os.path.join("tests", "unit", "test_static_contract.py")}
    fixed = re.compile(r"\bwaitForTimeout\(|\btime\.sleep\(|(?<![\w.])sleep\(|setTimeout\(\s*r\s*,\s*[1-9]")
    offenders = []
    for folder, dirs, files in os.walk(os.path.join(ROOT, "tests")):
        dirs[:] = [d for d in dirs if d not in ("node_modules", "__pycache__", ".out")]
        for name in files:
            if not name.endswith((".py", ".js")):
                continue
            rel = os.path.relpath(os.path.join(folder, name), ROOT)
            if rel in polling_loops:
                continue
            with open(os.path.join(folder, name), encoding="utf-8") as fh:
                offenders += [f"{rel}:{n}" for n, line in enumerate(fh, 1) if fixed.search(line)]
    assert not offenders, offenders


# --------------------------------------------------------------------------- what the pages load
def files_of(folder, *endings):
    for where, dirs, names in os.walk(os.path.join(ROOT, folder)):
        dirs[:] = [d for d in dirs if d != "vendor"]
        yield from (os.path.relpath(os.path.join(where, name), ROOT) for name in sorted(names) if name.endswith(endings))


def test_everything_but_the_typeface_comes_from_our_own_server():
    """Two scripts used to come from content delivery networks. Some schools block those: the demo on the landing page was an empty
    frame, its menu dead, and the buttons of Syllabix AI had no icons. The privacy policy promises it now."""
    outside, loaded = set(), 0
    for path in files_of("templates", ".html"):
        page = re.sub(r"{#.*?#}|<!--.*?-->", "", read(path), flags=re.S)
        for tag in re.findall(r"<(?:script|link|img|iframe|source|audio|video|object|embed|form)\b[^>]*>", page):
            loaded += 1
            outside |= {(path, host) for host in re.findall(r"""(?:src|href|action|data)=["']\s*(?:https?:)?//([^/"']+)""", tag)}
    for path in files_of("static", ".js", ".css"):
        outside |= {(path, host) for host in re.findall(r"""(?:url\(|@import|import\(|importScripts\(|fetch\(|\.src *=|new Worker\(|new EventSource\()\s*["']?(?:https?:)?//([^/"')]+)""", read(path))}
    assert loaded > 100 and {host for _path, host in outside} == {"fonts.googleapis.com", "fonts.gstatic.com"}, sorted(outside)


def test_nobody_reads_the_number_of_an_error():
    """ "Request failed (HTTP 502)." says nothing to a student. The server has words for what goes wrong; without them it is "please try again"."""
    for script in sorted(f for f in os.listdir(os.path.join(ROOT, "static")) if f.endswith(".js")):
        assert not re.search(r"""["'`][^"'`\n]*(?:HTTP|error|failed)[ (]+(?:["'`]\s*\+|\$\{)\s*\w+\.status""", read(f"static/{script}")), script


def test_midnight_is_00_in_every_browser():
    """``hour12: false`` makes it 24:00 in some of them. ``hourCycle: "h23"`` says what is meant."""
    for script in sorted(f for f in os.listdir(os.path.join(ROOT, "static")) if f.endswith(".js")):
        assert not re.search(r"hour12:(?!\s*true\b)", read(f"static/{script}")), script


def test_nobody_counts_versions_by_hand():
    """url_for writes what is in the file into its address (backend/static_files.py)."""
    for path in files_of("templates", ".html"):
        assert not re.search(r"[?&]v=|[\"'(]/static/", read(path)), path


def test_every_icon_is_in_the_sprite_and_every_symbol_is_an_icon_somewhere():
    sprite = read("templates/partials/icons.html")
    symbols = re.findall(r'<symbol id="i-([a-z0-9-]+)"', sprite)
    text = "".join(read(p) for folder in ("templates", "static", "backend") for p in files_of(folder, ".html", ".js", ".py") if not p.endswith("icons.html"))
    asked = set(re.findall(r"#i-([a-z0-9-]+)", text))
    assert len(symbols) == len(set(symbols)) and asked - set(symbols) == set()
    assert [name for name in symbols if name not in asked and not re.search(rf"""["']{name}["']""", text)] == []
    assert "<symbol" not in sprite[:sprite.index("#}")]


def test_the_samples_of_the_landing_page_add_up():
    """Hours, subtasks and "more blocks" are typed in. One sample planned a review for after the class it was due in, and Sunday
    afternoon for somebody who has practice until six."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node isn't installed")
    script = """
        const parts = {}; let ready;
        globalThis.window = { matchMedia: () => ({ matches: true }) };
        globalThis.document = { addEventListener: (_name, f) => { ready = f; } };
        globalThis.Alpine = { data: (name, make) => { parts[name] = make; } };
        require(process.argv[1]); ready();
        console.log(JSON.stringify(parts.sandbox().presets));"""
    out = subprocess.run([node, "-e", script, os.path.join(ROOT, "static", "landing-home.js")], capture_output=True, text=True, timeout=30, check=True)
    presets = {p["id"]: p for p in json.loads(out.stdout)}
    minutes = lambda clock, half: (int(clock.split(":")[0]) % 12 + 12 * (half == "PM")) * 60 + int(clock.split(":")[1])
    for name, sample in presets.items():
        tasks, subtasks, hours = re.match(r"(\d+) tasks became (\d+) subtasks across ([\d.]+) hours", sample["summary"]).groups()
        assert int(tasks) == len(sample["deadlines"]), name
        assert float(hours) == sum(day["h"] for day in sample["week"]), name
        assert all(day["h"] <= 4 for day in sample["week"]), name                     # "Dashed line is a 4 h daily cap"
        rest = 2 if "2 recovery blocks" in sample["summary"] else 1
        assert int(subtasks) + rest == len(sample["blocks"]) + sample["more"], name
        shown, spans = {}, []
        for block in sample["blocks"]:
            start, end, half = re.match(r"([\d:]+)\u2013([\d:]+) (AM|PM)", block["time"]).groups()
            begin, finish = minutes(start, half), minutes(end, half)
            assert begin < finish, block
            shown[block["day"]] = shown.get(block["day"], 0) + (finish - begin) / 60
            spans.append(("Mon Tue Wed Thu Fri Sat Sun".split().index(block["day"]), begin, finish))
        assert spans == sorted(spans), name
        for number, day in enumerate("Mon Tue Wed Thu Fri Sat Sun".split()):
            assert shown.get(day, 0) <= sample["week"][number]["h"], (name, day)
    evenings = [int(b["time"].split(":")[0]) for b in presets["voice"]["blocks"]]
    assert min(evenings) >= 6 and all("PM" in b["time"] for b in presets["voice"]["blocks"])              # "Practice until 6 PM daily"
    assert presets["voice"]["week"][5]["h"] == 0                                                           # "Sat night blocked"
    assert not [b for b in presets["ap"]["blocks"] if "AM" in b["time"]]                                   # "No mornings"
    review = [n for n, b in enumerate(presets["syllabus"]["blocks"]) if b["title"].startswith("Peer review")]
    assert [presets["syllabus"]["blocks"][n]["day"] for n in review] == ["Tue"]                            # "BEFORE Wed class"
