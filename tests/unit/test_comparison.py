"""The comparison on the landing page (templates/partials/comparison.html). Whether a mark is right only a person can check, against the sources
it names. That the table is complete and says what the text around it says, these tests can."""
import os
import re

import pytest
from jinja2 import Environment, FileSystemLoader

TEMPLATES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "templates")


@pytest.fixture(scope="module")
def table():
    page = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=True).get_template("partials/comparison.html").render()
    head, *rows = re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.S)
    text = lambda html: " ".join(re.sub(r"<[^>]+>", " ", html).split())  # noqa: E731
    return {"page": page, "criteria": [text(c) for c in re.findall(r"<th[^>]*>(.*?)</th>", head, re.S)][1:],
            "rows": {text(re.sub(r"<small>.*?</small>", "", re.search(r"<th[^>]*>(.*?)</th>", row, re.S)[1])):
                     re.findall(r'<td class="is-(yes|no)">.*?<span class="sr-only">([^<]+)</span>', row, re.S) for row in rows}}


def test_every_product_has_an_answer_to_every_criterion(table):
    assert len(table["criteria"]) == len(set(table["criteria"])) == 9 and len(table["rows"]) == 13
    for name, cells in table["rows"].items():
        assert len(cells) == 9, name
        assert all((mark == "yes") == said.startswith("Yes") for mark, said in cells), name          # the color says the same as the word
    with open(os.path.join(TEMPLATES, "home.html"), encoding="utf-8") as fh:
        page = fh.read()
    assert "Compared with twelve alternatives" in page and "Coursework asks nine things of a tool." in page


def test_syllabix_comes_last_and_is_the_only_one_with_all_of_them(table):
    *others, last = table["rows"].items()
    assert last == ("Syllabix", [("yes", "Yes")] * 9)
    for name, cells in others:
        assert 0 < sum(mark == "yes" for mark, _said in cells) < 9, name                              # "Each alternative offers some of them"


def test_each_statement_about_a_product_has_a_source_a_meaning_and_a_date(table):
    sources = dict((name, url) for url, name in re.findall(r'<a href="(https://[^"]+)"[^>]*>([^<]+)</a>', table["page"]))
    assert set(sources) == set(table["rows"]) - {"Paper planner", "Syllabix"} and len(set(sources.values())) == len(sources)
    assert [name for name in re.findall(r"<dt>([^<]+)</dt>", table["page"])] == table["criteria"]
    assert re.search(r"Checked in [A-Z][a-z]+ 20\d\d against published information", table["page"]) and "found no documentation of it" in table["page"]
