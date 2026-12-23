#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Run one command in every owned repo and open a pull request where it changed something.

Each repo under the git root whose ``origin`` belongs to the owner gets a
temporary worktree at the tip of its default branch on origin. The command
runs there, so the clone's own checkout, index, and uncommitted work are never
touched. Without ``--apply`` it is a dry run: the command still runs in the
throwaway worktree, the changed files are reported, and nothing is committed.
With ``--apply`` every changed file is committed on ``--branch``, pushed, and
a pull request is opened. Each repo gets exactly one outcome: OPENED,
WOULD_OPEN, UNCHANGED, SKIPPED, or FAILED.

The message checks, the signing preflight, and the command wrappers come from
the sibling open-pr script.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

OPEN_PR_SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "open-pr" / "scripts"
sys.path.insert(0, str(OPEN_PR_SCRIPTS_DIR))

import open_pr  # noqa: E402

DEFAULT_TIMEOUT_SECONDS = 600
OUTPUT_TAIL_LINES = 15
EXIT_BLOCKED = 2
EXIT_FAILED = 1


# --- Pure decisions -------------------------------------------------------


def evaluate(
    message: str | None,
    pr_body: str | None,
    branch: str,
    house: bool,
    git_root_exists: bool,
    found: list[str],
    wanted: list[str],
) -> list[str]:
    """Return every reason the whole run may not start."""
    reasons = []
    for label, text in (("message file", message), ("PR body file", pr_body)):
        if not (text or "").strip():
            reasons.append(f"the {label} is missing, unreadable, or empty")
    if house:
        reasons.extend(open_pr.branch_name_errors(branch))
        stripped = (message or "").strip()
        if stripped:
            reasons.extend(open_pr.subject_errors(open_pr.commit_subject(stripped)))
            lines = stripped.splitlines()
            if len(lines) > 1 and lines[1].strip():
                reasons.append("the commit subject is not followed by a blank line")
    if not git_root_exists:
        reasons.append("the git root is not a directory")
        return reasons
    missing = sorted(set(wanted) - set(found))
    if missing:
        reasons.append(f"no repo with this directory name under the git root: {', '.join(missing)}")
    elif not found:
        reasons.append("no repos found under the git root")
    return reasons


def select_names(found: list[str], wanted: list[str]) -> list[str]:
    """Return the repo names to visit, in order."""
    if not wanted:
        return sorted(found)
    return sorted(name for name in found if name in set(wanted))


def skip_reason(facts: dict[str, Any], owner: str, branch: str) -> str | None:
    """Return why a repo is left alone, or None when it should be visited."""
    if not facts["origin"]:
        return "there is no origin remote"
    if (facts["origin_owner"] or "").lower() != owner.lower():
        return f"origin does not belong to {owner}"
    if facts["is_fork"]:
        return "origin is a fork"
    if facts["is_archived"]:
        return "the repo is archived"
    if facts["branch_local"]:
        return f"branch {branch} already exists locally"
    if facts["branch_remote"]:
        return f"branch {branch} already exists on origin"
    return None


def build_commands(
    branch: str,
    subject: str,
    message_file: str,
    body_file: str,
    repo_url: str,
    draft: bool,
) -> list[list[str]]:
    """Return the git and gh commands that publish a changed worktree, in order."""
    create = ["gh", "pr", "create", "--repo", repo_url, "--head", branch]
    create += ["--title", subject, "--body-file", body_file]
    if draft:
        create.append("--draft")
    return [
        ["git", "switch", "-c", branch],
        ["git", "commit", "-F", message_file],
        ["git", "push", "-u", "origin", branch],
        create,
    ]


def output_tail(result: subprocess.CompletedProcess[str]) -> str:
    """Return the last lines of a command's output."""
    lines = open_pr.error_text(result).splitlines()
    return "\n".join(lines[-OUTPUT_TAIL_LINES:])


def exit_code(result: dict[str, Any]) -> int:
    """Return the process exit code for a finished run."""
    if result["blocked"]:
        return EXIT_BLOCKED
    if any(repo["outcome"] == "FAILED" for repo in result["repos"]):
        return EXIT_FAILED
    return 0


