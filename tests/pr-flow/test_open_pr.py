"""Tests for the open-pr skill's script.

Loads plugins/pr-flow/skills/open-pr/scripts/open_pr.py by path and exercises the
format validation, mode selection, every BLOCKED reason, command
construction, failure cleanup (with stubbed git and gh), and exit codes.
No git, gh, or network.
"""

import importlib.util
import subprocess
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "plugins/pr-flow/skills/open-pr/scripts/open_pr.py"

URL = "https://github.com/ryanspletzer/dotfiles"


@pytest.fixture(scope="module")
def op() -> ModuleType:
    spec = importlib.util.spec_from_file_location("open_pr", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def entry(rel: str, **overrides: object) -> dict[str, Any]:
    return {"given": rel, "rel": rel, "outside": False, "is_dir": False, **overrides}


@pytest.fixture
def facts(op: ModuleType) -> dict[str, Any]:
    """Facts of a ready run from the default branch; tests override them."""
    data = op.empty_facts()
    data.update(
        in_work_tree=True,
        root="/repo",
        current="main",
        default="main",
        has_origin=True,
        owned=True,
        repo_url=URL,
        files=[entry("a.txt")],
        status={"a.txt": " M"},
        branch_valid=True,
        message="feat: add thing\n\nWhy.\n",
        pr_body="What.\n",
    )
    return data


def only_reason(
    op: ModuleType, facts: dict[str, Any], fragment: str, requested: str | None = "feat/thing"
) -> None:
    reasons = op.evaluate(facts, requested, True)
    assert len(reasons) == 1, reasons
    assert fragment in reasons[0]


@pytest.mark.parametrize(
    "branch", ["feat/thing", "fix/a-b-2", "chore/refresh-uv-locks-20261222-101500", "revert/x"]
)
def test_good_branch_names(op: ModuleType, branch: str) -> None:
    assert op.branch_name_errors(branch) == []


@pytest.mark.parametrize(
    "branch",
    ["feature/thing", "thing", "feat/Thing", "feat/a_b", "feat/a--b", "feat/-a", "feat/a/b"],
)
def test_bad_branch_names(op: ModuleType, branch: str) -> None:
    assert op.branch_name_errors(branch)


@pytest.mark.parametrize(
    "subject",
    [
        "feat: add thing",
        "fix(shell): repair alias",
        "feat!: drop it",
        "refactor(api)!: rename",
        "chore: " + "x" * 65,
    ],
)
def test_good_subjects(op: ModuleType, subject: str) -> None:
    assert op.subject_errors(subject) == []


@pytest.mark.parametrize(
    ("subject", "fragment"),
    [
        ("add thing", "TYPE"),
        ("feature: add thing", "TYPE"),
        ("feat:add thing", "TYPE"),
        ("feat(): add thing", "TYPE"),
        ("feat: Add thing", "upper-case"),
        ("feat: add thing.", "period"),
        ("chore: " + "x" * 66, "73 characters"),
    ],
)
def test_bad_subjects(op: ModuleType, subject: str, fragment: str) -> None:
    errors = op.subject_errors(subject)
    assert len(errors) == 1
    assert fragment in errors[0]


def test_mode_selection(op: ModuleType) -> None:
    assert op.choose_mode("main", "main") == "A"
    assert op.choose_mode("feat/x", "main") == "B"
    assert op.choose_mode(None, "main") is None
    assert op.choose_mode("main", None) is None
    assert op.target_branch("A", "main", "feat/x") == "feat/x"
    assert op.target_branch("B", "feat/x", None) == "feat/x"


def test_ready_facts_have_no_reasons(op: ModuleType, facts: dict[str, Any]) -> None:
    assert op.evaluate(facts, "feat/thing", True) == []
    facts["current"] = "feat/thing"
    assert op.evaluate(facts, None, True) == []
    assert op.evaluate(facts, "feat/thing", True) == []


@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        ({"has_origin": False}, "no origin"),
        ({"is_fork": True}, "opened by hand"),
        ({"operation": "MERGE_HEAD"}, "in progress"),
        ({"files": [], "status": {}}, "no FILE"),
        ({"files": [entry("../x", outside=True)]}, "outside the work tree"),
        ({"files": [entry("d", is_dir=True)]}, "is a directory"),
        ({"files": [entry("b.txt")], "status": {}}, "no change to commit"),
        ({"status": {"a.txt": "UU"}}, "conflicts"),
        ({"status": {"a.txt": " M", "b.txt": "M "}}, "unnamed paths: b.txt"),
        ({"branch_valid": False}, "not a valid branch name"),
        ({"branch_local": True}, "already exists locally"),
        ({"branch_remote": True}, "already exists on origin"),
        ({"message": None}, "message file"),
        ({"pr_body": "  \n"}, "PR body file"),
        ({"message": "feat: add thing\nmore"}, "blank line"),
        ({"errors": ["gh repo view failed: x"]}, "gh repo view failed"),
    ],
)
def test_each_condition_blocks(
    op: ModuleType, facts: dict[str, Any], overrides: dict[str, object], fragment: str
) -> None:
    facts.update(overrides)
    only_reason(op, facts, fragment)


