"""Tests for the merge-fleet-prs skill's script.

Loads plugins/pr-flow/skills/merge-fleet-prs/scripts/merge_fleet_prs.py by path.
The pure decisions are tested on plain data. The per-repo flow runs over
empty clone directories in a temp directory, with the origin lookup, the pull
request read, and the merge-pr run stubbed, so nothing here touches the
network or a real clone.
"""

import argparse
import importlib.util
import os
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "plugins/pr-flow/skills/merge-fleet-prs/scripts/merge_fleet_prs.py"

OWNER = "ryanspletzer"
BRANCH = "chore/add-marker"


@pytest.fixture(scope="module")
def fleet() -> ModuleType:
    spec = importlib.util.spec_from_file_location("merge_fleet_prs", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def pull(**overrides: object) -> dict[str, Any]:
    values = {
        "number": 7,
        "url": f"https://github.com/{OWNER}/demo/pull/7",
        "state": "OPEN",
        "headRepositoryOwner": {"login": OWNER},
        "isCrossRepository": False,
    }
    values.update(overrides)
    return values


# --- Pure decisions -------------------------------------------------------


def test_a_ready_run_is_not_blocked(fleet: ModuleType) -> None:
    assert fleet.evaluate(BRANCH, True, ["a", "b"], []) == []


@pytest.mark.parametrize(
    ("args", "fragment"),
    [
        (("  ", True, ["a"], []), "empty"),
        (("main", True, ["a"], []), "long-lived"),
        ((BRANCH, False, [], []), "git root"),
        ((BRANCH, True, [], []), "no repos found"),
        ((BRANCH, True, ["a"], ["a", "zzz"]), "zzz"),
    ],
)
def test_blocked_reasons(
    fleet: ModuleType, args: tuple[str, bool, list[str], list[str]], fragment: str
) -> None:
    assert any(fragment in reason for reason in fleet.evaluate(*args))


@pytest.mark.parametrize(
    ("origin", "origin_owner", "fragment"),
    [
        (None, None, "no origin"),
        ("https://github.com/other/demo", "other", "does not belong"),
        ("https://example.com/demo", None, "does not belong"),
    ],
)
def test_origin_skip_reasons(
    fleet: ModuleType, origin: str | None, origin_owner: str | None, fragment: str
) -> None:
    assert fragment in fleet.origin_skip_reason(origin, origin_owner, OWNER)


def test_an_owned_origin_is_asked(fleet: ModuleType) -> None:
    assert (
        fleet.origin_skip_reason("https://github.com/RyanSpletzer/demo", "RyanSpletzer", OWNER)
        is None
    )


@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        ({"state": "MERGED"}, "already merged"),
        ({"state": "CLOSED"}, "closed"),
        ({"isCrossRepository": True}, "another repository"),
        ({"headRepositoryOwner": {"login": "someone-else"}}, "another repository"),
        ({"headRepositoryOwner": None}, "another repository"),
    ],
)
def test_pr_skip_reasons(fleet: ModuleType, overrides: dict[str, object], fragment: str) -> None:
    assert fragment in fleet.pr_skip_reason(pull(**overrides), OWNER)


def test_an_open_pull_request_of_the_owner_is_merged(fleet: ModuleType) -> None:
    assert fleet.pr_skip_reason(pull(), OWNER) is None


def test_no_pull_request_is_told_from_other_errors(fleet: ModuleType) -> None:
    assert fleet.no_pull_request('no pull requests found for branch "chore/add-marker"')
    assert not fleet.no_pull_request("HTTP 502: Bad Gateway")


@pytest.mark.parametrize(
    ("blocked", "outcomes", "code"),
    [
        ([], ["MERGED", "SKIPPED"], 0),
        ([], ["WOULD_MERGE"], 0),
        ([], ["MERGED", "BLOCKED"], 2),
        (["the git root is not a directory"], [], 2),
        ([], ["BLOCKED", "FAILED"], 1),
    ],
)
def test_exit_codes(fleet: ModuleType, blocked: list[str], outcomes: list[str], code: int) -> None:
    result = {"blocked": blocked, "repos": [{"outcome": outcome} for outcome in outcomes]}
    assert fleet.exit_code(result) == code


def test_a_dry_run_is_the_default(fleet: ModuleType) -> None:
    args = fleet.parse_args(["--branch", BRANCH])
    merge = fleet.merge_args(args, "URL")
    assert merge.dry_run is True
    assert merge.auto is False
    assert merge.method == "auto"
    assert merge.target == "URL"
    assert (
        fleet.merge_args(fleet.parse_args(["--branch", BRANCH, "--apply"]), "URL").dry_run is False
    )


# --- The per-repo flow ----------------------------------------------------