# --- Gathering ------------------------------------------------------------


def discover(git_root: Path) -> dict[str, Path]:
    """Return {directory name: path} for the clones directly under the git root.

    A worktree or submodule, whose ``.git`` is a file, is not a clone.
    """
    if not git_root.is_dir():
        return {}
    return {
        entry.name: entry
        for entry in git_root.iterdir()
        if entry.is_dir() and (entry / ".git").is_dir()
    }


def empty_facts() -> dict[str, Any]:
    """Return the facts of a repo nothing is known about."""
    return {
        "error": None,
        "origin": None,
        "origin_owner": None,
        "is_fork": False,
        "is_archived": False,
        "repo_url": None,
        "default": None,
        "base": None,
        "branch_local": False,
        "branch_remote": False,
    }


def gather_repo(root: str, owner: str, branch: str) -> dict[str, Any]:
    """Collect what the decisions need about one repo.

    Nothing is asked of GitHub about a repo whose origin is not the owner's.
    The only thing written is the fetch of the default branch.
    """
    facts = empty_facts()
    origin = open_pr.git_value(["remote", "get-url", "origin"], root)
    if not origin:
        return facts
    facts["origin"] = origin
    facts["origin_owner"] = open_pr.origin_owner(origin)
    if (facts["origin_owner"] or "").lower() != owner.lower():
        return facts

    fields = "isFork,isArchived,defaultBranchRef,url"
    view = open_pr.run_gh(["repo", "view", origin, "--json", fields], root)
    if view.returncode != 0:
        facts["error"] = f"gh repo view failed: {open_pr.error_text(view)}"
        return facts
    repo = json.loads(view.stdout)
    facts.update(is_fork=repo["isFork"], is_archived=repo["isArchived"], repo_url=repo["url"])
    facts["default"] = (repo.get("defaultBranchRef") or {}).get("name")
    if facts["is_fork"] or facts["is_archived"]:
        return facts
    if not facts["default"]:
        facts["error"] = "origin has no default branch"
        return facts

    local = open_pr.run_git(["show-ref", "--verify", "--quiet", f"refs/heads/{branch}"], root)
    facts["branch_local"] = local.returncode == 0
    remote = open_pr.run_git(["ls-remote", "origin", f"refs/heads/{branch}"], root)
    if remote.returncode != 0:
        facts["error"] = f"git ls-remote origin failed: {open_pr.error_text(remote)}"
        return facts
    facts["branch_remote"] = bool(remote.stdout.strip())
    if facts["branch_local"] or facts["branch_remote"]:
        return facts

    fetch = open_pr.run_git(["fetch", "--quiet", "origin", facts["default"]], root)
    if fetch.returncode != 0:
        facts["error"] = f"git fetch origin {facts['default']} failed: {open_pr.error_text(fetch)}"
        return facts
    facts["base"] = open_pr.git_value(["rev-parse", "--verify", "FETCH_HEAD^{commit}"], root)
    if not facts["base"]:
        facts["error"] = "cannot resolve the fetched default branch"
    return facts


# --- Orchestration --------------------------------------------------------


def new_record(name: str) -> dict[str, Any]:
    """Return an empty per-repo record."""
    return {
        "repo": name,
        "outcome": None,
        "pr_url": None,
        "files": [],
        "reason": None,
        "error": None,
        "left_behind": None,
    }


def fail(record: dict[str, Any], error: str, left_behind: str | None = None) -> None:
    """Mark a repo FAILED."""
    record.update(outcome="FAILED", error=error, left_behind=left_behind)


