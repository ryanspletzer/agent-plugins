#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Bump the outdated PyPI, npm, and Docker Hub tool pins in local repo clones.

Reuses the scan from `check-pinned-tools`, so a pin is bumped only when that
skill would report it as `OUTDATED`: a tool pinned to an exact version through
`uvx`, `npx`, a pre-commit hook's `additional_dependencies`, or a Docker Hub
image tag on a line that runs docker. Each pin moves to the newest stable
release that is past the dependency cool-down. A Docker image pinned by digest
gets the digest of the new tag. Where a tracked Markdown file repeats a bumped
pin, it moves too, so the documented command stays the one CI runs.

With no flags the script prints the plan and changes nothing. With `--apply`
it opens one pull request per repo that has an outdated pin: it branches off
the default branch, rewrites the pins there, commits, pushes, and opens the
pull request. The previous checkout is restored afterwards. A repo that is
archived on GitHub, or that still has a pull request from an earlier run open,
is skipped in both modes.

A workflow can hold uv to a fixed `UV_EXCLUDE_NEWER` date, which also keys its
uv cache. A PyPI pin newer than that date cannot be installed, so when a PyPI
pin is bumped, each such date that is older than the cool-down cutoff moves to
the cutoff: today minus `--cooldown-days`.

Usage:
  update_pinned_tools.py [--apply] [--git-root PATH] [--repo NAME ...]
                         [--no-home] [--current] [--owner NAME] [--all-repos]
                         [--tool NAME ...] [--cooldown-days N] [--timeout N]
                         [--json]

  --apply       Open the pull requests. Without it, print the plan only.
  --git-root    Root directory containing repo clones (default: ~/git).
  --repo        Limit to this repo (by directory name; "home" selects the
                home repo). Repeatable, and overrides the owner filter.
  --no-home     Skip the home-folder repo (~).
  --current     Act on only the repo containing the working directory.
  --owner       Only act on repos whose origin remote belongs to this
                GitHub owner (default: ryanspletzer).
  --all-repos   Act on every repo regardless of origin owner.
  --tool        Bump only this package or image. Repeatable.
  --cooldown-days
                A release younger than this is not yet pinned (default: 3).
  --timeout     Seconds to wait for the commit-signing prompt (default: 120).
  --json        Emit one JSON object per repo instead of a human-readable
                report.
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
import shutil
import subprocess
import sys
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

CHECK_SCRIPTS_DIR = Path(__file__).resolve().parent.parent.parent / "check-pinned-tools" / "scripts"
sys.path.insert(0, str(CHECK_SCRIPTS_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))

import check_pinned_tools as check  # noqa: E402
from checkout import saved_checkout  # noqa: E402
from gh_rest import create_pr, remote_repo  # noqa: E402
from signing import preflight_signing  # noqa: E402

BRANCH_PREFIX = "chore/update-pinned-tools-"
COMMIT_TITLE = "chore(deps): bump pinned tools"
OUTCOME_ORDER = ["UPDATED", "WOULD_UPDATE", "SKIPPED", "FAILED"]
KIND_REGISTRY = {kind: registry for registry, kind in check.REGISTRY_KIND.items()}
DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")
# A release history records the versions that were pinned at the time.
HISTORY_NAMES = ("changelog", "history", "releases")

DigestLookup = Callable[[str, str], str | None]


@dataclass(frozen=True)
class Bump:
    """One pin to move: a package or image, from one version to another."""

    registry: str
    name: str
    current: str
    latest: str


