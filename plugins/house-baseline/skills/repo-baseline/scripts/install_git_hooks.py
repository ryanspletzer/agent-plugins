#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Install the prek git hook in each local clone that carries a hook config.

Git does not clone hooks: a ``.pre-commit-config.yaml`` does nothing until
``prek install`` has run in the clone. This script visits the clones directly
under the git root, plus any named with ``--clone``, and runs that command
where the work tree has the config at its root and the clone's ``origin`` is
one of the owner's repos. A hook config is code that runs on every commit, so
someone else's is never installed from here.

Without ``--apply`` it is a dry run. Each clone gets exactly one outcome:
INSTALLED, WOULD_INSTALL, IN_SYNC, SKIPPED, or FAILED.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

CONFIG_NAME = ".pre-commit-config.yaml"
HOOK_TYPE = "pre-commit"
# prek records each hook type it registered in the clone's git config.
MANAGED_KEY = "prek.managedhook"
PREK = "prek"
# Without the last flag, a commit fails on a branch cut before the config existed.
INSTALL_ARGS = ["install", "--hook-type", HOOK_TYPE, "--allow-missing-config"]
EXIT_BLOCKED = 2
EXIT_FAILED = 1
# The owner in an https, ssh, or scp-style GitHub remote URL.
ORIGIN_OWNER_RE = re.compile(r"github\.com[:/]+([^/]+)/[^/]+?(?:\.git)?/?$")


# --- Pure decisions -------------------------------------------------------


def evaluate(
    git_root_exists: bool, found: list[str], wanted: list[str], prek_found: bool
) -> list[str]:
    """Return every reason the whole run may not start."""
    reasons = []
    if not prek_found:
        reasons.append(f"{PREK} is not on PATH")
    if not git_root_exists:
        return [*reasons, "the git root is not a directory"]
    missing = sorted(set(wanted) - set(found))
    if missing:
        reasons.append(f"no repo with this directory name under the git root: {', '.join(missing)}")
    elif not found:
        reasons.append("no repos found under the git root")
    return reasons


def select_names(found: list[str], wanted: list[str]) -> list[str]:
    """Return the clone names to visit, in order."""
    return sorted(name for name in found if not wanted or name in set(wanted))


def origin_owner(url: str | None) -> str | None:
    """Return the GitHub owner an origin URL names, or None when it names none."""
    match = ORIGIN_OWNER_RE.search(url or "")
    return match.group(1) if match else None


def decide(
    has_config: bool, origin: str | None, owner: str, installed: bool, apply: bool
) -> tuple[str, str | None]:
    """Return (outcome, reason) for one clone.

    ``origin`` is the clone's origin URL, or None when it has no such remote.
    """
    if not has_config:
        return "SKIPPED", f"no {CONFIG_NAME} in the work tree"
    if (origin_owner(origin) or "").lower() != owner.lower():
        return "SKIPPED", f"origin is not one of {owner}'s repos"
    if installed:
        return "IN_SYNC", None
    return ("INSTALLED" if apply else "WOULD_INSTALL"), None


def exit_code(result: dict[str, Any]) -> int:
    """Return the process exit code for a finished run."""
    if result["blocked"]:
        return EXIT_BLOCKED
    if any(repo["outcome"] == "FAILED" for repo in result["repos"]):
        return EXIT_FAILED
    return 0


# --- I/O ------------------------------------------------------------------


def run_in(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    """Run a command in a clone and return the completed process."""
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, check=False)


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


def origin_url(path: Path) -> str | None:
    """Return the clone's origin URL, or None when it has no origin."""
    result = run_in(["git", "remote", "get-url", "origin"], path)
    return result.stdout.strip() or None if result.returncode == 0 else None


def hook_installed(path: Path) -> bool:
    """Whether prek already runs on commit in this clone.

    Git 2.54 and later register the hook in the clone's config; older ones
    get a script in the hooks directory.
    """
    managed = run_in(["git", "config", "--local", "--get-all", MANAGED_KEY], path)
    if managed.returncode == 0 and HOOK_TYPE in managed.stdout.split():
        return True
    hooks_dir = run_in(["git", "rev-parse", "--git-path", "hooks"], path)
    if hooks_dir.returncode != 0:
        return False
    shim = path / hooks_dir.stdout.strip() / HOOK_TYPE
    try:
        return PREK in shim.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def process_repo(name: str, path: Path, owner: str, apply: bool) -> dict[str, Any]:
    """Visit one clone and return its record."""
    has_config = (path / CONFIG_NAME).is_file()
    outcome, reason = decide(
        has_config,
        origin_url(path) if has_config else None,
        owner,
        has_config and hook_installed(path),
        apply,
    )
    record = {"repo": name, "outcome": outcome, "reason": reason, "error": None}
    if outcome == "INSTALLED":
        done = run_in([PREK, *INSTALL_ARGS], path)
        if done.returncode != 0:
            error = (done.stderr.strip() or done.stdout.strip() or "prek install failed").strip()
            record.update(outcome="FAILED", error=error)
    return record


def run(args: argparse.Namespace) -> dict[str, Any]:
    """Check the run as a whole, then visit each clone; return the result."""
    git_root = Path(args.git_root).expanduser()
    repos = discover(git_root)
    extra = {str(path): Path(path).expanduser() for path in args.clone}
    not_clones = sorted(name for name, path in extra.items() if not (path / ".git").is_dir())
    blocked = evaluate(
        git_root.is_dir(), [*repos, *extra], args.repo, shutil.which(PREK) is not None
    )
    blocked += [f"not a clone: {name}" for name in not_clones]
    result: dict[str, Any] = {"apply": args.apply, "blocked": blocked, "repos": []}
    if not blocked:
        for name in select_names(list(repos), args.repo):
            result["repos"].append(process_repo(name, repos[name], args.owner, args.apply))
        for name, path in extra.items():
            result["repos"].append(process_repo(name, path, args.owner, args.apply))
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
        description="Install the prek git hook in each local clone that carries a hook config.",
        epilog="Exit codes: 0 done or dry run, 2 BLOCKED, 1 when any clone FAILED.",
    )
    parser.add_argument("--apply", action="store_true", help="Run prek install (default: dry run).")
    parser.add_argument(
        "--repo",
        action="append",
        default=[],
        metavar="NAME",
        help="Limit the clones under the git root to this directory name. Repeatable.",
    )
    parser.add_argument(
        "--clone",
        action="append",
        default=[],
        metavar="PATH",
        help="Also visit a clone outside the git root, such as the home folder. Repeatable.",
    )
    parser.add_argument(
        "--owner",
        default="ryanspletzer",
        metavar="NAME",
        help="GitHub owner whose clones get the hook (default: ryanspletzer).",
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