def run_fleet_command(
    command: list[str], worktree: str, timeout: int
) -> subprocess.CompletedProcess[str]:
    """Run the user's command in a worktree; a timeout is exit 124."""
    try:
        return open_pr.run_command(command, cwd=worktree, timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(command, 124, "", f"timed out after {timeout}s")


def work(worktree: str, facts: dict[str, Any], ctx: dict[str, Any], record: dict[str, Any]) -> bool:
    """Run the command in the worktree and, with apply, publish the change.

    Returns True when the branch this run created holds no commit and should
    be deleted once the worktree is gone.
    """
    ran = run_fleet_command(ctx["command"], worktree, ctx["timeout"])
    if ran.returncode != 0:
        fail(record, f"the command exited {ran.returncode}:\n{output_tail(ran)}")
        return False
    staged = open_pr.run_git(["add", "-A"], worktree)
    if staged.returncode != 0:
        fail(record, f"git add -A: {open_pr.error_text(staged)}")
        return False
    names = open_pr.run_git(["diff", "--cached", "--name-only", "-z"], worktree)
    if names.returncode != 0:
        fail(record, f"git diff --cached: {open_pr.error_text(names)}")
        return False
    record["files"] = sorted(name for name in names.stdout.split("\0") if name)
    if not record["files"]:
        record["outcome"] = "UNCHANGED"
        return False
    if not ctx["apply"]:
        record["outcome"] = "WOULD_OPEN"
        return False

    branch = ctx["branch"]
    commands = build_commands(
        branch,
        ctx["subject"],
        ctx["message_file"],
        ctx["body_file"],
        facts["repo_url"],
        ctx["draft"],
    )
    switched = committed = pushed = False
    for argv in commands:
        runner = open_pr.run_git if argv[0] == "git" else open_pr.run_gh
        done = runner(argv[1:], worktree)
        if done.returncode != 0:
            if pushed:
                left = f"committed and pushed to origin/{branch}; no pull request was opened"
            elif committed:
                left = f"the commit is on local branch {branch} and was not pushed"
            else:
                left = "nothing was left behind"
            fail(record, f"{shlex.join(argv[:3])}: {open_pr.error_text(done)}", left)
            return switched and not committed
        if argv[1] == "switch":
            switched = True
        elif argv[1] == "commit":
            committed = True
        elif argv[1] == "push":
            pushed = True
        else:
            lines = done.stdout.strip().splitlines()
            record["pr_url"] = lines[-1] if lines else None
    record["outcome"] = "OPENED"
    return False


def process_repo(name: str, path: Path, ctx: dict[str, Any]) -> dict[str, Any]:
    """Visit one repo and return its record."""
    record = new_record(name)
    root = str(path)
    facts = gather_repo(root, ctx["owner"], ctx["branch"])
    reason = skip_reason(facts, ctx["owner"], ctx["branch"])
    if reason:
        record.update(outcome="SKIPPED", reason=reason)
        return record
    if facts["error"]:
        fail(record, facts["error"])
        return record

    worktree = os.path.join(ctx["scratch"], name)
    added = open_pr.run_git(["worktree", "add", "--detach", worktree, facts["base"]], root)
    if added.returncode != 0:
        fail(record, f"git worktree add: {open_pr.error_text(added)}")
        return record
    drop_branch = False
    try:
        drop_branch = work(worktree, facts, ctx, record)
    finally:
        removed = open_pr.run_git(["worktree", "remove", "--force", worktree], root)
        if removed.returncode != 0:
            shutil.rmtree(worktree, ignore_errors=True)
            open_pr.run_git(["worktree", "prune"], root)
        if drop_branch:
            # Created by this run a moment ago and still at the base commit.
            open_pr.run_git(["branch", "-D", ctx["branch"]], root)
    return record


def run(args: argparse.Namespace) -> dict[str, Any]:
    """Check the run as a whole, then visit each repo; return the result."""
    message = open_pr.read_text_file(args.message_file)
    pr_body = open_pr.read_text_file(args.pr_body_file)
    git_root = Path(args.git_root).expanduser()
    repos = discover(git_root)
    result: dict[str, Any] = {
        "branch": args.branch,
        "subject": open_pr.commit_subject(message or "") or None,
        "apply": args.apply,
        "blocked": evaluate(
            message,
            pr_body,
            args.branch,
            not args.no_house_rules,
            git_root.is_dir(),
            list(repos),
            args.repo,
        ),
        "repos": [],
    }
    if result["blocked"]:
        return result
    if args.apply:
        signing = open_pr.preflight_signing(str(git_root))
        if signing is not None:
            result["blocked"] = [f"commit signing is configured but failed: {signing}"]
            return result

    scratch = tempfile.mkdtemp(prefix="open-fleet-prs-")
    ctx = {
        "owner": args.owner,
        "branch": args.branch,
        "subject": result["subject"],
        "message_file": os.path.abspath(args.message_file),
        "body_file": os.path.abspath(args.pr_body_file),
        "command": args.command,
        "timeout": args.timeout,
        "apply": args.apply,
        "draft": args.draft,
        "scratch": scratch,
    }
    try:
        for name in select_names(list(repos), args.repo):
            result["repos"].append(process_repo(name, repos[name], ctx))
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return result


# --- Reporting ------------------------------------------------------------


def format_report(result: dict[str, Any]) -> str:
    """Render the human-readable report."""
    if result["blocked"]:
        return "\n".join(["BLOCKED", *(f"  blocked: {reason}" for reason in result["blocked"])])
    lines = [f"branch: {result['branch']}", f"subject: {result['subject']}"]
    for repo in result["repos"]:
        lines.append(f"{repo['outcome']} {repo['repo']}")
        if repo["pr_url"]:
            lines.append(f"  {repo['pr_url']}")
        if repo["files"]:
            lines.append(f"  files: {', '.join(repo['files'])}")
        if repo["reason"]:
            lines.append(f"  reason: {repo['reason']}")
        if repo["error"]:
            first, *rest = repo["error"].splitlines()
            lines.append(f"  error: {first}")
            lines.extend(f"    {line}" for line in rest)
        if repo["left_behind"]:
            lines.append(f"  left behind: {repo['left_behind']}")
    counts: dict[str, int] = {}
    for repo in result["repos"]:
        counts[repo["outcome"]] = counts.get(repo["outcome"], 0) + 1
    lines.append(", ".join(f"{count} {outcome}" for outcome, count in sorted(counts.items())))
    return "\n".join(lines)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description=(
            "Run one command in every owned repo and open a pull request "
            "where it changed something."
        ),
        epilog="Exit codes: 0 done or dry run, 2 BLOCKED, 1 when any repo FAILED.",
    )
    parser.add_argument(
        "command",
        nargs="+",
        metavar="COMMAND",
        help=(
            "The command and its arguments, after '--'. It runs with a fresh checkout "
            "of each repo's default branch as its working directory, in a dry run too."
        ),
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Commit, push, and open the pull requests (default: dry run).",
    )
    parser.add_argument(
        "--branch", required=True, metavar="NAME", help="Branch to create in each changed repo."
    )
    parser.add_argument(
        "--message-file",
        required=True,
        metavar="PATH",
        help="Commit message: subject (also the PR title), blank line, body.",
    )
    parser.add_argument(
        "--pr-body-file",
        required=True,
        metavar="PATH",
        help="Pull request description in Markdown.",
    )
    parser.add_argument("--draft", action="store_true", help="Open the pull requests as drafts.")
    parser.add_argument(
        "--repo",
        action="append",
        default=[],
        metavar="NAME",
        help="Limit the run to a repo by directory name. Repeatable.",
    )
    parser.add_argument(
        "--git-root",
        default="~/git",
        metavar="PATH",
        help="Directory whose subdirectories are the clones (default: ~/git).",
    )
    parser.add_argument(
        "--owner",
        default="ryanspletzer",
        help="GitHub owner whose repos are visited (default: ryanspletzer).",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT_SECONDS,
        metavar="SECONDS",
        help=f"Time allowed for the command in each repo (default: {DEFAULT_TIMEOUT_SECONDS}).",
    )
    parser.add_argument(
        "--no-house-rules",
        action="store_true",
        help="Skip the branch name and commit subject format checks.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit one JSON object instead of a human-readable report.",
    )
    return parser.parse_args(argv)


def main() -> None:
    """Entry point: run once and report."""
    args = parse_args()
    result = run(args)
    print(json.dumps(result, indent=2) if args.json else format_report(result))
    sys.exit(exit_code(result))


if __name__ == "__main__":
    main()
