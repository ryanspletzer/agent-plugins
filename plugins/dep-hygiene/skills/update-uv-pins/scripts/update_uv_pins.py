#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Update pinned uv and setup-uv versions in workflows and Dockerfiles.

Scans the owner's repos under ~/git (those whose `origin` remote belongs to
the owner; clones of other people's repos are skipped), plus the user's
home-folder repo, for workflow files that pin astral-sh/setup-uv (the action's sha pin and/or its
`version:` input) or set a UV_VERSION env var, and for tracked Dockerfiles
that pull the `ghcr.io/astral-sh/uv:X.Y.Z` image. Resolves the latest uv
and setup-uv releases via `gh api` and rewrites any stale pins in place.
With no flags it opens one PR per changed repo.

Usage:
  update_uv_pins.py [--dry-run] [--git-root PATH] [--repo NAME ...] [--no-home]
                    [--owner NAME] [--all-repos]

  --dry-run    Print the would-be changes per repo/file; touch nothing.
  --git-root   Root directory containing repo clones (default: ~/git).
  --repo       Limit to this repo (by directory name; "home" selects the
               home repo). Repeatable, and overrides the owner filter.
  --no-home    Skip the home-folder repo (~).
  --current    Act on only the repo containing the working directory.
  --owner      Only act on repos whose origin remote belongs to this GitHub
               owner (default: ryanspletzer). Clones of other people's repos
               are skipped.
  --all-repos  Act on every repo regardless of origin owner.