def test_branch_is_required_on_the_default_branch(op: ModuleType, facts: dict[str, Any]) -> None:
    only_reason(op, facts, "--branch is required", requested=None)


def test_branch_must_match_the_current_one(op: ModuleType, facts: dict[str, Any]) -> None:
    facts["current"] = "feat/other"
    only_reason(op, facts, "differs from the current branch")


def test_detached_head_and_outside_work_tree(op: ModuleType, facts: dict[str, Any]) -> None:
    facts["current"] = None
    only_reason(op, facts, "detached")
    empty = op.empty_facts()
    reasons = op.evaluate(empty, None, True)
    assert any("work tree" in r for r in reasons)
    assert any("no FILE" in r for r in reasons)
    assert any("message file" in r for r in reasons)


def test_every_reason_is_listed(op: ModuleType, facts: dict[str, Any]) -> None:
    facts.update(is_fork=True, pr_body="", branch_local=True)
    assert len(op.evaluate(facts, "feat/thing", True)) == 3


def test_house_rules_only_in_owned_repos_and_when_enabled(
    op: ModuleType, facts: dict[str, Any]
) -> None:
    facts.update(message="Whatever.", current="Topic")
    assert len(op.evaluate(facts, None, True)) >= 3
    assert op.evaluate(facts, None, False) == []
    facts["owned"] = False
    assert op.evaluate(facts, None, True) == []
    assert any("skipped" in n for n in op.build_notes(facts, "B", True, False))


def test_body_is_not_validated(op: ModuleType, facts: dict[str, Any]) -> None:
    facts["message"] = "feat: add thing\n\nAnything Goes." + "x" * 200
    assert op.evaluate(facts, "feat/thing", True) == []


def test_notes(op: ModuleType, facts: dict[str, Any]) -> None:
    facts["status"]["other.txt"] = " M"
    facts.update(behind=True, ahead=2)
    notes = op.build_notes(facts, "A", True, False)
    assert "left uncommitted (not named): other.txt" in notes
    assert any("behind origin/main" in n for n in notes)
    assert any("2 earlier commit" in n for n in notes)


def test_extra_types_extend_the_house_list(op: ModuleType) -> None:
    extra = ("post", "page")
    assert op.branch_name_errors("post/the-sacred-jedi-texts")
    assert op.branch_name_errors("post/the-sacred-jedi-texts", extra) == []
    assert op.subject_errors("post(draft): add headings", extra) == []
    assert op.subject_errors("post: Add headings", extra)
    assert op.branch_name_errors("feat/thing", extra) == []
    assert "post" in op.branch_name_errors("draft/thing", extra)[0]
    assert "post" in op.subject_errors("draft: thing", extra)[0]


def test_extra_types_reach_evaluate(op: ModuleType, facts: dict[str, Any]) -> None:
    facts.update(current="post/a-post", message="post: add a post\n\nWhy.\n")
    assert len(op.evaluate(facts, None, True)) == 2
    assert op.evaluate(facts, None, True, None, ("post",)) == []


@pytest.fixture
def made(op: ModuleType, facts: dict[str, Any]) -> dict[str, Any]:
    """Facts of a clean branch whose commits are made and were never pushed."""
    facts.update(current="feat/thing", files=[], status={}, message=None, ahead=20, head="abc")
    return facts


