"""Shared repo discovery for the skill scripts.

Finds the repos a skill should act on: the home-folder repo plus every git
repo under a git root (default `~/git`) whose `origin` remote belongs to a
given GitHub owner, or only the repo containing the working directory.
Imported by the check-* and *-uv-* skill scripts.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

GITHUB_REMOTE_OWNER_RE = re.compile(r"^(?:https://github\.com/|git@github\.com:)([^/\s]+)/")


def origin_owner(repo_path: Path) -> str | None:
    """Return the GitHub owner of the repo's origin remote, or None."""
    result = subprocess.run(
        ["git", "-C", str(repo_path), "remote", "get-url", "origin"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return None
    m = GITHUB_REMOTE_OWNER_RE.match(result.stdout.strip())
    return m.group(1) if m else None


def discover_repos(
    git_root: Path,
    include_home: bool,
    repo_filter: set[str] | None,
    owner: str | None,
) -> list[tuple[str, Path]]:
    """Return sorted (label, path) pairs for repos to scan.

    `label` is the directory name (or "home" for the home repo) and doubles
    as the value matched against --repo. When `owner` is set and no explicit
    --repo filter is given, repos under the git root whose origin remote
    belongs to a different GitHub owner (clones of other people's repos)
    are skipped; the home repo is always the user's own. A linked worktree
    under the git root is never listed; `current_repo` is how a script acts
    on one.
    """
    repos: list[tuple[str, Path]] = []

    if git_root.is_dir():
        for entry in sorted(git_root.iterdir()):
            if not entry.is_dir():
                continue
            # A linked worktree or submodule has a .git file and is not a clone:
            # its repo is already in the list, or is not one of these repos.
            if not (entry / ".git").is_dir():
                continue
            if (
                owner is not None
                and repo_filter is None
                and (origin_owner(entry) or "").lower() != owner.lower()
            ):
                continue
            repos.append((entry.name, entry))

    if include_home:
        repos.append(("home", Path.home()))

    if repo_filter is not None:
        repos = [(name, path) for name, path in repos if name in repo_filter]

    repos.sort(key=lambda pair: pair[0])
    return repos


def current_repo(start: Path) -> list[tuple[str, Path]]:
    """Return the (label, path) pair of the git repo containing `start`.

    The list is empty when `start` is not inside a git work tree. The label
    is the repo's directory name, or "home" for the home-folder repo. Inside
    a linked worktree the path and the label are the worktree's own.
    """
    result = subprocess.run(
        ["git", "-C", str(start), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0 or not result.stdout.strip():
        return []
    path = Path(result.stdout.strip()).resolve()
    label = "home" if path == Path.home().resolve() else path.name
    return [(label, path)]


def select_repos(
    current: bool,
    git_root: Path,
    include_home: bool,
    repo_filter: set[str] | None,
    owner: str | None,
) -> list[tuple[str, Path]]:
    """Return the repos to act on: the current one, or the discovered set.

    With `current`, only the repo containing the working directory is
    returned and every other argument is ignored; the run stops when the
    working directory is not inside a repo.
    """
    if not current:
        return discover_repos(git_root, include_home, repo_filter, owner)
    repos = current_repo(Path.cwd())
    if not repos:
        raise SystemExit(
            "error: --current needs a git repository; the working directory is not in one"
        )
    return repos
