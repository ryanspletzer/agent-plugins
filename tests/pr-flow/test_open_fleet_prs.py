"""Tests for the open-fleet-prs skill's script.

Loads plugins/pr-flow/skills/open-fleet-prs/scripts/open_fleet_prs.py by path.
The pure decisions are tested on plain data. The worktree flow runs real git
against a local bare origin in a temp directory, with the GitHub lookups and
``gh`` stubbed, so nothing here touches the network or a real clone.
"""

import argparse
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "plugins/pr-flow/skills/open-fleet-prs/scripts/open_fleet_prs.py"

URL = "https://github.com/ryanspletzer/demo"
BRANCH = "chore/add-marker"
MESSAGE = "chore: add a marker file\n\nWhy.\n"
WRITE_MARKER = [sys.executable, "-c", "open('marker.txt', 'w').write('x\\n')"]
DO_NOTHING = [sys.executable, "-c", "pass"]
EXIT_THREE = [sys.executable, "-c", "import sys; print('boom'); sys.exit(3)"]


@pytest.fixture(scope="module")
def fleet() -> ModuleType:
    spec = importlib.util.spec_from_file_location("open_fleet_prs", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- Pure decisions -------------------------------------------------------


def blocked(fleet: ModuleType, **overrides: object) -> list[str]:
    values = {
        "message": MESSAGE,
        "pr_body": "What.\n",
        "branch": BRANCH,
        "house": True,
        "git_root_exists": True,
        "found": ["a", "b"],
        "wanted": [],
    }
    values.update(overrides)
    return fleet.evaluate(**values)


def test_a_ready_run_is_not_blocked(fleet: ModuleType) -> None:
    assert blocked(fleet) == []


@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        ({"message": None}, "message file"),
        ({"pr_body": "  \n"}, "PR body file"),
        ({"branch": "feature/x"}, "TYPE/kebab-slug"),
        ({"message": "Add a marker\n"}, "TYPE(scope)"),
        ({"message": "chore: add a marker\nno blank line\n"}, "blank line"),
        ({"git_root_exists": False, "found": []}, "git root"),
        ({"found": []}, "no repos found"),
        ({"wanted": ["a", "zzz"]}, "zzz"),
    ],
)
def test_blocked_reasons(fleet: ModuleType, overrides: dict[str, object], fragment: str) -> None:
    reasons = blocked(fleet, **overrides)
    assert len(reasons) == 1, reasons
    assert fragment in reasons[0]


def test_no_house_rules_skips_the_format_checks(fleet: ModuleType) -> None:
    assert blocked(fleet, house=False, branch="whatever", message="Add a marker\n") == []


def test_select_names(fleet: ModuleType) -> None:
    assert fleet.select_names(["b", "a", "c"], []) == ["a", "b", "c"]
    assert fleet.select_names(["b", "a", "c"], ["c", "a"]) == ["a", "c"]


@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        ({"origin": None}, "no origin"),
        ({"origin_owner": "someone-else"}, "does not belong"),
        ({"origin_owner": None}, "does not belong"),
        ({"is_fork": True}, "fork"),
        ({"is_archived": True}, "archived"),
        ({"branch_local": True}, "exists locally"),
        ({"branch_remote": True}, "exists on origin"),
    ],
)
def test_skip_reasons(fleet: ModuleType, overrides: dict[str, object], fragment: str) -> None:
    facts = {**fleet.empty_facts(), "origin": URL, "origin_owner": "RyanSpletzer", **overrides}
    assert fragment in fleet.skip_reason(facts, "ryanspletzer", BRANCH)


def test_an_owned_repo_is_visited(fleet: ModuleType) -> None:
    facts = {**fleet.empty_facts(), "origin": URL, "origin_owner": "RyanSpletzer"}
    assert fleet.skip_reason(facts, "ryanspletzer", BRANCH) is None


def test_build_commands(fleet: ModuleType) -> None:
    commands = fleet.build_commands(BRANCH, "chore: x", "/m", "/b", URL, draft=True)
    assert [argv[:2] for argv in commands] == [
        ["git", "switch"],
        ["git", "commit"],
        ["git", "push"],
        ["gh", "pr"],
    ]
    assert commands[2] == ["git", "push", "-u", "origin", BRANCH]
    assert commands[3][-1] == "--draft"
    flat = [arg for argv in commands for arg in argv]
    assert not {"--force", "-f", "--no-verify", "--no-gpg-sign"} & set(flat)
    assert "--draft" not in fleet.build_commands(BRANCH, "chore: x", "/m", "/b", URL, False)[3]


def test_exit_codes(fleet: ModuleType) -> None:
    assert fleet.exit_code({"blocked": ["x"], "repos": []}) == 2
    assert fleet.exit_code({"blocked": [], "repos": [{"outcome": "FAILED"}]}) == 1
    outcomes = ["OPENED", "WOULD_OPEN", "UNCHANGED", "SKIPPED"]
    assert fleet.exit_code({"blocked": [], "repos": [{"outcome": o} for o in outcomes]}) == 0