def test_no_commit_is_ready_on_a_branch_with_commits(op: ModuleType, made: dict[str, Any]) -> None:
    assert op.evaluate(made, None, True, "feat: add thing") == []
    made["status"] = {"other.txt": " M", "staged.txt": "M "}
    assert op.evaluate(made, None, True, "feat: add thing") == []
    made.update(pr_url=f"{URL}/pull/9", ahead=0, remote_head="old")
    assert op.evaluate(made, None, True, "feat: add thing") == []


@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        ({"current": "main"}, "already holds the commits"),
        ({"ahead": 0}, "no commits that are not on origin/main"),
        ({"remote_head": "def", "remote_diverged": True}, "merge them first"),
        ({"pr_url": f"{URL}/pull/9", "remote_head": "abc"}, "nothing to do"),
        ({"pr_body": None}, "PR body file"),
        ({"operation": "MERGE_HEAD"}, "in progress"),
        ({"is_fork": True}, "opened by hand"),
    ],
)
def test_no_commit_blocks(
    op: ModuleType, made: dict[str, Any], overrides: dict[str, object], fragment: str
) -> None:
    made.update(overrides)
    reasons = op.evaluate(made, None, True, "feat: add thing")
    assert len(reasons) == 1, reasons
    assert fragment in reasons[0]


def test_no_commit_checks_the_title_as_the_subject(op: ModuleType, made: dict[str, Any]) -> None:
    assert any("TYPE" in r for r in op.evaluate(made, None, True, "Add thing"))
    assert op.evaluate(made, None, False, "Add thing") == []


def test_option_reasons(op: ModuleType) -> None:
    assert op.option_reasons(False, None, "m", ["a"]) == []
    assert op.option_reasons(True, "feat: x", None, []) == []
    reasons = op.option_reasons(True, " ", "m", ["a"])
    assert [r.split()[0] for r in reasons] == ["--no-commit", "--message-file", "--no-commit"]
    assert "only for --no-commit" in op.option_reasons(False, "feat: x", "m", ["a"])[0]
    assert "lower-case" in op.option_reasons(False, None, "m", ["a"], ("post", "a|b"))[0]


def test_no_commit_notes(op: ModuleType, made: dict[str, Any]) -> None:
    made["status"] = {"other.txt": " M"}
    notes = op.build_notes(made, "B", True, False, True)
    assert notes == [
        "left uncommitted: other.txt",
        "the pull request carries 20 commit(s) not on origin/main",
    ]


def test_no_commit_commands(op: ModuleType) -> None:
    args = ("B", "feat/thing", [], "feat: add thing", "", "/b", URL, False)
    opened = op.build_commands(*args, False, "main", False, False)
    assert [c[:2] for c in opened] == [["git", "push"], ["gh", "pr"]]
    assert op.build_commands(*args, True, "main", False, False) == [
        ["git", "push", "-u", "origin", "feat/thing"]
    ]