@dataclass
class RepoPlan:
    """What a run would change in one repo."""

    # Relative path -> the file's full new text.
    edits: dict[str, str] = field(default_factory=dict)
    # Each bump with the relative paths it changes, in the order found.
    bumps: dict[Bump, list[str]] = field(default_factory=dict)
    # Relative path -> (old, new) UV_EXCLUDE_NEWER date of a workflow.
    dates: dict[str, tuple[str, str]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


# --- Subprocess helpers --------------------------------------------------


def run(cmd: list[str], **kwargs: Any) -> str:
    """Run a command, return stdout, raise CalledProcessError on failure."""
    result = subprocess.run(cmd, capture_output=True, text=True, check=True, **kwargs)
    return result.stdout


def git(repo: Path, *args: str) -> str:
    """Run a git command inside ``repo`` and return stripped stdout."""
    return run(["git", "-C", str(repo), *args]).strip()


def _tail(text: str, n: int = 5) -> str:
    """Return the last n non-blank lines of text, joined for a compact note."""
    lines = [line for line in text.strip().splitlines() if line.strip()]
    return " | ".join(lines[-n:]) if lines else "(no output)"


def read_exact(path: Path) -> str:
    """Read a file without translating its line endings."""
    with path.open(newline="", encoding="utf-8") as handle:
        return handle.read()


def write_exact(path: Path, text: str) -> None:
    """Write a file without translating its line endings."""
    with path.open("w", newline="", encoding="utf-8") as handle:
        handle.write(text)


# --- Rewriting -------------------------------------------------------------

# What may not come straight before a pin, so `ruff` is not found in `my-ruff`
# and `claude-code` is not found in `@anthropic-ai/claude-code`.
_NOT_BEFORE = r"(?<![\w.@/-])"
# What may not come straight after a version, so 1.7.1 is not found in 1.7.12
# or 1.7.1-rc1. A sentence's full stop may follow.
_NOT_AFTER = r"(?!\.\d)(?![\w+-])"


def spec_pattern(bump: Bump) -> re.Pattern[str]:
    """The pattern that finds this bump's pin as it is written in a file."""
    name = re.escape(bump.name)
    version = re.escape(bump.current)
    if bump.registry == "pypi":
        return re.compile(rf"{_NOT_BEFORE}({name}(?:\[[^\]]*\])?(?:==|@)){version}{_NOT_AFTER}")
    if bump.registry == "npm":
        return re.compile(rf"{_NOT_BEFORE}({name}@){version}{_NOT_AFTER}")
    return re.compile(
        rf"{_NOT_BEFORE}((?:docker://)?{name}:){version}(@sha256:[0-9a-f]{{64}})?{_NOT_AFTER}"
    )


def rewrite_spec(text: str, bump: Bump, digest: DigestLookup) -> tuple[str, int, int]:
    """Move every occurrence of a pin in `text` to the bump's latest version.

    Returns (new text, pins moved, pins left). A Docker image pinned by digest
    is left as it is when the digest of the new tag cannot be found, because a
    new tag beside the old digest would name two different images.
    """
    moved = 0
    left = 0

    def replace(match: re.Match[str]) -> str:
        nonlocal moved, left
        suffix = ""
        if bump.registry == "docker" and match.group(2):
            found = digest(bump.name, bump.latest)
            if found is None:
                left += 1
                return match.group(0)
            suffix = "@" + found
        moved += 1
        return f"{match.group(1)}{bump.latest}{suffix}"

    return spec_pattern(bump).sub(replace, text), moved, left


def docker_digest(image: str, tag: str, fetch: Callable[[str], Any | None]) -> str | None:
    """Return the `sha256:` digest Docker Hub lists for an image tag, or None."""
    url = (
        f"https://hub.docker.com/v2/repositories/{urllib.parse.quote(image)}"
        f"/tags/{urllib.parse.quote(tag, safe='')}"
    )
    doc = fetch(url)
    found = doc.get("digest") if isinstance(doc, dict) else None
    return found if isinstance(found, str) and DIGEST_RE.fullmatch(found) else None


class DigestResolver:
    """Caches the digest of each image tag looked up."""

    def __init__(self, fetch: Callable[[str], Any | None] = check.fetch_json) -> None:
        self._fetch = fetch
        self._cache: dict[tuple[str, str], str | None] = {}

    def __call__(self, image: str, tag: str) -> str | None:
        key = (image, tag)
        if key not in self._cache:
            self._cache[key] = docker_digest(image, tag, self._fetch)
        return self._cache[key]


EXCLUDE_NEWER_RE = re.compile(
    r"""^([ \t]*UV_EXCLUDE_NEWER:[ \t]*["']?)(\d{4}-\d{2}-\d{2})(?!\d)""", re.MULTILINE
)


def rewrite_exclude_newer(text: str, cutoff: datetime.date) -> tuple[str, str | None]:
    """Move each `UV_EXCLUDE_NEWER` date in a workflow that is older than `cutoff`.

    Returns (new text, the oldest date that moved or None). A date at or past
    the cutoff stays, and so does one that is not a real date.
    """
    moved: list[str] = []

    def replace(match: re.Match[str]) -> str:
        try:
            current = datetime.date.fromisoformat(match.group(2))
        except ValueError:
            return match.group(0)
        if current >= cutoff:
            return match.group(0)
        moved.append(match.group(2))
        return match.group(1) + cutoff.isoformat()

    new_text = EXCLUDE_NEWER_RE.sub(replace, text)
    return new_text, min(moved) if moved else None


# --- Planning ------------------------------------------------------------


def outdated_bumps(findings: list[dict[str, Any]], tools: set[str] | None) -> dict[str, list[Bump]]:
    """Group the outdated registry pins of one repo by the file they are in.

    Returns {relative path: bumps}, each file's bumps in line order and named
    once. With `tools`, other packages are left out.
    """
    by_file: dict[str, list[tuple[int, Bump]]] = {}
    for finding in findings:
        registry = KIND_REGISTRY.get(finding["kind"])
        if registry is None or finding["verdict"] != "OUTDATED":
            continue
        if tools is not None and finding["name"] not in tools:
            continue
        bump = Bump(registry, finding["name"], finding["current"], finding["latest"])
        by_file.setdefault(finding["file"], []).append((finding["line"], bump))
    return {
        rel: list(dict.fromkeys(bump for _, bump in sorted(pins, key=_pin_order)))
        for rel, pins in by_file.items()
    }


def _pin_order(pin: tuple[int, Bump]) -> tuple[int, str, str, str]:
    """Order pins by line, then by what they name."""
    lineno, bump = pin
    return lineno, bump.registry, bump.name, bump.current


def is_history(rel: str) -> bool:
    """True for a changelog or release history, whose old versions are the record."""
    return Path(rel).name.lower().startswith(HISTORY_NAMES)


def tracked_markdown(repo: Path) -> list[str]:
    """Return the repo's tracked Markdown files that a bump may follow into."""
    try:
        listed = run(["git", "-C", str(repo), "ls-files", "-z", "--", "*.md"])
    except (subprocess.CalledProcessError, OSError):
        return []
    files = sorted(rel for rel in listed.split("\0") if rel and not is_history(rel))
    return [rel for rel in files if (repo / rel).is_file() and not (repo / rel).is_symlink()]


def plan_repo(
    repo_path: Path,
    findings: list[dict[str, Any]],
    tools: set[str] | None,
    digest: DigestLookup,
    cutoff: datetime.date | None = None,
) -> RepoPlan:
    """Work out the edits that move a repo's outdated pins, changing nothing.

    With `cutoff`, a workflow's `UV_EXCLUDE_NEWER` date older than it moves to
    it when a PyPI pin is bumped, so uv can install the new release.
    """
    plan = RepoPlan()

    def record(bump: Bump, rel: str) -> None:
        files = plan.bumps.setdefault(bump, [])
        if rel not in files:
            files.append(rel)

    for rel, bumps in outdated_bumps(findings, tools).items():
        try:
            text = read_exact(repo_path / rel)
        except (OSError, UnicodeDecodeError) as exc:
            plan.notes.append(f"{rel}: could not be read ({exc})")
            continue
        new_text = text
        for bump in bumps:
            new_text, moved, left = rewrite_spec(new_text, bump, digest)
            if moved:
                record(bump, rel)
            if left:
                plan.notes.append(
                    f"{rel}: {bump.name} {bump.current} left as it is,"
                    f" no digest found for {bump.latest}"
                )
            if not moved and not left:
                plan.notes.append(f"{rel}: {bump.name} {bump.current} not found as written")
        if new_text != text:
            plan.edits[rel] = new_text

    # Markdown follows only a pin that moved in a file CI or a hook reads.
    applied = list(plan.bumps)
    if applied:
        for rel in tracked_markdown(repo_path):
            if rel in plan.edits:
                continue
            try:
                text = read_exact(repo_path / rel)
            except (OSError, UnicodeDecodeError):
                continue
            new_text = text
            for bump in applied:
                new_text, moved, _left = rewrite_spec(new_text, bump, digest)
                if moved:
                    record(bump, rel)
            if new_text != text:
                plan.edits[rel] = new_text

    if cutoff is not None and any(bump.registry == "pypi" for bump in applied):
        for path in check.workflow_files(repo_path):
            rel = str(path.relative_to(repo_path))
            try:
                text = plan.edits[rel] if rel in plan.edits else read_exact(path)
            except (OSError, UnicodeDecodeError):
                continue
            new_text, old = rewrite_exclude_newer(text, cutoff)
            if old is not None:
                plan.edits[rel] = new_text
                plan.dates[rel] = (old, cutoff.isoformat())
    return plan


def scan(
    repo_label: str,
    repo_path: Path,
    registries: check.RegistryResolver,
    now: datetime.datetime,
    cooldown_days: int,
    tools: set[str] | None,
    digest: DigestLookup,
) -> RepoPlan:
    """Read a repo's registry pins as they are checked out and plan their bumps."""
    findings = check.check_registry_pins(repo_label, repo_path, registries, now, cooldown_days)
    cutoff = (now - datetime.timedelta(days=cooldown_days)).date()
    return plan_repo(repo_path, findings, tools, digest, cutoff)


def bump_records(plan: RepoPlan) -> list[dict[str, Any]]:
    """The plan's bumps as plain records for the report."""
    return [
        {
            "kind": check.REGISTRY_KIND[bump.registry],
            "name": bump.name,
            "current": bump.current,
            "latest": bump.latest,
            "files": files,
        }
        for bump, files in plan.bumps.items()
    ]


def date_records(plan: RepoPlan) -> list[dict[str, str]]:
    """The plan's `UV_EXCLUDE_NEWER` moves as plain records for the report."""
    return [{"file": rel, "current": old, "latest": new} for rel, (old, new) in plan.dates.items()]


def format_pr_body(bumps: list[dict[str, Any]], dates: list[dict[str, str]] | None = None) -> str:
    """List each bump and the files it changed, then the dates that moved."""
    lines = [
        "Pins bumped by the `update-pinned-tools` skill,",
        "each to the newest stable release past the dependency cool-down.",
        "",
    ]
    for bump in bumps:
        files = ", ".join(f"`{rel}`" for rel in bump["files"])
        lines.append(f"- `{bump['name']}` {bump['current']} -> {bump['latest']}: {files}")
    lines.extend(
        f"- `UV_EXCLUDE_NEWER` {date['current']} -> {date['latest']}: `{date['file']}`,"
        " so uv can install the new PyPI pins"
        for date in dates or []
    )
    return "\n".join(lines)


# --- Repos to leave alone ------------------------------------------------

GhApi = Callable[[list[str]], str]


def gh_api(args: list[str]) -> str:
    """Run a `gh api` call and return its output; raises when it fails."""
    return run(["gh", "api", *args]).strip()


def open_bump_prs(pulls: Any) -> list[str]:
    """Return the URLs of the open pull requests an earlier run of this script opened."""
    if not isinstance(pulls, list):
        return []
    urls = []
    for pull in pulls:
        head = pull.get("head") if isinstance(pull, dict) else None
        ref = head.get("ref") if isinstance(head, dict) else None
        if isinstance(ref, str) and ref.startswith(BRANCH_PREFIX):
            urls.append(str(pull.get("html_url")))
    return urls


def skip_reason(origin_url: str, api: GhApi = gh_api) -> str | None:
    """Say why a repo must be left alone, or None when a pull request can be opened.

    An archived repo refuses the push, and a repo with a pull request from an
    earlier run still open would get a second one for the same pins. A repo
    whose state cannot be read is left alone too.
    """
    repo = remote_repo(origin_url)
    if repo is None:
        return "cannot derive OWNER/NAME from the origin remote"
    try:
        archived = api([f"repos/{repo}", "--jq", ".archived"])
        pulls = json.loads(api([f"repos/{repo}/pulls?state=open&per_page=100"]))
    except (subprocess.CalledProcessError, OSError, ValueError) as exc:
        detail = getattr(exc, "stderr", None) or str(exc)
        return f"could not read the repo on GitHub: {_tail(detail)}"
    if archived == "true":
        return "the repo is archived on GitHub"
    urls = open_bump_prs(pulls)
    if urls:
        return f"an earlier pinned-tools pull request is still open: {', '.join(urls)}"
    return None


def repo_skip_reason(repo_path: Path) -> str | None:
    """Return the reason to leave the repo at `repo_path` alone, or None."""
    try:
        origin_url = git(repo_path, "remote", "get-url", "origin")
    except subprocess.CalledProcessError:
        return "the repo has no origin remote"
    return skip_reason(origin_url)


# --- Applying ------------------------------------------------------------


def default_base_branch(repo: Path) -> str:
    """Return the default branch name of origin, falling back to main."""
    try:
        ref = git(repo, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    except subprocess.CalledProcessError:
        return "main"
    return ref.split("/", 1)[1] if ref.startswith("origin/") else ref


def _result(
    repo_label: str,
    outcome: str,
    reason: str | None,
    plan: RepoPlan | None = None,
    pr_url: str | None = None,
) -> dict[str, Any]:
    """Build the record for one repo."""
    return {
        "repo": repo_label,
        "outcome": outcome,
        "reason": reason,
        "pr_url": pr_url,
        "bumps": bump_records(plan) if plan else [],
        "dates": date_records(plan) if plan else [],
        "notes": list(plan.notes) if plan else [],
    }


def update_repo(
    repo_label: str,
    repo_path: Path,
    planned: RepoPlan,
    rescan: Callable[[], RepoPlan],
) -> dict[str, Any]:
    """Open the pull request that moves one repo's pins.

    `planned` is the plan read from the current checkout, which says which
    files must be clean. `rescan` reads the pins again once the default
    branch is checked out, since that is what the pull request changes.
    """
    dirty = git(repo_path, "status", "--porcelain", "--", *planned.edits)
    if dirty:
        return _result(
            repo_label, "SKIPPED", f"uncommitted changes in {', '.join(planned.edits)}", planned
        )

    previous = saved_checkout(repo_path)
    git(repo_path, "fetch", "origin")
    base = default_base_branch(repo_path)
    stamp = datetime.datetime.now(tz=datetime.UTC).strftime("%Y%m%d-%H%M%S")
    branch = f"{BRANCH_PREFIX}{stamp}"
    git(repo_path, "switch", "-c", branch, f"origin/{base}")

    discard_branch = False
    try:
        plan = rescan()
        if not plan.edits:
            discard_branch = True
            return _result(repo_label, "SKIPPED", f"no outdated pin on origin/{base}", plan)

        for rel, text in plan.edits.items():
            write_exact(repo_path / rel, text)
        body = format_pr_body(bump_records(plan), date_records(plan))
        pushed = False
        try:
            git(repo_path, "add", "--", *plan.edits)
            git(repo_path, "commit", "-m", COMMIT_TITLE, "-m", body)
            git(repo_path, "push", "-u", "origin", branch)
            pushed = True
            pr_url = create_pr(repo_path, branch, base, COMMIT_TITLE, body)
        except subprocess.CalledProcessError as exc:
            detail = _tail(exc.stderr or exc.stdout or "")
            if pushed:
                # The branch is on origin, so it is kept for the pull request.
                return _result(
                    repo_label, "FAILED", f"branch {branch} is pushed, no PR: {detail}", plan
                )
            if git(repo_path, "rev-list", "--count", f"origin/{base}..HEAD") == "0":
                # The commit itself failed (for example, signing was cancelled):
                # drop the rewritten files so nothing leaks onto the previous
                # checkout.
                git(repo_path, "restore", "--staged", "--worktree", "--", *plan.edits)
            # Nothing reached origin, so the local branch is removed below.
            discard_branch = True
            return _result(repo_label, "FAILED", detail, plan)
        return _result(repo_label, "UPDATED", None, plan, pr_url)
    finally:
        if saved_checkout(repo_path) != previous:
            git(repo_path, "switch", *previous)
        if discard_branch:
            git(repo_path, "branch", "-D", branch)


# --- Report ----------------------------------------------------------------


def print_result(result: dict[str, Any]) -> None:
    """Print one repo's bumps and outcome."""
    print(f"{result['repo']}  {result['outcome']}")
    for bump in result["bumps"]:
        files = ", ".join(bump["files"])
        print(f"  {bump['name']}  {bump['current']} -> {bump['latest']}  {files}")
    for date in result["dates"]:
        print(f"  UV_EXCLUDE_NEWER  {date['current']} -> {date['latest']}  {date['file']}")
    if result["reason"]:
        print(f"  reason: {result['reason']}")
    for note in result["notes"]:
        print(f"  note: {note}")
    if result["pr_url"]:
        print(f"  PR: {result['pr_url']}")
    print()


def print_summary(results: list[dict[str, Any]], applied: bool) -> None:
    """Print the outcome counts and the pull requests opened."""
    if not results:
        print("All pinned tools are current.")
        return
    print(f"Done: {len(results)} repo(s) with outdated pins")
    for outcome in OUTCOME_ORDER:
        count = sum(1 for r in results if r["outcome"] == outcome)
        if count:
            print(f"  {outcome}: {count}")
    urls = [r["pr_url"] for r in results if r["pr_url"]]
    if urls:
        print()
        print("PRs created:")
        for url in urls:
            print(f"  {url}")
    if not applied:
        print()
        print("Dry run: nothing was changed. Re-run with --apply to open the pull requests.")


# --- CLI -------------------------------------------------------------------


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description="Bump the outdated PyPI, npm, and Docker Hub tool pins in local repo clones."
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Open the pull requests. Without it, print the plan and change nothing.",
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
    parser.add_argument(
        "--tool",
        action="append",
        metavar="NAME",
        help="Bump only this package or image, such as ruff or rhysd/actionlint. Repeatable.",
    )
    parser.add_argument(
        "--cooldown-days",
        type=int,
        default=3,
        metavar="N",
        help="A release younger than this many days is not yet pinned (default: 3).",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=120,
        metavar="N",
        help="Seconds to wait for the commit-signing prompt (default: 120).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit one JSON object per repo instead of the human-readable report.",
    )
    args = parser.parse_args(argv)
    if args.cooldown_days < 0:
        parser.error("--cooldown-days must not be negative")
    return args


def main() -> None:
    args = parse_args()

    for tool in ("git", "gh"):
        if shutil.which(tool) is None:
            sys.exit(f"error: `{tool}` CLI not found on PATH")

    git_root = Path(args.git_root).expanduser()
    if not args.current and not git_root.is_dir():
        sys.exit(f"error: {git_root} not found")
    repo_filter = set(args.repo) if args.repo else None
    include_home = not args.no_home and (repo_filter is None or "home" in repo_filter)
    owner = None if args.all_repos else args.owner
    repos = check.select_repos(args.current, git_root, include_home, repo_filter, owner)

    registries = check.RegistryResolver()
    digest = DigestResolver()
    now = datetime.datetime.now(tz=datetime.UTC)
    tools = set(args.tool) if args.tool else None

    def scan_repo(label: str, path: Path) -> RepoPlan:
        return scan(label, path, registries, now, args.cooldown_days, tools, digest)

    plans = [(label, path, scan_repo(label, path)) for label, path in repos]
    plans = [(label, path, plan) for label, path, plan in plans if plan.edits or plan.notes]

    if args.apply and any(plan.edits for _, _, plan in plans):
        note = preflight_signing(args.timeout)
        if note is not None:
            sys.exit(
                "error: commit signing is configured but failed; unlock the "
                f"signing key (answer the pinentry / touch the token) and rerun: {note}"
            )

    results: list[dict[str, Any]] = []
    for label, path, plan in plans:
        if not plan.edits:
            result = _result(label, "SKIPPED", "no pin could be rewritten", plan)
        elif (reason := repo_skip_reason(path)) is not None:
            result = _result(label, "SKIPPED", reason, plan)
        elif not args.apply:
            result = _result(label, "WOULD_UPDATE", None, plan)
        else:
            try:
                result = update_repo(label, path, plan, lambda lb=label, pt=path: scan_repo(lb, pt))
            except subprocess.CalledProcessError as exc:
                result = _result(label, "FAILED", _tail(exc.stderr or exc.stdout or ""), plan)
        results.append(result)
        if not args.json:
            print_result(result)

    if args.json:
        print(json.dumps(results, indent=2))
    else:
        print_summary(results, args.apply)

    if any(r["outcome"] == "FAILED" for r in results):
        sys.exit(1)


if __name__ == "__main__":
    main()
