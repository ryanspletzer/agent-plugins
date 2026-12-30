"""Each skill eval case loads the plugin it sits under and can be scored.

`make eval` runs the cases against a model, which CI does not do. These checks
need no model: they catch a case that would load the wrong plugin, or none, or
that has nothing to grade it.
"""

import re
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
CASES = sorted(REPO.glob("tests/*/evals/*/prompt.md"))


def test_there_are_cases() -> None:
    assert CASES


@pytest.mark.parametrize("prompt", CASES, ids=lambda p: f"{p.parents[2].name}:{p.parent.name}")
def test_case(prompt: Path) -> None:
    match = re.match(r"---\n(.*?)\n---\n(.*)", prompt.read_text(encoding="utf-8"), re.DOTALL)
    assert match, "no frontmatter"
    frontmatter = yaml.safe_load(match.group(1))
    assert match.group(2).strip(), "no prompt"

    plugin = prompt.parents[2].name
    loaded = [(prompt.parent / entry).resolve() for entry in frontmatter["plugins"]]
    assert loaded == [REPO / "plugins" / plugin]

    # A grader that scores only the plugin arm is left out of a one-arm run's score.
    graders = sorted((prompt.parent / "graders").glob("*.md"))
    assert graders, "no grader"
    for grader in graders:
        text = grader.read_text(encoding="utf-8")
        assert re.search(r"^arm: both$", text, re.MULTILINE), grader.name
