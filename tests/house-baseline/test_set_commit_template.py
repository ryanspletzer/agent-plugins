"""Tests for the repo-baseline skill's set_commit_template script.

Loads plugins/house-baseline/skills/repo-baseline/scripts/set_commit_template.py
by path. The decisions are tested on plain data; the clone flow runs real
``git config`` against empty repos in a temp directory.
"""

import importlib.util
import subprocess
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "plugins/house-baseline/skills/repo-baseline/scripts/set_commit_template.py"


@pytest.fixture(scope="module")
def sct() -> ModuleType:
    spec = importlib.util.spec_from_file_location("set_commit_template", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- Pure decisions -------------------------------------------------------


@pytest.mark.parametrize(
    ("has_template", "current", "apply", "outcome"),
    [
        (False, None, True, "SKIPPED"),
        (False, ".gitmessage", True, "SKIPPED"),
        (True, ".gitmessage", True, "IN_SYNC"),
        (True, "~/other", True, "KEPT"),
        (True, None, False, "WOULD_SET"),
        (True, None, True, "SET"),
    ],
)
def test_outcomes(
    sct: ModuleType, has_template: bool, current: str | None, apply: bool, outcome: str
) -> None:
    assert sct.decide(has_template, current, apply)[0] == outcome


def test_a_kept_clone_names_its_template(sct: ModuleType) -> None:
    assert "~/other" in sct.decide(True, "~/other", True)[1]


@pytest.mark.parametrize(
    ("args", "fragment"),
    [
        ((False, [], []), "git root"),
        ((True, [], []), "no repos found"),
        ((True, ["a"], ["a", "zzz"]), "zzz"),
    ],
)
def test_blocked_reasons(
    sct: ModuleType, args: tuple[bool, list[str], list[str]], fragment: str
) -> None:
    assert any(fragment in reason for reason in sct.evaluate(*args))


def test_a_ready_run_is_not_blocked(sct: ModuleType) -> None:
    assert sct.evaluate(True, ["a"], ["a"]) == []


def test_select_names(sct: ModuleType) -> None:
    assert sct.select_names(["b", "a"], []) == ["a", "b"]
    assert sct.select_names(["b", "a"], ["b"]) == ["b"]


def test_exit_codes(sct: ModuleType) -> None:
    assert sct.exit_code({"blocked": [], "repos": [{"outcome": "SET"}]}) == 0
    assert sct.exit_code({"blocked": ["x"], "repos": []}) == 2
    assert sct.exit_code({"blocked": [], "repos": [{"outcome": "FAILED"}]}) == 1


# --- The clone flow -------------------------------------------------------


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Three clones: one with the template, one without, one naming another."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    root = tmp_path / "git"
    for name in ("with", "without", "other"):
        subprocess.run(["git", "init", "--quiet", str(root / name)], check=True)
    (root / "with" / ".gitmessage").write_text("\n# t\n", encoding="utf-8")
    (root / "other" / ".gitmessage").write_text("\n# t\n", encoding="utf-8")
    subprocess.run(["git", "config", "commit.template", "mine.txt"], cwd=root / "other", check=True)
    (root / "not-a-clone").mkdir()
    return root


def run(sct: ModuleType, world: Path, *extra: str) -> tuple[dict[str, Any], dict[str, str]]:
    result = sct.run(sct.parse_args(["--git-root", str(world), *extra]))
    return result, {repo["repo"]: repo["outcome"] for repo in result["repos"]}


def template_of(sct: ModuleType, world: Path, name: str) -> str | None:
    return sct.local_template(world / name)


def test_a_dry_run_sets_nothing(sct: ModuleType, world: Path) -> None:
    _, outcomes = run(sct, world)
    assert outcomes == {"other": "KEPT", "with": "WOULD_SET", "without": "SKIPPED"}
    assert template_of(sct, world, "with") is None


def test_apply_sets_only_the_clone_that_needs_it(sct: ModuleType, world: Path) -> None:
    _, outcomes = run(sct, world, "--apply")
    assert outcomes == {"other": "KEPT", "with": "SET", "without": "SKIPPED"}
    assert template_of(sct, world, "with") == ".gitmessage"
    assert template_of(sct, world, "without") is None
    assert template_of(sct, world, "other") == "mine.txt"


def test_a_second_apply_is_in_sync(sct: ModuleType, world: Path) -> None:
    run(sct, world, "--apply")
    _, outcomes = run(sct, world, "--apply")
    assert outcomes["with"] == "IN_SYNC"


def test_a_global_template_does_not_count_as_the_clone_own(
    sct: ModuleType, world: Path, tmp_path: Path
) -> None:
    (tmp_path / "gitconfig").write_text("[commit]\n\ttemplate = ~/.gitmessage\n", encoding="utf-8")
    _, outcomes = run(sct, world)
    assert outcomes["with"] == "WOULD_SET"


def test_repo_limits_the_run_and_an_unknown_name_blocks_it(sct: ModuleType, world: Path) -> None:
    _, outcomes = run(sct, world, "--repo", "with")
    assert list(outcomes) == ["with"]
    result, outcomes = run(sct, world, "--repo", "zzz")
    assert result["blocked"]
    assert outcomes == {}
    assert sct.format_report(result).startswith("BLOCKED")


def test_report_lists_each_clone_and_the_counts(sct: ModuleType, world: Path) -> None:
    result, _ = run(sct, world)
    report = sct.format_report(result)
    assert "WOULD_SET with" in report
    assert "  reason: commit.template is already mine.txt" in report
    assert report.splitlines()[-1] == "1 KEPT, 1 SKIPPED, 1 WOULD_SET"
