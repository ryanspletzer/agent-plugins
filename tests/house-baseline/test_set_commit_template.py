"""Tests for the repo-baseline skill's set_commit_template script.

Loads plugins/house-baseline/skills/repo-baseline/scripts/set_commit_template.py
by path. The decisions are tested on plain data; the clone flow runs real
``git config`` against empty repos in a temp directory.
"""

import importlib.util
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "plugins/house-baseline/skills/repo-baseline/scripts/set_commit_template.py"


@pytest.fixture(scope="module")
def sct():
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
def test_outcomes(sct, has_template, current, apply, outcome):
    assert sct.decide(has_template, current, apply)[0] == outcome


def test_a_kept_clone_names_its_template(sct):
    assert "~/other" in sct.decide(True, "~/other", True)[1]


@pytest.mark.parametrize(
    ("args", "fragment"),
    [
        ((False, [], []), "git root"),
        ((True, [], []), "no repos found"),
        ((True, ["a"], ["a", "zzz"]), "zzz"),
    ],
)
def test_blocked_reasons(sct, args, fragment):
    assert any(fragment in reason for reason in sct.evaluate(*args))


def test_a_ready_run_is_not_blocked(sct):
    assert sct.evaluate(True, ["a"], ["a"]) == []


def test_select_names(sct):
    assert sct.select_names(["b", "a"], []) == ["a", "b"]
    assert sct.select_names(["b", "a"], ["b"]) == ["b"]


def test_exit_codes(sct):
    assert sct.exit_code({"blocked": [], "repos": [{"outcome": "SET"}]}) == 0
    assert sct.exit_code({"blocked": ["x"], "repos": []}) == 2
    assert sct.exit_code({"blocked": [], "repos": [{"outcome": "FAILED"}]}) == 1


# --- The clone flow -------------------------------------------------------


@pytest.fixture
def world(tmp_path, monkeypatch):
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


def run(sct, world, *extra):
    result = sct.run(sct.parse_args(["--git-root", str(world), *extra]))
    return result, {repo["repo"]: repo["outcome"] for repo in result["repos"]}


def template_of(sct, world, name):
    return sct.local_template(world / name)


def test_a_dry_run_sets_nothing(sct, world):
    _, outcomes = run(sct, world)
    assert outcomes == {"other": "KEPT", "with": "WOULD_SET", "without": "SKIPPED"}
    assert template_of(sct, world, "with") is None


def test_apply_sets_only_the_clone_that_needs_it(sct, world):
    _, outcomes = run(sct, world, "--apply")
    assert outcomes == {"other": "KEPT", "with": "SET", "without": "SKIPPED"}
    assert template_of(sct, world, "with") == ".gitmessage"
    assert template_of(sct, world, "without") is None
    assert template_of(sct, world, "other") == "mine.txt"


def test_a_second_apply_is_in_sync(sct, world):
    run(sct, world, "--apply")
    _, outcomes = run(sct, world, "--apply")
    assert outcomes["with"] == "IN_SYNC"


def test_a_global_template_does_not_count_as_the_clone_own(sct, world, tmp_path):
    (tmp_path / "gitconfig").write_text("[commit]\n\ttemplate = ~/.gitmessage\n", encoding="utf-8")
    _, outcomes = run(sct, world)
    assert outcomes["with"] == "WOULD_SET"


def test_repo_limits_the_run_and_an_unknown_name_blocks_it(sct, world):
    _, outcomes = run(sct, world, "--repo", "with")
    assert list(outcomes) == ["with"]
    result, outcomes = run(sct, world, "--repo", "zzz")
    assert result["blocked"]
    assert outcomes == {}
    assert sct.format_report(result).startswith("BLOCKED")


def test_report_lists_each_clone_and_the_counts(sct, world):
    result, _ = run(sct, world)
    report = sct.format_report(result)
    assert "WOULD_SET with" in report
    assert "  reason: commit.template is already mine.txt" in report
    assert report.splitlines()[-1] == "1 KEPT, 1 SKIPPED, 1 WOULD_SET"
