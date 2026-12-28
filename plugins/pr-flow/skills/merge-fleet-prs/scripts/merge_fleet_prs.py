#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Merge the pull request on one branch name in every owned repo that has one open.

The counterpart of open-fleet-prs: that script opens a pull request on the
same branch in many repos, this one lands them. Each clone under the git root
whose ``origin`` belongs to the owner is asked for the pull request whose head
is ``--branch``. An open one goes through the sibling merge-pr script, so the
readiness checks, the merge method, the verification, and the local sync are
the same as for a single pull request. Without ``--apply`` it is a dry run.
Repos are independent, so one that is BLOCKED or FAILED does not stop the
rest. Each repo gets exactly one outcome: MERGED, WOULD_MERGE, BLOCKED,
FAILED, or SKIPPED.

Repo discovery comes from the sibling open-fleet-prs script.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from pathlib import Path
from typing import Any

SKILLS_DIR = Path(__file__).resolve().parents[2]
for sibling in ("open-pr", "open-fleet-prs", "merge-pr"):
    sys.path.insert(0, str(SKILLS_DIR / sibling / "scripts"))

import merge_pr  # noqa: E402
import open_fleet_prs  # noqa: E402
import open_pr  # noqa: E402

DEFAULT_TIMEOUT_SECONDS = 1800
NO_PR_TEXT = "no pull requests found"
EXIT_BLOCKED = 2
EXIT_FAILED = 1


# --- Pure decisions -------------------------------------------------------


def evaluate(branch: str, git_root_exists: bool, found: list[str], wanted: list[str]) -> list[str]:
    """Return every reason the whole run may not start."""
    reasons = []
    if not branch.strip():
        reasons.append("the branch name is empty")
    elif branch.strip() in merge_pr.LONG_LIVED_BRANCHES:
        reasons.append(f"{branch.strip()} is a long-lived branch, not a fleet branch")
    if not git_root_exists:
        reasons.append("the git root is not a directory")
        return reasons
    missing = sorted(set(wanted) - set(found))
    if missing:
        reasons.append(f"no repo with this directory name under the git root: {', '.join(missing)}")
    elif not found:
        reasons.append("no repos found under the git root")
    return reasons


def origin_skip_reason(origin: str | None, origin_owner: str | None, owner: str) -> str | None:
    """Return why a clone is not asked for a pull request, or None to ask."""
    if not origin:
        return "there is no origin remote"
    if (origin_owner or "").lower() != owner.lower():
        return f"origin does not belong to {owner}"
    return None


def no_pull_request(error: str) -> bool:
    """Return True when gh's error says the branch has no pull request."""
    return NO_PR_TEXT in error.lower()


def pr_skip_reason(pr: dict[str, Any], owner: str) -> str | None:
    """Return why a branch's pull request is left alone, or None to merge it."""
    number = pr["number"]
    if pr.get("state") == "MERGED":
        return f"pull request #{number} is already merged"
    if pr.get("state") != "OPEN":
        return f"pull request #{number} is closed"
    head_owner = (pr.get("headRepositoryOwner") or {}).get("login") or ""
    if pr.get("isCrossRepository") or head_owner.lower() != owner.lower():
        return f"pull request #{number} comes from another repository"
    return None


def exit_code(result: dict[str, Any]) -> int:
    """Exit 1 if any repo FAILED, else 2 if the run or any repo is BLOCKED, else 0."""
    outcomes = {repo["outcome"] for repo in result["repos"]}
    if "FAILED" in outcomes:
        return EXIT_FAILED
    if result["blocked"] or "BLOCKED" in outcomes:
        return EXIT_BLOCKED
    return 0


def merge_args(args: argparse.Namespace, url: str) -> argparse.Namespace:
    """Return the merge-pr arguments for one pull request of this run."""
    return argparse.Namespace(
        target=url,
        auto=False,
        ready=False,
        method="auto",
        dry_run=not args.apply,
        no_wait=args.no_wait,
        timeout=args.timeout,
        keep_branch=args.keep_branch,
        no_sync=args.no_sync,
        owner=args.owner,
        json=False,
    )


# --- Orchestration --------------------------------------------------------


