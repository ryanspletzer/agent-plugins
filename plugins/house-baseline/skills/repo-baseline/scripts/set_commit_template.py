#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Point each local clone that carries a .gitmessage at it.

Git reads a commit template only where ``commit.template`` names one, and
that setting lives in each clone, not in the repo. This script visits the
clones directly under the git root and, where the work tree has a
``.gitmessage`` at its root, sets the clone's local ``commit.template`` to
it. It asks nothing of GitHub and changes nothing but that one setting.

Without ``--apply`` it is a dry run. Each clone gets exactly one outcome:
SET, WOULD_SET, IN_SYNC, KEPT, SKIPPED, or FAILED.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

TEMPLATE_NAME = ".gitmessage"
KEY = "commit.template"
EXIT_BLOCKED = 2
EXIT_FAILED = 1


# --- Pure decisions -------------------------------------------------------


def evaluate(git_root_exists: bool, found: list[str], wanted: list[str]) -> list[str]:
    """Return every reason the whole run may not start."""
    if not git_root_exists:
        return ["the git root is not a directory"]
    missing = sorted(set(wanted) - set(found))
    if missing:
        return [f"no repo with this directory name under the git root: {', '.join(missing)}"]
    return [] if found else ["no repos found under the git root"]


def select_names(found: list[str], wanted: list[str]) -> list[str]:
    """Return the clone names to visit, in order."""
    return sorted(name for name in found if not wanted or name in set(wanted))


def decide(has_template: bool, current: str | None, apply: bool) -> tuple[str, str | None]:
    """Return (outcome, reason) for one clone.

    ``current`` is the clone's own commit.template, or None when it has none.
    A clone that already names another template is left alone.
    """
    if not has_template:
        return "SKIPPED", f"no {TEMPLATE_NAME} in the work tree"
    if current == TEMPLATE_NAME:
        return "IN_SYNC", None
    if current:
        return "KEPT", f"{KEY} is already {current}"
    return ("SET" if apply else "WOULD_SET"), None


def exit_code(result: dict[str, Any]) -> int:
    """Return the process exit code for a finished run."""
    if result["blocked"]:
        return EXIT_BLOCKED
    if any(repo["outcome"] == "FAILED" for repo in result["repos"]):
        return EXIT_FAILED
    return 0


# --- I/O ------------------------------------------------------------------


def run_git(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    """Run a git command in a clone and return the completed process."""
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)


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


def local_template(path: Path) -> str | None:
    """Return the clone's own commit.template, or None when it has none."""
    result = run_git(["config", "--local", "--get", KEY], path)
    return result.stdout.strip() or None if result.returncode == 0 else None


def process_repo(name: str, path: Path, apply: bool) -> dict[str, Any]:
    """Visit one clone and return its record."""
    outcome, reason = decide((path / TEMPLATE_NAME).is_file(), local_template(path), apply)
    record = {"repo": name, "outcome": outcome, "reason": reason, "error": None}
    if outcome == "SET":
        done = run_git(["config", "--local", KEY, TEMPLATE_NAME], path)
        if done.returncode != 0:
            record.update(outcome="FAILED", error=done.stderr.strip() or "git config failed")
    return record


def run(args: argparse.Namespace) -> dict[str, Any]:
    """Check the run as a whole, then visit each clone; return the result."""
    git_root = Path(args.git_root).expanduser()
    repos = discover(git_root)
    result: dict[str, Any] = {
        "apply": args.apply,
        "blocked": evaluate(git_root.is_dir(), list(repos), args.repo),
        "repos": [],
    }
    if not result["blocked"]:
        for name in select_names(list(repos), args.repo):
            result["repos"].append(process_repo(name, repos[name], args.apply))
    return result


# --- Reporting ------------------------------------------------------------


def format_report(result: dict[str, Any]) -> str:
    """Render the human-readable report."""
    if result["blocked"]:
        return "\n".join(["BLOCKED", *(f"  blocked: {reason}" for reason in result["blocked"])])
    lines = []
    counts: dict[str, int] = {}
    for repo in result["repos"]:
        counts[repo["outcome"]] = counts.get(repo["outcome"], 0) + 1
        lines.append(f"{repo['outcome']} {repo['repo']}")
        if repo["reason"]:
            lines.append(f"  reason: {repo['reason']}")
        if repo["error"]:
            lines.append(f"  error: {repo['error']}")
    lines.append(", ".join(f"{count} {outcome}" for outcome, count in sorted(counts.items())))
    return "\n".join(lines)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description="Point each local clone that carries a .gitmessage at it.",
        epilog="Exit codes: 0 done or dry run, 2 BLOCKED, 1 when any clone FAILED.",
    )
    parser.add_argument(
        "--apply", action="store_true", help="Set commit.template (default: dry run)."
    )
    parser.add_argument(
        "--repo",
        action="append",
        default=[],
        metavar="NAME",
        help="Limit the run to a clone by directory name. Repeatable.",
    )
    parser.add_argument(
        "--git-root",
        default="~/git",
        metavar="PATH",
        help="Directory whose subdirectories are the clones (default: ~/git).",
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