def test_the_command_is_everything_after_the_separator(fleet: ModuleType) -> None:
    args = fleet.parse_args(
        ["--branch", BRANCH, "--message-file", "m", "--pr-body-file", "b", "--", "sed", "-i", "x"]
    )
    assert args.command == ["sed", "-i", "x"]
    assert not args.apply


# --- The worktree flow, with real git ------------------------------------


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout.strip()


@pytest.fixture
def world(fleet: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """A git root holding one clone of a local bare origin, and the run's files."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    (tmp_path / "gitconfig").write_text(
        "[user]\n\tname = Test\n\temail = test@example.invalid\n[init]\n\tdefaultBranch = main\n"
    )
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "--bare", str(origin))
    root = tmp_path / "git"
    root.mkdir()
    clone = root / "demo"
    git(root, "clone", str(origin), "demo")
    (clone / "README.md").write_text("demo\n")
    git(clone, "add", "README.md")
    git(clone, "commit", "-m", "chore: start")
    git(clone, "push", "origin", "main")
    # The clone has work in progress that the run must leave alone.
    (clone / "README.md").write_text("demo, edited locally\n")
    (clone / "scratch.txt").write_text("untracked\n")

    message = tmp_path / "message.txt"
    message.write_text(MESSAGE)
    body = tmp_path / "body.md"
    body.write_text("What.\n")

    gh_calls = []

    def fake_gh(args: list[str], cwd: str | None = None) -> subprocess.CompletedProcess[str]:
        gh_calls.append(args)
        if args[:2] == ["repo", "view"]:
            repo = {
                "isFork": False,
                "isArchived": False,
                "url": URL,
                "defaultBranchRef": {"name": "main"},
            }
            return subprocess.CompletedProcess(args, 0, json.dumps(repo), "")
        return subprocess.CompletedProcess(args, 0, f"{URL}/pull/7\n", "")

    monkeypatch.setattr(fleet.open_pr, "run_gh", fake_gh)
    # A local path is not a GitHub URL, so name the owner the URL would give.
    monkeypatch.setattr(fleet.open_pr, "origin_owner", lambda url: "ryanspletzer")

    def argv(*command: str, apply: bool = False) -> argparse.Namespace:
        base = ["--git-root", str(root), "--branch", BRANCH]
        base += ["--message-file", str(message), "--pr-body-file", str(body)]
        if apply:
            base.append("--apply")
        return fleet.parse_args([*base, "--", *command])

    return {"clone": clone, "origin": origin, "argv": argv, "gh_calls": gh_calls}


def assert_clone_untouched(world: dict[str, Any]) -> None:
    clone = world["clone"]
    assert git(clone, "symbolic-ref", "--short", "HEAD") == "main"
    assert (clone / "README.md").read_text() == "demo, edited locally\n"
    assert (clone / "scratch.txt").read_text() == "untracked\n"
    assert not (clone / "marker.txt").exists()
    assert git(clone, "worktree", "list", "--porcelain").count("worktree ") == 1


def test_dry_run_reports_the_change_and_leaves_nothing(
    fleet: ModuleType, world: dict[str, Any]
) -> None:
    result = fleet.run(world["argv"](*WRITE_MARKER))
    assert result["blocked"] == []
    [repo] = result["repos"]
    assert repo["outcome"] == "WOULD_OPEN"
    assert repo["files"] == ["marker.txt"]
    assert_clone_untouched(world)
    assert git(world["clone"], "branch", "--list", BRANCH) == ""
    assert git(world["origin"], "branch", "--list", BRANCH) == ""
    assert [call[:2] for call in world["gh_calls"]] == [["repo", "view"]]
    assert fleet.exit_code(result) == 0


def test_apply_commits_pushes_and_opens(fleet: ModuleType, world: dict[str, Any]) -> None:
    result = fleet.run(world["argv"](*WRITE_MARKER, apply=True))
    [repo] = result["repos"]
    assert repo["outcome"] == "OPENED", repo
    assert repo["pr_url"] == f"{URL}/pull/7"
    assert_clone_untouched(world)
    origin = world["origin"]
    assert git(origin, "log", "-1", "--format=%s", BRANCH) == "chore: add a marker file"
    assert git(origin, "show", "--name-only", "--format=", BRANCH) == "marker.txt"
    assert git(origin, "rev-parse", f"{BRANCH}~1") == git(origin, "rev-parse", "main")
    create = world["gh_calls"][-1]
    assert create[:2] == ["pr", "create"]
    assert create[create.index("--title") + 1] == "chore: add a marker file"


def test_a_second_apply_skips_the_repo(fleet: ModuleType, world: dict[str, Any]) -> None:
    fleet.run(world["argv"](*WRITE_MARKER, apply=True))
    [repo] = fleet.run(world["argv"](*WRITE_MARKER, apply=True))["repos"]
    assert repo["outcome"] == "SKIPPED"
    assert "already exists" in repo["reason"]


def test_a_command_that_changes_nothing(fleet: ModuleType, world: dict[str, Any]) -> None:
    [repo] = fleet.run(world["argv"](*DO_NOTHING, apply=True))["repos"]
    assert repo["outcome"] == "UNCHANGED"
    assert_clone_untouched(world)
    assert git(world["clone"], "branch", "--list", BRANCH) == ""


def test_a_failing_command(fleet: ModuleType, world: dict[str, Any]) -> None:
    result = fleet.run(world["argv"](*EXIT_THREE, apply=True))
    [repo] = result["repos"]
    assert repo["outcome"] == "FAILED"
    assert "exited 3" in repo["error"]
    assert "boom" in repo["error"]
    assert_clone_untouched(world)
    assert fleet.exit_code(result) == 1


def test_a_failed_commit_removes_the_empty_branch(
    fleet: ModuleType, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    real_git = fleet.open_pr.run_git

    def failing_commit(args: list[str], cwd: str | None = None) -> subprocess.CompletedProcess[str]:
        if args[0] == "commit":
            return subprocess.CompletedProcess(args, 1, "", "signing failed")
        return real_git(args, cwd)

    monkeypatch.setattr(fleet.open_pr, "run_git", failing_commit)
    [repo] = fleet.run(world["argv"](*WRITE_MARKER, apply=True))["repos"]
    assert repo["outcome"] == "FAILED"
    assert "signing failed" in repo["error"]
    assert repo["left_behind"] == "nothing was left behind"
    assert_clone_untouched(world)
    assert git(world["clone"], "branch", "--list", BRANCH) == ""


def test_a_failed_push_keeps_the_local_branch(
    fleet: ModuleType, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    real_git = fleet.open_pr.run_git

    def failing_push(args: list[str], cwd: str | None = None) -> subprocess.CompletedProcess[str]:
        if args[0] == "push":
            return subprocess.CompletedProcess(args, 1, "", "rejected")
        return real_git(args, cwd)

    monkeypatch.setattr(fleet.open_pr, "run_git", failing_push)
    [repo] = fleet.run(world["argv"](*WRITE_MARKER, apply=True))["repos"]
    assert repo["outcome"] == "FAILED"
    assert "was not pushed" in repo["left_behind"]
    assert git(world["clone"], "log", "-1", "--format=%s", BRANCH) == "chore: add a marker file"
    assert_clone_untouched(world)


def test_a_repo_of_another_owner_is_skipped_without_asking_github(
    fleet: ModuleType, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fleet.open_pr, "origin_owner", lambda url: "someone-else")
    [repo] = fleet.run(world["argv"](*WRITE_MARKER, apply=True))["repos"]
    assert repo["outcome"] == "SKIPPED"
    assert world["gh_calls"] == []


def test_report_lists_each_repo_and_the_counts(fleet: ModuleType) -> None:
    result = {
        "branch": BRANCH,
        "subject": "chore: add a marker file",
        "blocked": [],
        "repos": [
            {**fleet.new_record("a"), "outcome": "OPENED", "pr_url": "u", "files": ["x"]},
            {**fleet.new_record("b"), "outcome": "FAILED", "error": "one\ntwo"},
            {**fleet.new_record("c"), "outcome": "SKIPPED", "reason": "why"},
        ],
    }
    report = fleet.format_report(result)
    assert "OPENED a\n  u\n  files: x" in report
    assert "  error: one\n    two" in report
    assert report.splitlines()[-1] == "1 FAILED, 1 OPENED, 1 SKIPPED"
    assert fleet.format_report({"blocked": ["nope"]}) == "BLOCKED\n  blocked: nope"


def test_apply_opens_over_rest_when_graphql_is_refused(
    fleet: ModuleType, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []

    def cloud_gh(args: list[str], cwd: str | None = None) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        if args[0] != "api":
            refusal = "HTTP 403: GitHub GraphQL is not available from Claude Code sessions"
            return subprocess.CompletedProcess(args, 1, "", refusal)
        if "POST" in args:
            return subprocess.CompletedProcess(args, 0, f"{URL}/pull/7\n", "")
        repo = {"fork": False, "archived": False, "html_url": URL, "default_branch": "main"}
        return subprocess.CompletedProcess(args, 0, json.dumps(repo), "")

    monkeypatch.setattr(fleet.open_pr, "_rest_only", False)
    monkeypatch.setattr(fleet.open_pr, "run_gh", cloud_gh)
    result = fleet.run(world["argv"](*WRITE_MARKER, apply=True))
    [repo] = result["repos"]
    assert repo["outcome"] == "OPENED", repo
    assert repo["pr_url"] == f"{URL}/pull/7"
    create = calls[-1]
    slug = URL.removeprefix("https://github.com/")
    assert create[:4] == ["api", "--method", "POST", f"repos/{slug}/pulls"]
    assert f"head={BRANCH}" in create
    assert "base=main" in create
    assert_clone_untouched(world)