@pytest.fixture
def world(fleet: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Four clone directories, with git, GitHub, and merge-pr stubbed.

    ``pulls`` maps a repo name to the pull request read_pr returns, or to an
    error string; ``outcomes`` maps a repo name to the outcome merge-pr gives.
    """
    for name in ("alpha", "beta", "gamma", "theirs"):
        (tmp_path / name / ".git").mkdir(parents=True)
    (tmp_path / "not-a-clone").mkdir()
    state = {
        "pulls": {"alpha": pull(), "beta": pull(), "gamma": pull(), "theirs": pull()},
        "outcomes": {},
        "read": [],
        "merged": [],
    }

    def git_value(args: list[str], cwd: str | None = None) -> str:
        return f"https://github.com/{Path(cwd).name}/origin"

    def origin_owner(url: str) -> str:
        return "someone-else" if "/theirs/" in url else OWNER

    def read_pr(target: str) -> tuple[dict[str, Any] | None, str]:
        name = Path(os.getcwd()).name
        state["read"].append((name, target))
        found = state["pulls"][name]
        return (None, found) if isinstance(found, str) else (found, "")

    def run_merge(args: argparse.Namespace) -> dict[str, Any]:
        name = Path(os.getcwd()).name
        state["merged"].append((name, args.target, args.dry_run))
        result = fleet.merge_pr.new_result()
        result.update(
            outcome=state["outcomes"].get(name, "WOULD_MERGE" if args.dry_run else "MERGED"),
            number=7,
            title="chore: add a marker file",
            url=args.target,
        )
        return result

    monkeypatch.setattr(fleet.open_pr, "git_value", git_value)
    monkeypatch.setattr(fleet.open_pr, "origin_owner", origin_owner)
    monkeypatch.setattr(fleet.merge_pr, "read_pr", read_pr)
    monkeypatch.setattr(fleet.merge_pr, "run", run_merge)
    state["root"] = tmp_path
    return state


def run(
    fleet: ModuleType, world: dict[str, Any], *extra: str
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    args = fleet.parse_args(["--branch", BRANCH, "--git-root", str(world["root"]), *extra])
    result = fleet.run(args)
    return result, {repo["repo"]: repo for repo in result["repos"]}


def test_dry_run_plans_every_owned_repo_and_merges_nothing(
    fleet: ModuleType, world: dict[str, Any]
) -> None:
    result, repos = run(fleet, world)
    assert result["blocked"] == []
    assert [repos[name]["outcome"] for name in ("alpha", "beta", "gamma")] == ["WOULD_MERGE"] * 3
    assert all(dry for _, _, dry in world["merged"])
    assert "not-a-clone" not in repos


def test_apply_merges_each_pull_request_from_its_own_clone(
    fleet: ModuleType, world: dict[str, Any]
) -> None:
    before = os.getcwd()
    _, repos = run(fleet, world, "--apply")
    assert [repos[name]["outcome"] for name in ("alpha", "beta", "gamma")] == ["MERGED"] * 3
    assert world["merged"] == [
        (name, f"https://github.com/{OWNER}/demo/pull/7", False)
        for name in ("alpha", "beta", "gamma")
    ]
    assert world["read"] == [(name, BRANCH) for name in ("alpha", "beta", "gamma")]
    assert os.getcwd() == before


def test_a_repo_of_another_owner_is_skipped_without_asking_github(
    fleet: ModuleType, world: dict[str, Any]
) -> None:
    _, repos = run(fleet, world, "--apply")
    assert repos["theirs"]["outcome"] == "SKIPPED"
    assert "theirs" not in [name for name, _ in world["read"]]


def test_a_blocked_or_failed_repo_does_not_stop_the_rest(
    fleet: ModuleType, world: dict[str, Any]
) -> None:
    world["outcomes"] = {"alpha": "BLOCKED", "beta": "FAILED"}
    result, repos = run(fleet, world, "--apply")
    assert repos["alpha"]["outcome"] == "BLOCKED"
    assert repos["beta"]["outcome"] == "FAILED"
    assert repos["gamma"]["outcome"] == "MERGED"
    assert fleet.exit_code(result) == 1


def test_repos_without_an_open_pull_request_are_skipped(
    fleet: ModuleType, world: dict[str, Any]
) -> None:
    world["pulls"]["alpha"] = f'no pull requests found for branch "{BRANCH}"'
    world["pulls"]["beta"] = pull(state="MERGED")
    result, repos = run(fleet, world, "--apply")
    assert repos["alpha"]["outcome"] == "SKIPPED"
    assert BRANCH in repos["alpha"]["reason"]
    assert repos["beta"]["outcome"] == "SKIPPED"
    assert [name for name, _, _ in world["merged"]] == ["gamma"]
    assert fleet.exit_code(result) == 0


def test_an_unreadable_pull_request_fails_that_repo(
    fleet: ModuleType, world: dict[str, Any]
) -> None:
    world["pulls"]["alpha"] = "HTTP 502: Bad Gateway"
    result, repos = run(fleet, world, "--apply")
    assert repos["alpha"]["outcome"] == "FAILED"
    assert repos["alpha"]["error"] == "HTTP 502: Bad Gateway"
    assert repos["gamma"]["outcome"] == "MERGED"
    assert fleet.exit_code(result) == 1


def test_repo_limits_the_run(fleet: ModuleType, world: dict[str, Any]) -> None:
    _, repos = run(fleet, world, "--repo", "beta")
    assert list(repos) == ["beta"]


def test_a_blocked_run_visits_no_repo(fleet: ModuleType, world: dict[str, Any]) -> None:
    result, repos = run(fleet, world, "--repo", "zzz")
    assert result["blocked"]
    assert repos == {}
    assert world["read"] == []
    assert fleet.format_report(result).startswith("BLOCKED")


def test_report_lists_each_repo_and_the_counts(fleet: ModuleType, world: dict[str, Any]) -> None:
    world["outcomes"] = {"beta": "BLOCKED"}
    result, _ = run(fleet, world)
    report = fleet.format_report(result)
    assert f"branch: {BRANCH}" in report
    assert "WOULD_MERGE alpha" in report
    assert "BLOCKED beta" in report
    assert "SKIPPED theirs" in report
    assert "  reason: origin does not belong to ryanspletzer" in report
    assert "  #7  chore: add a marker file" in report
    assert report.splitlines()[-1] == "1 BLOCKED, 1 SKIPPED, 2 WOULD_MERGE"