def test_no_commit_run_plans_a_push_and_a_pull_request(
    op: ModuleType, made: dict[str, Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    body = tmp_path / "body.md"
    body.write_text("What.\n")
    made["pr_body"] = "What.\n"
    monkeypatch.setattr(op, "_rest_only", False)
    monkeypatch.setattr(op, "gather", lambda args: made)
    argv = ["--no-commit", "--title", "post: publish it", "--pr-body-file", str(body)]
    result = op.run(op.parse_args([*argv, "--type", "post"]))
    assert result["outcome"] == "WOULD_OPEN"
    assert result["subject"] == "post: publish it"
    assert [c.split()[:2] for c in result["commands"]] == [["git", "push"], ["gh", "pr"]]
    assert "files:" not in op.format_report(result)
    blocked = op.run(op.parse_args(argv))
    assert blocked["outcome"] == "BLOCKED"
    assert "TYPE" in blocked["reasons"][0]
    missing = op.run(op.parse_args(["--pr-body-file", str(body)]))
    assert any("--no-commit" in r for r in missing["reasons"])


def test_no_commit_failures_state_what_is_left(
    op: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = make_plan(op, mode="B")
    plan.update(commit=False, add=[], commands=plan["commands"][2:])
    result, calls = perform(op, monkeypatch, plan, fail="push")
    assert result["left_behind"] == "nothing was left behind"
    assert calls == [["push", "-u", "origin", "feat/thing"]]
    result, _ = perform(op, monkeypatch, plan, fail="pr")
    assert result["left_behind"] == "pushed to origin/feat/thing; no pull request was opened"
    result, _ = perform(op, monkeypatch, plan)
    assert result["outcome"] == "OPENED"


def test_branch_facts_of_a_pushed_branch(op: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(op, "_rest_only", False)

    def fake_git(args: list[str], cwd: str | None = None) -> subprocess.CompletedProcess[str]:
        if args[0] == "ls-remote":
            out = "aaa\trefs/heads/main\nold\trefs/heads/feat/thing\n"
            return subprocess.CompletedProcess(args, 0, out, "")
        if args[0] == "merge-base":
            return subprocess.CompletedProcess(args, 1 if args[2] == "old" else 0, "", "")
        return subprocess.CompletedProcess(args, 0, "3\n" if args[0] == "rev-list" else "new\n", "")

    monkeypatch.setattr(op, "run_git", fake_git)
    monkeypatch.setattr(
        op, "run_gh", lambda args, cwd=None: subprocess.CompletedProcess(args, 0, "[]", "")
    )
    facts = op.empty_facts()
    facts.update(current="feat/thing", default="main", repo_url=URL)
    op.gather_branches(op.parse_args(["--no-commit", "--pr-body-file", "b"]), "/repo", facts)
    assert (facts["head"], facts["remote_head"], facts["remote_diverged"]) == ("new", "old", True)
    assert facts["ahead"] == 3


def test_parse_status_and_ls_remote(op: ModuleType) -> None:
    assert op.parse_status(" M a b\0?? new\0D  gone\0") == {
        "a b": " M",
        "new": "??",
        "gone": "D ",
    }
    assert op.parse_ls_remote("abc\trefs/heads/main\n") == {"refs/heads/main": "abc"}


def test_paths_to_add_and_unstage(op: ModuleType) -> None:
    files = [entry(n) for n in ("m", "new", "gone", "staged", "both", "m")]
    status = {"m": " M", "new": "??", "gone": " D", "staged": "D ", "both": "MM"}
    added = op.paths_to_add(files, status)
    assert added == ["m", "new", "gone", "both"]
    assert op.paths_to_unstage(added, status) == ["m", "new", "gone"]


def test_literal_pathspec(op: ModuleType) -> None:
    assert op.literal_pathspec("a/b.txt") == "a/b.txt"
    assert op.literal_pathspec("a*[1].txt") == ":(literal)a*[1].txt"
    assert op.literal_pathspec(":x") == ":(literal):x"


def commands(
    op: ModuleType,
    mode: str = "A",
    add: tuple[str, ...] = ("a.txt",),
    draft: bool = False,
    pr_exists: bool = False,
) -> list[list[str]]:
    return op.build_commands(
        mode, "feat/thing", list(add), "feat: add thing", "/m", "/b", URL, draft, pr_exists
    )


def test_commands_from_the_default_branch(op: ModuleType) -> None:
    assert commands(op) == [
        ["git", "switch", "-c", "feat/thing"],
        ["git", "add", "--", "a.txt"],
        ["git", "commit", "-F", "/m"],
        ["git", "push", "-u", "origin", "feat/thing"],
        [
            *("gh", "pr", "create", "--repo", URL, "--head", "feat/thing"),
            *("--title", "feat: add thing", "--body-file", "/b"),
        ],
    ]


def test_commands_on_a_branch(op: ModuleType) -> None:
    assert [c[1] for c in commands(op, mode="B")] == ["add", "commit", "push", "pr"]
    assert [c[1] for c in commands(op, mode="B", pr_exists=True)] == ["add", "commit", "push"]
    assert [c[1] for c in commands(op, mode="B", add=())] == ["commit", "push", "pr"]


def test_draft_and_no_dangerous_flags(op: ModuleType) -> None:
    assert commands(op, draft=True)[-1][-1] == "--draft"
    assert "--draft" not in commands(op)[-1]
    words = {word for command in commands(op, draft=True) for word in command}
    assert not words & {"--no-verify", "--no-gpg-sign", "--force", "-f", "stash", "reset"}


def test_exit_codes(op: ModuleType) -> None:
    assert op.EXIT_CODES == {
        "OPENED": 0,
        "UPDATED": 0,
        "WOULD_OPEN": 0,
        "WOULD_UPDATE": 0,
        "BLOCKED": 2,
        "FAILED": 1,
    }


def make_plan(
    op: ModuleType, mode: str = "A", status: dict[str, str] | None = None, pr_exists: bool = False
) -> dict[str, Any]:
    return {
        "mode": mode,
        "root": "/repo",
        "branch": "feat/thing",
        "default": "main",
        "status": status or {"a.txt": " M"},
        "add": ["a.txt"],
        "commands": commands(op, mode=mode, pr_exists=pr_exists),
        "pr_exists": pr_exists,
    }


def perform(
    op: ModuleType, monkeypatch: pytest.MonkeyPatch, plan: dict[str, Any], fail: str | None = None
) -> tuple[dict[str, Any], list[list[str]]]:
    """Run a plan with stubbed git and gh; ``fail`` names the failing subcommand."""
    calls = []

    def fake(args: list[str], cwd: str | None = None) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        if args[0] == fail:
            return subprocess.CompletedProcess(args, 1, "", "boom: nope\n")
        return subprocess.CompletedProcess(args, 0, f"{URL}/pull/9\n", "")

    monkeypatch.setattr(op, "run_git", fake)
    monkeypatch.setattr(op, "run_gh", fake)
    result = op.new_result()
    op.perform(plan, result)
    return result, calls


def test_perform_opened_and_updated(op: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    result, _ = perform(op, monkeypatch, make_plan(op))
    assert (result["outcome"], result["pr_url"]) == ("OPENED", f"{URL}/pull/9")
    result, _ = perform(op, monkeypatch, make_plan(op, mode="B", pr_exists=True))
    assert result["outcome"] == "UPDATED"


def test_failed_commit_on_default_branch_leaves_nothing(
    op: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    result, calls = perform(op, monkeypatch, make_plan(op), fail="commit")
    assert result["outcome"] == "FAILED"
    assert "boom: nope" in result["error"]
    assert result["left_behind"] == "nothing was left behind"
    assert calls[-3:] == [
        ["restore", "--staged", "--", "a.txt"],
        ["switch", "main"],
        ["branch", "-d", "feat/thing"],
    ]


def test_failed_commit_on_a_branch_only_unstages(
    op: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    result, calls = perform(op, monkeypatch, make_plan(op, mode="B"), fail="commit")
    assert calls[-1] == ["restore", "--staged", "--", "a.txt"]
    assert result["left_behind"] == "nothing was left behind"


def test_failed_commit_keeps_what_was_already_staged(
    op: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = make_plan(op, status={"a.txt": "MM"})
    result, calls = perform(op, monkeypatch, plan, fail="commit")
    assert not any(c[0] == "restore" for c in calls)
    assert "still staged" in result["left_behind"]


@pytest.mark.parametrize(
    ("fail", "fragment"),
    [
        ("switch", "nothing was left behind"),
        ("push", "was not pushed"),
        ("pr", "no pull request was opened"),
    ],
)
def test_failure_states_what_is_left(
    op: ModuleType, monkeypatch: pytest.MonkeyPatch, fail: str, fragment: str
) -> None:
    result, calls = perform(op, monkeypatch, make_plan(op), fail=fail)
    assert result["outcome"] == "FAILED"
    assert fragment in result["left_behind"]
    assert not any(c[0] in ("restore", "branch") for c in calls)


def test_report_and_options(op: ModuleType) -> None:
    args = op.parse_args(["a", "--message-file", "m", "--pr-body-file", "b", "c", "--apply"])
    assert args.files == ["a", "c"]
    assert args.apply
    result = op.new_result()
    result.update(outcome="BLOCKED", reasons=["one", "two"])
    assert op.format_report(result).splitlines() == ["BLOCKED", "  blocked: one", "  blocked: two"]


# --- REST fallback, for sessions that refuse GitHub's GraphQL API ---------

REFUSAL = "HTTP 403: GitHub GraphQL is not available from Claude Code sessions; use the REST API"
PROXY = "http://local_proxy@127.0.0.1:41234/git/ryanspletzer/dotfiles"


def test_owner_and_repo_of_a_cloud_session_origin(op: ModuleType) -> None:
    assert op.origin_owner(PROXY) == "ryanspletzer"
    assert op.origin_owner("https://gitlab.com/ryanspletzer/dotfiles") is None
    assert op.remote_repo(PROXY) == "ryanspletzer/dotfiles"
    assert op.remote_repo("git@github.com:ryanspletzer/dotfiles.git") == "ryanspletzer/dotfiles"
    assert op.remote_repo(URL) == "ryanspletzer/dotfiles"


def test_rest_create_command(op: ModuleType) -> None:
    argv = op.build_commands(
        "A", "feat/thing", [], "feat: add thing", "/m", "/b", URL, True, False, "main", True
    )[-1]
    assert argv == [
        *("gh", "api", "--method", "POST", "repos/ryanspletzer/dotfiles/pulls"),
        *("-f", "title=feat: add thing", "-f", "head=feat/thing", "-f", "base=main"),
        *("-F", "body=@/b", "-F", "draft=true", "--jq", ".html_url"),
    ]
    assert op.command_label(argv) == "gh api --method POST repos/ryanspletzer/dotfiles/pulls"
    assert op.command_label(commands(op)[-1]) == "gh pr create"


@pytest.fixture
def cloud(op: ModuleType, monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """A gh that refuses GraphQL-backed commands and answers the REST ones."""
    import json

    calls = []
    repo = {"fork": False, "archived": False, "html_url": URL, "default_branch": "main"}
    full = {"full_name": "ryanspletzer/dotfiles"}
    pull = {"html_url": f"{URL}/pull/9", "head": {"repo": full}, "base": {"repo": full}}

    def fake(args: list[str], cwd: str | None = None) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        if args[0] != "api":
            return subprocess.CompletedProcess(args, 1, "", REFUSAL)
        body = [pull] if "/pulls?" in args[1] else repo
        return subprocess.CompletedProcess(args, 0, json.dumps(body), "")

    monkeypatch.setattr(op, "_rest_only", False)
    monkeypatch.setattr(op, "run_gh", fake)
    return calls


def test_refused_repo_view_is_read_over_rest(op: ModuleType, cloud: list[list[str]]) -> None:
    repo, error = op.read_repo(PROXY, None)
    assert error == ""
    assert repo == {
        "isFork": False,
        "isArchived": False,
        "url": URL,
        "defaultBranchRef": {"name": "main"},
    }
    assert op.rest_mode()
    assert [c[:2] for c in cloud] == [["repo", "view"], ["api", "repos/ryanspletzer/dotfiles"]]


def test_other_repo_view_errors_stay_errors(
    op: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(op, "_rest_only", False)
    denied = subprocess.CompletedProcess([], 1, "", "HTTP 401: Bad credentials")
    monkeypatch.setattr(op, "run_gh", lambda args, cwd=None: denied)
    repo, error = op.read_repo(URL, None)
    assert repo is None
    assert error == "gh repo view failed: HTTP 401: Bad credentials"
    assert not op.rest_mode()


def test_existing_pull_request_is_found_over_rest(
    op: ModuleType, cloud: list[list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(op, "_rest_only", True)

    def fake_git(args: list[str], cwd: str | None = None) -> subprocess.CompletedProcess[str]:
        out = "abc\trefs/heads/main\n" if args[0] == "ls-remote" else "0\n"
        return subprocess.CompletedProcess(args, 0, out, "")

    monkeypatch.setattr(op, "run_git", fake_git)
    facts = op.empty_facts()
    facts.update(current="feat/thing", default="main", repo_url=URL)
    args = op.parse_args(["a", "--message-file", "m", "--pr-body-file", "b"])
    op.gather_branches(args, "/repo", facts)
    assert facts["errors"] == []
    assert facts["pr_url"] == f"{URL}/pull/9"
    assert cloud[-1] == [
        "api",
        "repos/ryanspletzer/dotfiles/pulls?head=ryanspletzer:feat/thing&state=open",
    ]