"""

import argparse
import datetime
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))

from checkout import saved_checkout
from gh_rest import create_pr
from repo_discovery import select_repos

ACTION_USES_RE = re.compile(r"^(\s*(?:-\s+)?uses:\s*astral-sh/setup-uv@)(\S+)(\s*#.*)?$")
UV_VERSION_RE = re.compile(r'^(\s*UV_VERSION:\s*["\']?)(\d+\.\d+\.\d+)(["\']?\s*(?:#.*)?)$')
WITH_VERSION_RE = re.compile(r'^(\s*version:\s*["\']?)(\d+\.\d+\.\d+)(["\']?\s*(?:#.*)?)$')
# The uv container image, e.g. `COPY --from=ghcr.io/astral-sh/uv:0.11.32 ...`.
# A variant suffix (`-alpine`) is kept; a digest-pinned image (`@sha256:`) is
# left alone, because the digest cannot be recomputed here.
UV_IMAGE = "ghcr.io/astral-sh/uv:"
UV_IMAGE_RE = re.compile(r"(ghcr\.io/astral-sh/uv:)(\d+\.\d+\.\d+)(?![\w.-]*@sha256:)")


def run(cmd: list[str], **kwargs: Any) -> str:
    """Run a command, return stdout, raise on failure."""
    result = subprocess.run(cmd, capture_output=True, text=True, check=True, **kwargs)
    return result.stdout


def git(repo: Path, *args: str) -> str:
    return run(["git", "-C", str(repo), *args]).strip()


# --- Rewriting (line-based, comment/format-preserving) ----------------------


def _old_tag(comment: str | None) -> str:
    """Pull the trailing '# vX.Y.Z' tag out of an old uses-line comment."""
    if not comment:
        return "?"
    m = re.search(r"#\s*(\S+)", comment)
    return m.group(1) if m else "?"


def _clears_setup_uv(line: str) -> bool:
    """True if this (non-uses) line ends a setup-uv step block."""
    if re.match(r"^\s*-\s", line):
        return True
    if line == line.lstrip():
        return True
    return "uses:" in line


def rewrite(text: str, uv_version: str, action_sha: str, action_tag: str) -> tuple[str, list[str]]:
    """Rewrite uv/setup-uv pins in workflow text.

    Returns (new_text, changes) where changes is a list of human-readable
    strings describing what changed. Every character outside a rewritten
    pin is kept, line endings included.
    """
    new_lines = []
    changes = []
    in_setup_uv = False

    # Split on "\n" alone: str.splitlines also breaks on form feeds and other
    # separators, and joining again would turn each of those into a newline.
    for raw_line in text.split("\n"):
        ending = "\r" if raw_line.endswith("\r") else ""
        line = raw_line.removesuffix("\r")
        m = ACTION_USES_RE.match(line)
        if m:
            prefix, ref, comment = m.group(1), m.group(2), m.group(3)
            new_line = f"{prefix}{action_sha} # {action_tag}"
            if new_line != line:
                changes.append(
                    f"setup-uv {ref[:8]} ({_old_tag(comment)}) -> {action_sha[:8]} ({action_tag})"
                )
                line = new_line
            in_setup_uv = True
            new_lines.append(line + ending)
            continue

        if in_setup_uv and line.strip() and _clears_setup_uv(line):
            in_setup_uv = False

        m = UV_VERSION_RE.match(line)
        if m:
            prefix, ver, suffix = m.group(1), m.group(2), m.group(3)
            if ver != uv_version:
                changes.append(f"uv {ver} -> {uv_version}")
                line = f"{prefix}{uv_version}{suffix}"
            new_lines.append(line + ending)
            continue

        if in_setup_uv:
            m = WITH_VERSION_RE.match(line)
            if m:
                prefix, ver, suffix = m.group(1), m.group(2), m.group(3)
                if ver != uv_version:
                    changes.append(f"uv {ver} -> {uv_version}")
                    line = f"{prefix}{uv_version}{suffix}"
                new_lines.append(line + ending)
                continue

        if UV_IMAGE in line and not line.lstrip().startswith("#"):
            changes.extend(
                f"uv image {m.group(2)} -> {uv_version}"
                for m in UV_IMAGE_RE.finditer(line)
                if m.group(2) != uv_version
            )
            line = UV_IMAGE_RE.sub(rf"\g<1>{uv_version}", line)

        new_lines.append(line + ending)

    return "\n".join(new_lines), list(dict.fromkeys(changes))


def read_exact(path: Path) -> str:
    """Read a file without translating its line endings."""
    with path.open(newline="") as handle:
        return handle.read()


def write_exact(path: Path, text: str) -> None:
    """Write a file without translating its line endings."""
    with path.open("w", newline="") as handle:
        handle.write(text)


# --- Discovering target files ------------------------------------------------


def _pinned_workflows(repo: Path) -> list[Path]:
    """Workflow files under `repo` that reference setup-uv or UV_VERSION."""
    wf_dir = repo / ".github" / "workflows"
    if not wf_dir.is_dir():
        return []
    files = sorted(list(wf_dir.glob("*.yml")) + list(wf_dir.glob("*.yaml")))
    return [
        f for f in files if "astral-sh/setup-uv" in f.read_text() or "UV_VERSION" in f.read_text()
    ]


def _is_dockerfile(name: str) -> bool:
    """True for Dockerfile, Dockerfile.dev, api.Dockerfile, Containerfile."""
    base = name.rsplit("/", 1)[-1]
    return base.startswith(("Dockerfile", "Containerfile")) or base.endswith(".Dockerfile")


def _pinned_dockerfiles(repo: Path) -> list[Path]:
    """Tracked Dockerfiles under `repo` that pull the uv image by version."""
    try:
        tracked = git(repo, "ls-files").splitlines()
    except subprocess.CalledProcessError:
        return []
    matched = []
    for rel in sorted(tracked):
        if not _is_dockerfile(rel):
            continue
        path = repo / rel
        try:
            text = path.read_text()
        except (OSError, UnicodeDecodeError):
            continue
        if UV_IMAGE_RE.search(text):
            matched.append(path)
    return matched


def home_first(repos: list[tuple[str, Path]]) -> list[tuple[str, Path]]:
    """Order (label, path) pairs with the home repo first, the rest as given."""
    return sorted(repos, key=lambda pair: pair[0] != "home")


def discover_files(
    git_root: Path,
    include_home: bool,
    repo_filter: set[str] | None = None,
    owner: str | None = None,
    current: bool = False,
) -> list[tuple[str, Path, list[Path]]]:
    """List (label, repo, [files]) for repos with uv/setup-uv pins.

    Repos come from the shared `select_repos`, so with an `owner` (and no
    `repo_filter`) clones of other people's repos are skipped, and with
    `current` only the repo containing the working directory is considered. `label` is the
    directory name, or "home" for the home-folder repo, which is listed first.
    """
    results = []
    for label, repo in home_first(
        select_repos(current, git_root, include_home, repo_filter, owner)
    ):
        matched = _pinned_workflows(repo) + _pinned_dockerfiles(repo)
        if matched:
            results.append((label, repo, matched))
    return results


# --- Resolving latest versions -----------------------------------------------


def resolve_latest() -> tuple[str, str, str]:
    """Return (uv_version, setup_uv_tag, setup_uv_sha) for the latest releases."""
    uv_tag = run(["gh", "api", "repos/astral-sh/uv/releases/latest", "--jq", ".tag_name"]).strip()
    uv_version = uv_tag[1:] if uv_tag.startswith("v") else uv_tag

    setup_uv_tag = run(
        [
            "gh",
            "api",
            "repos/astral-sh/setup-uv/releases/latest",
            "--jq",
            ".tag_name",
        ]
    ).strip()
    ref_out = run(
        [
            "gh",
            "api",
            f"repos/astral-sh/setup-uv/git/ref/tags/{setup_uv_tag}",
            "--jq",
            '.object.type + " " + .object.sha',
        ]
    ).strip()
    obj_type, sha = ref_out.split(" ", 1)
    if obj_type == "tag":
        sha = run(
            [
                "gh",
                "api",
                f"repos/astral-sh/setup-uv/git/tags/{sha}",
                "--jq",
                ".object.sha",
            ]
        ).strip()
    return uv_version, setup_uv_tag, sha


# --- Git / PR -----------------------------------------------------------------


def make_pr(
    label: str, repo: Path, files: list[Path], uv_version: str, action_sha: str, action_tag: str
) -> str | None:
    rel_paths = [str(f.relative_to(repo)) for f in files]
    if git(repo, "status", "--porcelain", "--", *rel_paths):
        print(f"skipping {label}: uncommitted changes in {', '.join(rel_paths)}")
        return None

    previous = saved_checkout(repo)
    git(repo, "fetch", "origin")
    try:
        base_ref = git(repo, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    except subprocess.CalledProcessError:
        base_ref = "origin/main"
    base = base_ref.split("/", 1)[1] if base_ref.startswith("origin/") else base_ref

    stamp = datetime.datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    branch = f"chore/update-uv-pins-{stamp}"
    git(repo, "switch", "-c", branch, f"origin/{base}")

    try:
        changed = {}
        for f in files:
            new_text, changes = rewrite(read_exact(f), uv_version, action_sha, action_tag)
            if changes:
                changed[f] = (new_text, changes)

        if not changed:
            print(f"  {label}: already up to date with origin/{base}")
            git(repo, "switch", *previous)
            git(repo, "branch", "-D", branch)
            return None

        for f, (new_text, _) in changed.items():
            write_exact(f, new_text)

        git(repo, "add", *[str(f.relative_to(repo)) for f in changed])

        all_changes = [c for _, cs in changed.values() for c in cs]
        parts = []
        if any(c.startswith("uv ") for c in all_changes):
            parts.append(f"uv to {uv_version}")
        if any(c.startswith("setup-uv ") for c in all_changes):
            parts.append(f"setup-uv to {action_tag}")
        # `ci` when only workflows changed; `chore` once a Dockerfile is in it.
        only_workflows = all(".github/workflows/" in f.as_posix() for f in changed)
        msg = ("ci" if only_workflows else "chore") + ": update " + " and ".join(parts)

        git(repo, "commit", "-m", msg)
        git(repo, "push", "-u", "origin", branch)

        body_lines = ["Pins updated by the `update-uv-pins` skill.", ""]
        for f, (_, cs) in changed.items():
            body_lines.append(f"- `{f.relative_to(repo)}`: " + "; ".join(cs))

        return create_pr(repo, branch, base, msg, "\n".join(body_lines))
    finally:
        if saved_checkout(repo) != previous:
            git(repo, "switch", *previous)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the would-be changes without touching git.",
    )
    parser.add_argument(
        "--current",
        action="store_true",
        help="Act on only the git repo containing the working directory; "
        "ignores --git-root, --repo, --no-home, and the owner filter.",
    )
    parser.add_argument(
        "--git-root",
        default=str(Path.home() / "git"),
        metavar="PATH",
        help="Root directory containing repo clones (default: ~/git).",
    )
    parser.add_argument(
        "--repo",
        action="append",
        metavar="NAME",
        help='Limit to a repo by directory name ("home" selects the home repo). '
        "Repeatable; overrides the owner filter.",
    )
    parser.add_argument("--no-home", action="store_true", help="Skip the home repo.")
    parser.add_argument(
        "--owner",
        default="ryanspletzer",
        metavar="NAME",
        help="GitHub owner whose repos are acted on (default: ryanspletzer).",
    )
    parser.add_argument(
        "--all-repos",
        action="store_true",
        help="Act on every repo regardless of origin owner.",
    )
    args = parser.parse_args()

    git_root = Path(args.git_root).expanduser()
    if not args.current and not git_root.is_dir():
        sys.exit(f"error: {git_root} not found")

    uv_version, action_tag, action_sha = resolve_latest()
    print(f"Latest: uv {uv_version}, setup-uv {action_tag} ({action_sha[:8]}...)")

    repo_filter = set(args.repo) if args.repo else None
    include_home = not args.no_home and (repo_filter is None or "home" in repo_filter)
    owner = None if args.all_repos else args.owner
    repos = discover_files(git_root, include_home, repo_filter, owner, args.current)
    if not repos:
        print("No repos with uv pins found.")
        return

    pr_urls = []
    for label, repo, files in repos:
        print(f"\n{label}:")
        changed = {}
        for f in files:
            _new_text, changes = rewrite(read_exact(f), uv_version, action_sha, action_tag)
            if changes:
                changed[f] = changes

        if not changed:
            print("  already up to date")
            continue

        for f, changes in changed.items():
            print(f"  {f.relative_to(repo)}:")
            for c in changes:
                print(f"    {c}")

        if args.dry_run:
            print("  (dry run: no changes made)")
            continue

        pr_url = make_pr(label, repo, list(changed), uv_version, action_sha, action_tag)
        if pr_url:
            pr_urls.append(pr_url)

    if pr_urls:
        print("\nPRs created:")
        for url in pr_urls:
            print(f"  {url}")


if __name__ == "__main__":
    main()
