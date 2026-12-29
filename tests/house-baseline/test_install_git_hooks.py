"""Tests for the repo-baseline skill's install_git_hooks script.

Loads plugins/house-baseline/skills/repo-baseline/scripts/install_git_hooks.py
by path. The decisions are tested on plain data; the clone flow runs real git
against empty repos in a temp directory, with a stand-in for prek on PATH that
records the hook the way prek does on Git 2.54 and later.
"""

import importlib.util
import subprocess
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "plugins/house-baseline/skills/repo-baseline/scripts/install_git_hooks.py"
MINE = "https://github.com/ryanspletzer/with.git"
FAKE_PREK = """#!/bin/sh
[ -f fail-install ] && { echo "prek: boom" >&2; exit 1; }
[ "$*" = "install --hook-type pre-commit --allow-missing-config" ] || exit 3
git config --local --add prek.managedhook pre-commit
"""


@pytest.fixture(scope="module")
def igh() -> ModuleType:
    spec = importlib.util.spec_from_file_location("install_git_hooks", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- Pure decisions -------------------------------------------------------


@pytest.mark.parametrize(
    ("has_config", "origin", "installed", "apply", "outcome"),
    [
        (False, MINE, False, True, "SKIPPED"),
        (True, None, False, True, "SKIPPED"),
        (True, "https://github.com/someone/else.git", False, True, "SKIPPED"),
        (True, MINE, True, True, "IN_SYNC"),
        (True, MINE, False, False, "WOULD_INSTALL"),
        (True, MINE, False, True, "INSTALLED"),
    ],
)
def test_outcomes(
    igh: ModuleType,
    has_config: bool,
    origin: str | None,
    installed: bool,
    apply: bool,
    outcome: str,
) -> None:
    assert igh.decide(has_config, origin, "ryanspletzer", installed, apply)[0] == outcome


@pytest.mark.parametrize(
    ("url", "owner"),
    [
        ("https://github.com/ryanspletzer/agent-plugins.git", "ryanspletzer"),
        ("https://github.com/ryanspletzer/agent-plugins", "ryanspletzer"),
        ("git@github.com:RyanSpletzer/agent-plugins.git", "RyanSpletzer"),
        ("ssh://git@github.com/ryanspletzer/agent-plugins.git", "ryanspletzer"),
        ("https://example.com/ryanspletzer/agent-plugins.git", None),
        ("/srv/git/agent-plugins", None),
        (None, None),
    ],
)
def test_origin_owner(igh: ModuleType, url: str | None, owner: str | None) -> None:
    assert igh.origin_owner(url) == owner


def test_the_owner_match_ignores_case(igh: ModuleType) -> None:
    origin = "git@github.com:RyanSpletzer/x.git"
    assert igh.decide(True, origin, "ryanspletzer", False, False)[0] == "WOULD_INSTALL"


@pytest.mark.parametrize(
    ("args", "fragment"),
    [
        ((False, [], [], True), "git root"),
        ((True, [], [], True), "no repos found"),
        ((True, ["a"], ["a", "zzz"], True), "zzz"),
        ((True, ["a"], [], False), "prek is not on PATH"),
    ],
)
def test_blocked_reasons(
    igh: ModuleType, args: tuple[bool, list[str], list[str], bool], fragment: str
) -> None:
    assert any(fragment in reason for reason in igh.evaluate(*args))


def test_a_ready_run_is_not_blocked(igh: ModuleType) -> None:
    assert igh.evaluate(True, ["a"], ["a"], True) == []


def test_exit_codes(igh: ModuleType) -> None:
    assert igh.exit_code({"blocked": [], "repos": [{"outcome": "INSTALLED"}]}) == 0
    assert igh.exit_code({"blocked": ["x"], "repos": []}) == 2
    assert igh.exit_code({"blocked": [], "repos": [{"outcome": "FAILED"}]}) == 1


# --- The clone flow -------------------------------------------------------


def git(path: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=path, check=True, capture_output=True)


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Three clones: mine with a config, mine without, and someone else's with one."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    prek = bin_dir / "prek"
    prek.write_text(FAKE_PREK, encoding="utf-8")
    prek.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin", prepend=":")
    root = tmp_path / "git"
    for name, owner in (("with", "ryanspletzer"), ("without", "ryanspletzer"), ("theirs", "x")):
        root.mkdir(exist_ok=True)
        git(root, "init", "--quiet", name)
        git(root / name, "remote", "add", "origin", f"https://github.com/{owner}/{name}.git")
    for name in ("with", "theirs"):
        (root / name / ".pre-commit-config.yaml").write_text("repos: []\n", encoding="utf-8")
    (root / "not-a-clone").mkdir()
    return root


def run(igh: ModuleType, world: Path, *extra: str) -> tuple[dict[str, Any], dict[str, str]]:
    result = igh.run(igh.parse_args(["--git-root", str(world), *extra]))
    return result, {repo["repo"]: repo["outcome"] for repo in result["repos"]}


def test_a_dry_run_installs_nothing(igh: ModuleType, world: Path) -> None:
    _, outcomes = run(igh, world)
    assert outcomes == {"theirs": "SKIPPED", "with": "WOULD_INSTALL", "without": "SKIPPED"}
    assert not igh.hook_installed(world / "with")


def test_apply_installs_only_in_my_clone_with_a_config(igh: ModuleType, world: Path) -> None:
    _, outcomes = run(igh, world, "--apply")
    assert outcomes == {"theirs": "SKIPPED", "with": "INSTALLED", "without": "SKIPPED"}
    assert igh.hook_installed(world / "with")
    assert not igh.hook_installed(world / "theirs")


def test_a_second_apply_is_in_sync(igh: ModuleType, world: Path) -> None:
    run(igh, world, "--apply")
    _, outcomes = run(igh, world, "--apply")
    assert outcomes["with"] == "IN_SYNC"


def test_a_hook_script_that_runs_prek_counts_as_installed(igh: ModuleType, world: Path) -> None:
    hooks = world / "with" / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    (hooks / "pre-commit").write_text("#!/bin/sh\nexec prek hook-impl\n", encoding="utf-8")
    _, outcomes = run(igh, world)
    assert outcomes["with"] == "IN_SYNC"


def test_another_tool_hook_script_does_not_count(igh: ModuleType, world: Path) -> None:
    hooks = world / "with" / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    (hooks / "pre-commit").write_text("#!/bin/sh\nexec other-tool\n", encoding="utf-8")
    _, outcomes = run(igh, world)
    assert outcomes["with"] == "WOULD_INSTALL"


def test_a_failed_install_is_reported_with_its_error(igh: ModuleType, world: Path) -> None:
    (world / "with" / "fail-install").write_text("", encoding="utf-8")
    result, outcomes = run(igh, world, "--apply")
    assert outcomes["with"] == "FAILED"
    assert "boom" in igh.format_report(result)
    assert igh.exit_code(result) == 1


def test_clone_adds_a_clone_outside_the_git_root(
    igh: ModuleType, world: Path, tmp_path: Path
) -> None:
    home = tmp_path / "home"
    git(tmp_path, "init", "--quiet", "home")
    git(home, "remote", "add", "origin", "git@github.com:ryanspletzer/macos-dotfiles.git")
    (home / ".pre-commit-config.yaml").write_text("repos: []\n", encoding="utf-8")
    _, outcomes = run(igh, world, "--apply", "--clone", str(home))
    assert outcomes[str(home)] == "INSTALLED"
    assert igh.hook_installed(home)


def test_clone_that_is_not_a_clone_blocks_the_run(igh: ModuleType, world: Path) -> None:
    result, outcomes = run(igh, world, "--clone", str(world / "not-a-clone"))
    assert any("not a clone" in reason for reason in result["blocked"])
    assert outcomes == {}


def test_a_missing_prek_blocks_the_run(
    igh: ModuleType, world: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    result, _ = run(igh, world)
    assert result["blocked"] == ["prek is not on PATH"]
    assert igh.format_report(result).startswith("BLOCKED")


def test_repo_limits_the_run_and_an_unknown_name_blocks_it(igh: ModuleType, world: Path) -> None:
    _, outcomes = run(igh, world, "--repo", "with")
    assert list(outcomes) == ["with"]
    result, outcomes = run(igh, world, "--repo", "zzz")
    assert result["blocked"]
    assert outcomes == {}


def test_report_lists_each_clone_and_the_counts(igh: ModuleType, world: Path) -> None:
    result, _ = run(igh, world)
    report = igh.format_report(result)
    assert "WOULD_INSTALL with" in report
    assert "  reason: origin is not one of ryanspletzer's repos" in report
    assert report.splitlines()[-1] == "2 SKIPPED, 1 WOULD_INSTALL"
