"""The git hooks and the Makefile run the same version of each tool.

`.pre-commit-config.yaml` pins the tools prek runs before a commit, and the
`Makefile` pins the ones CI runs. A tool pinned in both has one version, and
the `repo-baseline` template matches this repo's hooks.
"""

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
HOOKS = REPO / ".pre-commit-config.yaml"
TEMPLATE = REPO / "plugins/house-baseline/skills/repo-baseline/assets/pre-commit-config.yaml"
# `name==1.2.3` (PyPI) or `name@1.2.3` (npm) inside additional_dependencies.
HOOK_PIN_RE = re.compile(r"additional_dependencies: \[([\w.-]+)(?:==|@)([\w.]+)\]")
# `name@1.2.3` anywhere in the Makefile: uvx, uvx --from, and npx all use it.
MAKE_PIN_RE = re.compile(r"(?<![\w.-])([\w.-]+)@(\d[\w.]*)")


def hook_pins(path: Path) -> dict[str, set[str]]:
    pins: dict[str, set[str]] = {}
    for name, version in HOOK_PIN_RE.findall(path.read_text(encoding="utf-8")):
        pins.setdefault(name, set()).add(version)
    return pins


def make_pins() -> dict[str, str]:
    return dict(MAKE_PIN_RE.findall((REPO / "Makefile").read_text(encoding="utf-8")))


def test_every_hook_tool_is_pinned() -> None:
    text = HOOKS.read_text(encoding="utf-8")
    assert text.count("additional_dependencies:") == len(HOOK_PIN_RE.findall(text))


@pytest.mark.parametrize("name", sorted(hook_pins(HOOKS)))
def test_a_hook_runs_the_version_the_makefile_runs(name: str) -> None:
    assert name in make_pins(), f"{name} is pinned in the hooks but not in the Makefile"
    assert hook_pins(HOOKS)[name] == {make_pins()[name]}


@pytest.mark.parametrize("name", sorted(hook_pins(TEMPLATE)))
def test_the_template_pins_what_this_repo_pins(name: str) -> None:
    assert hook_pins(TEMPLATE)[name] == hook_pins(HOOKS)[name]