def new_record(name: str) -> dict[str, Any]:
    """Return an empty per-repo record."""
    return {"repo": name, "outcome": None, "reason": None, "error": None, "pr": None}


def process_repo(name: str, path: Path, args: argparse.Namespace) -> dict[str, Any]:
    """Visit one clone and return its record."""
    record = new_record(name)
    root = str(path)
    origin = open_pr.git_value(["remote", "get-url", "origin"], root)
    reason = origin_skip_reason(
        origin, open_pr.origin_owner(origin) if origin else None, args.owner
    )
    if reason:
        record.update(outcome="SKIPPED", reason=reason)
        return record

    # merge-pr reads the repo and syncs the clone from the working directory.
    with contextlib.chdir(root):
        pr, error = merge_pr.read_pr(args.branch)
        if pr is None:
            if no_pull_request(error):
                record.update(outcome="SKIPPED", reason=f"no pull request for {args.branch}")
            else:
                record.update(outcome="FAILED", error=error or "reading the pull request failed")
            return record
        reason = pr_skip_reason(pr, args.owner)
        if reason:
            record.update(outcome="SKIPPED", reason=reason)
            return record
        merged = merge_pr.run(merge_args(args, pr["url"]))
    record.update(outcome=merged["outcome"], pr=merged)
    return record


def run(args: argparse.Namespace) -> dict[str, Any]:
    """Check the run as a whole, then visit each repo; return the result."""
    git_root = Path(args.git_root).expanduser()
    repos = open_fleet_prs.discover(git_root)
    result: dict[str, Any] = {
        "branch": args.branch,
        "apply": args.apply,
        "blocked": evaluate(args.branch, git_root.is_dir(), list(repos), args.repo),
        "repos": [],
    }
    if result["blocked"]:
        return result
    for name in open_fleet_prs.select_names(list(repos), args.repo):
        result["repos"].append(process_repo(name, repos[name], args))
    return result


# --- Reporting ------------------------------------------------------------


def format_report(result: dict[str, Any]) -> str:
    """Render the human-readable report."""
    if result["blocked"]:
        return "\n".join(["BLOCKED", *(f"  blocked: {reason}" for reason in result["blocked"])])
    lines = [f"branch: {result['branch']}"]
    for repo in result["repos"]:
        lines.append(f"{repo['outcome']} {repo['repo']}")
        if repo["reason"]:
            lines.append(f"  reason: {repo['reason']}")
        if repo["error"]:
            lines.append(f"  error: {repo['error']}")
        if repo["pr"]:
            lines.extend(f"  {line}" for line in merge_pr.format_report(repo["pr"]).splitlines())
    counts: dict[str, int] = {}
    for repo in result["repos"]:
        counts[repo["outcome"]] = counts.get(repo["outcome"], 0) + 1
    lines.append(", ".join(f"{count} {outcome}" for outcome, count in sorted(counts.items())))
    return "\n".join(lines)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description=(
            "Merge the pull request on one branch name in every owned repo that has one open."
        ),
        epilog=(
            "Exit codes: 1 if any repo FAILED, else 2 if the run or any repo is BLOCKED, else 0."
        ),
    )
    parser.add_argument(
        "--apply", action="store_true", help="Merge the pull requests (default: dry run)."
    )
    parser.add_argument(
        "--branch",
        required=True,
        metavar="NAME",
        help="Head branch of the pull requests, as given to open-fleet-prs.",
    )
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
        "--no-wait",
        action="store_true",
        help="Do not wait for pending checks; report them as a blocker.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT_SECONDS,
        metavar="SECONDS",
        help=(
            "Longest to wait for one pull request's pending checks "
            f"(default: {DEFAULT_TIMEOUT_SECONDS})."
        ),
    )
    parser.add_argument(
        "--keep-branch",
        action="store_true",
        help="Do not delete the head branches after merging.",
    )
    parser.add_argument(
        "--no-sync",
        action="store_true",
        help="Skip syncing each local clone after its merge.",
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
    if merge_pr.rest_mode():
        result["note"] = merge_pr.REST_NOTE
    print(json.dumps(result, indent=2) if args.json else format_report(result))
    sys.exit(exit_code(result))


if __name__ == "__main__":
    main()
