"""The Python rule engine is the reference for the one in Go, and a part of its answers is on file for Go's own tests
(engine-go/internal/lisp/testdata/python_answers.json). Is it still what Python says? And do the tests use the Go that builds the engine?"""
import json
import os
import re

from support import rule_answers

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")


def test_the_answers_on_file_are_still_the_ones_python_gives():
    with open(rule_answers.FILE, encoding="utf-8") as file:
        filed = json.load(file)
    now = json.loads(json.dumps(rule_answers.answers()))
    for part in ("programs", "rules"):
        changed = [(old, new) for old, new in zip(filed[part], now[part]) if old != new]
        assert changed == [], "If the rule language is meant to change: python tests/support/rule_answers.py, then make Go agree"
    assert filed == now
    assert len(filed["programs"]) > 350 and len(filed["rules"]) > 100
    said = {program["error"]["code"] for program in filed["programs"] if "error" in program}
    assert {"SYNTAX_ERROR", "COMPILE_ERROR", "FORBIDDEN_SYMBOL", "RUNTIME_ERROR", "DEPTH_LIMIT", "STEP_LIMIT", "MEMORY_LIMIT"} <= said


def test_the_go_that_is_tested_is_the_one_that_builds_the_engine():
    """Only the two newest versions of Go get security updates, so this one has to move twice a year, in three files."""
    def found(name, pattern):                                                               # noqa: E306
        with open(os.path.join(ROOT, name), encoding="utf-8") as file:
            return re.findall(pattern, file.read(), re.M)
    [built] = found("Dockerfile", r"^FROM golang:([\d.]+)-")
    assert found("engine-go/Dockerfile", r"^FROM golang:([\d.]+)-") == [built]
    assert found(".github/workflows/ci.yml", r'^ *go-version: "([\d.]+)"') == [built]
    [oldest] = found("engine-go/go.mod", r"^go ([\d.]+)$")
    assert [int(n) for n in oldest.split(".")] <= [int(n) for n in built.split(".")]
