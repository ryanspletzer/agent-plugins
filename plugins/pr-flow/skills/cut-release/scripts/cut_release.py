#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Cut a release of a repo that publishes: prepare its changelog, then tag it.

Two steps, with the release pull request between them:

  cut_release.py prepare [--version X.Y.Z | --bump LEVEL] [--apply]
      Pick the next version from the Conventional Commits since the last
      `vX.Y.Z` tag, and move what `CHANGELOG.md` lists under `[Unreleased]`
      into a section for it. Edits only `CHANGELOG.md`, and only with --apply.

  cut_release.py tag [--version X.Y.Z] [--apply]
      Once that pull request is merged, create the signed, annotated tag
      `vX.Y.Z` on the head of the default branch and push it. With --apply.

Each run reports exactly one outcome. Without --apply it prints its plan and
changes nothing in the work tree or on the remote; it does run `git fetch`.
It never moves or deletes a tag, never bypasses signing, and needs no
particular branch checked out for `tag`.
"""

from __future__ import annotations

import argparse
import datetime
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

CHANGELOG = "CHANGELOG.md"
SIGNING_TIMEOUT_SECONDS = 120
LEVELS = ("major", "minor", "patch")
EXIT_CODES = {
    "PREPARED": 0,
    "WOULD_PREPARE": 0,
    "TAGGED": 0,
    "WOULD_TAG": 0,
    "BLOCKED": 2,
    "FAILED": 1,
}

TAG_RE = re.compile(r"v(\d+)\.(\d+)\.(\d+)")
VERSION_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")
SUBJECT_RE = re.compile(r"([a-z]+)(?:\([^()]*\))?(!)?: \S")
BREAKING_RE = re.compile(r"^BREAKING[ -]CHANGE: ", re.MULTILINE)
HEADING_RE = re.compile(r"^## \[([^\]]+)\]", re.MULTILINE)
LINK_RE = re.compile(r"^\[([^\]]+)\]: (\S+)[ \t]*$", re.MULTILINE)
UNRELEASED_LINK_RE = re.compile(
    r"^\[Unreleased\]: (\S+)/compare/(\S+?)\.\.\.HEAD[ \t]*$", re.MULTILINE
)

Version = tuple[int, int, int]


class Blocked(Exception):
    """A precondition failed; the message is the reason the report gives."""


# --- Pure decisions -------------------------------------------------------


def parse_version(text: str) -> Version | None:
    """Parse `X.Y.Z` into a tuple, or None when it is anything else."""
    match = VERSION_RE.fullmatch(text)
    return (int(match[1]), int(match[2]), int(match[3])) if match else None


def spell(version: Version) -> str:
    """Write a version tuple as `X.Y.Z`."""
    return ".".join(map(str, version))


def latest_version(tags: list[str]) -> Version | None:
    """Return the highest version among `vX.Y.Z` tags; other tags are not releases."""
    versions = [
        (int(m[1]), int(m[2]), int(m[3])) for m in map(TAG_RE.fullmatch, tags) if m is not None
    ]
    return max(versions, default=None)


def commit_level(message: str) -> str | None:
    """Return the bump one commit calls for: major, minor, patch, or None.

    A breaking change (`!` after the type, or a `BREAKING CHANGE:` footer) is
    a major, `feat` is a minor, and `fix` is a patch. No other type releases.
    """
    lines = message.strip().splitlines()
    match = SUBJECT_RE.match(lines[0]) if lines else None
    if (match and match[2]) or BREAKING_RE.search(message):
        return "major"
    if match and match[1] == "feat":
        return "minor"
    if match and match[1] == "fix":
        return "patch"
    return None


def bump_level(messages: list[str]) -> tuple[str | None, dict[str, int]]:
    """Return the highest bump the commits call for, and how many call for each."""
    counts = dict.fromkeys(LEVELS, 0)
    for message in messages:
        level = commit_level(message)
        if level:
            counts[level] += 1
    return next((level for level in LEVELS if counts[level]), None), counts


def bump(version: Version, level: str) -> Version:
    """Apply a bump level to a version."""
    major, minor, patch = version
    if level == "major":
        return (major + 1, 0, 0)
    if level == "minor":
        return (major, minor + 1, 0)
    return (major, minor, patch + 1)


def describe_counts(counts: dict[str, int]) -> str:
    """Say which commits decided the bump, such as `2 feat, 1 fix`."""
    names = {"major": "breaking", "minor": "feat", "patch": "fix"}
    parts = [f"{counts[level]} {names[level]}" for level in LEVELS if counts[level]]
    return ", ".join(parts) if parts else "no feat, fix, or breaking commit"


def choose_version(
    requested: str | None,
    level: str | None,
    latest: Version | None,
    messages: list[str],
) -> tuple[Version, str]:
    """Return the version to release and a note saying how it was chosen."""
    if requested is not None:
        version = parse_version(requested)
        if version is None:
            raise Blocked(f"--version {requested!r} is not X.Y.Z")
        if latest is not None and version <= latest:
            raise Blocked(f"version {requested} is not above the latest tag, v{spell(latest)}")
        return version, "given with --version"
    if latest is None:
        raise Blocked("the repo has no vX.Y.Z tag yet; name the first version with --version")
    from_commits, counts = bump_level(messages)
    since = f"since v{spell(latest)}"
    if level is not None:
        return bump(
            latest, level
        ), f"{level}, given with --bump ({describe_counts(counts)} {since})"
    if from_commits is None:
        raise Blocked(
            f"nothing to release: no feat, fix, or breaking commit {since}; "
            "pass --bump or --version to release anyway"
        )
    return bump(latest, from_commits), f"{from_commits}: {describe_counts(counts)} {since}"


def released_versions(changelog: str) -> list[str]:
    """Return the changelog's section names in order, `Unreleased` left out."""
    return [name for name in HEADING_RE.findall(changelog) if name.lower() != "unreleased"]


def unreleased_span(changelog: str) -> tuple[int, int] | None:
    """Return where the text under `## [Unreleased]` starts and ends, or None without one.

    It ends at the next section, or at the first link definition where the
    file closes with Keep a Changelog's compare links.
    """
    headings = list(HEADING_RE.finditer(changelog))
    unreleased = next((m for m in headings if m[1].lower() == "unreleased"), None)
    if unreleased is None:
        return None
    newline = changelog.find("\n", unreleased.start())
    start = len(changelog) if newline == -1 else newline + 1
    following = [m.start() for m in headings if m.start() > unreleased.start()]
    first_link = LINK_RE.search(changelog, start)
    ends = [*following[:1], *([first_link.start()] if first_link else []), len(changelog)]
    return start, min(ends)


def unreleased_entries(changelog: str) -> str:
    """Return what is listed under `## [Unreleased]`, or an empty string."""
    span = unreleased_span(changelog)
    return changelog[span[0] : span[1]].strip() if span else ""


def cut_changelog(changelog: str, version: str, date: str, previous: str | None) -> tuple[str, str]:
    """Move what is under `[Unreleased]` into a section for the version.

    Returns (new changelog, the new section). The `[Unreleased]` heading
    stays, empty, above the new section. Where the file ends with Keep a
    Changelog's compare links, the `[Unreleased]` link is repointed at the new
    tag and a link for the version is added under it.
    """
    if version in released_versions(changelog):
        raise Blocked(f"{CHANGELOG} already has a section for {version}")
    span = unreleased_span(changelog)
    if span is None:
        raise Blocked(f"{CHANGELOG} has no '## [Unreleased]' section")
    body = unreleased_entries(changelog)
    if not body:
        raise Blocked(
            f"nothing is listed under '## [Unreleased]' in {CHANGELOG}; "
            "write the entries for this release there first"
        )

    section = f"## [{version}] - {date}\n\n{body}\n"
    rest = changelog[span[1] :]
    new = f"{changelog[: span[0]]}\n{section}" + (f"\n{rest}" if rest else "")
    return _repoint_links(new, version, previous), section


def _repoint_links(changelog: str, version: str, previous: str | None) -> str:
    """Update the compare links at the foot of the changelog, where it has them."""
    match = UNRELEASED_LINK_RE.search(changelog)
    if match is None:
        return changelog
    base, old_tag = match[1], match[2]
    link = f"{base}/compare/{old_tag}...v{version}"
    if previous is None:
        link = f"{base}/releases/tag/v{version}"
    lines = f"[Unreleased]: {base}/compare/v{version}...HEAD\n[{version}]: {link}"
    return changelog[: match.start()] + lines + changelog[match.end() :]


def release_branch(version: str) -> str:
    """The house branch name for a version's release pull request."""
    return f"chore/release-v{version.replace('.', '-')}"


def tag_reasons(
    version: str,
    changelog: str | None,
    latest: Version | None,
    local_tags: list[str],
    remote_tags: list[str],
) -> list[str]:
    """Return why the version cannot be tagged on the default branch's head."""
    reasons = []
    tag = f"v{version}"
    parsed = parse_version(version)
    if parsed is None:
        return [f"version {version!r} is not X.Y.Z"]
    if changelog is None:
        reasons.append(f"the default branch has no {CHANGELOG}")
    elif version not in released_versions(changelog):
        reasons.append(
            f"{CHANGELOG} on the default branch has no section for {version}; "
            "merge the release pull request first"
        )
    elif unreleased_entries(changelog):
        reasons.append(
            f"{CHANGELOG} on the default branch lists entries under '## [Unreleased]', "
            f"so its head holds changes that {version} does not cover; prepare a release for them"
        )
    if tag in remote_tags:
        reasons.append(f"tag {tag} already exists on origin; a published version is never changed")
    elif tag in local_tags:
        reasons.append(
            f"tag {tag} exists in this clone but not on origin; inspect it before going on"
        )
    elif latest is not None and parsed <= latest:
        reasons.append(f"version {version} is not above the latest tag, v{spell(latest)}")
    return reasons


# --- git ------------------------------------------------------------------


def run_git(
    args: list[str], cwd: str | None = None, **kwargs: Any
) -> subprocess.CompletedProcess[str]:
    """Run a `git` command; a missing git is exit 127."""
    try:
        return subprocess.run(
            ["git", *args], cwd=cwd, capture_output=True, text=True, check=False, **kwargs
        )
    except OSError as exc:
        return subprocess.CompletedProcess(["git", *args], 127, "", f"failed to run git: {exc}")


def git_value(args: list[str], cwd: str | None = None) -> str | None:
    """Return a git command's trimmed output, or None when it failed or printed nothing."""
    result = run_git(args, cwd)
    return result.stdout.strip() or None if result.returncode == 0 else None


def error_text(result: subprocess.CompletedProcess[str]) -> str:
    """Return what a failed command wrote, for a FAILED report."""
    return (result.stderr or result.stdout).strip() or f"exit {result.returncode}"


def gather(need_work_tree: bool) -> dict[str, Any]:
    """Read the repo: its root, default branch, tags, and the default branch's head."""
    root = git_value(["rev-parse", "--show-toplevel"])
    if root is None:
        raise Blocked("not inside a git work tree")
    fetch = run_git(["fetch", "origin", "--tags"], root)
    if fetch.returncode != 0:
        raise Blocked(f"could not fetch origin: {error_text(fetch)}")
    head_ref = git_value(["symbolic-ref", "--short", "refs/remotes/origin/HEAD"], root)
    default = head_ref or "origin/main"
    target = git_value(["rev-parse", "--verify", "--quiet", f"{default}^{{commit}}"], root)
    if target is None:
        raise Blocked(f"cannot find the default branch on origin ({default})")
    facts: dict[str, Any] = {"root": root, "default": default, "target": target}
    facts["local_tags"] = (git_value(["tag", "--list"], root) or "").split()
    if need_work_tree and run_git(["merge-base", "--is-ancestor", target, "HEAD"], root).returncode:
        raise Blocked(f"this checkout does not have the head of {default}; pull it first")
    return facts


def commit_messages(root: str, latest: Version | None) -> list[str]:
    """Return the full message of each commit on HEAD since the latest tag."""
    if latest is None:
        return []
    result = run_git(["log", "--format=%B%x00", f"v{spell(latest)}..HEAD"], root)
    return [m for m in result.stdout.split("\0") if m.strip()] if result.returncode == 0 else []


# --- Steps ----------------------------------------------------------------


def prepare(args: argparse.Namespace) -> dict[str, Any]:
    """Choose the version and cut the changelog section for it."""
    facts = gather(need_work_tree=True)
    root = facts["root"]
    latest = latest_version(facts["local_tags"])
    version, how = choose_version(args.version, args.bump, latest, commit_messages(root, latest))
    path = Path(root) / CHANGELOG
    try:
        changelog = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise Blocked(f"cannot read {CHANGELOG} at the repo root: {exc.strerror}") from exc
    previous = f"v{spell(latest)}" if latest else None
    new_text, section = cut_changelog(changelog, spell(version), args.date, previous)

    result = {
        "outcome": "WOULD_PREPARE",
        "lines": [
            f"version: {spell(version)} ({how})",
            f"changelog: {CHANGELOG}",
            f"branch: {release_branch(spell(version))}",
            f"subject: chore(release): v{spell(version)}",
            "section:",
            *(f"  {line}".rstrip() for line in section.splitlines()),
        ],
    }
    if args.apply:
        try:
            path.write_text(new_text, encoding="utf-8")
        except OSError as exc:
            return {"outcome": "FAILED", "lines": [f"could not write {CHANGELOG}: {exc.strerror}"]}
        result["outcome"] = "PREPARED"
        result["lines"].append(
            f"next: open a pull request for {CHANGELOG} on that branch; after it merges, run `tag`"
        )
    return result


def tag(args: argparse.Namespace) -> dict[str, Any]:
    """Create the signed tag on the default branch's head and push it."""
    facts = gather(need_work_tree=False)
    root, target, default = facts["root"], facts["target"], facts["default"]
    shown = run_git(["show", f"{target}:{CHANGELOG}"], root)
    changelog = shown.stdout if shown.returncode == 0 else None
    version = args.version
    if version is None:
        version = next(iter(released_versions(changelog or "")), None)
        if version is None:
            raise Blocked(f"{CHANGELOG} on {default} names no released version; pass --version")
    remote = run_git(["ls-remote", "--tags", "origin"], root)
    if remote.returncode != 0:
        raise Blocked(f"could not list origin's tags: {error_text(remote)}")
    remote_tags = [
        line.split("refs/tags/", 1)[1].removesuffix("^{}")
        for line in remote.stdout.splitlines()
        if "refs/tags/" in line
    ]
    latest = latest_version([*facts["local_tags"], *remote_tags])
    reasons = tag_reasons(version, changelog, latest, facts["local_tags"], remote_tags)
    if reasons:
        return {"outcome": "BLOCKED", "lines": [f"blocked: {reason}" for reason in reasons]}

    name = f"v{version}"
    create = ["tag", "--sign", "--message", name, name, target]
    push = ["push", "origin", f"refs/tags/{name}"]
    lines = [f"tag: {name}", f"commit: {target[:12]} (head of {default})"]
    has_workflow = run_git(["cat-file", "-e", f"{target}:.github/workflows/release.yml"], root)
    if has_workflow.returncode != 0:
        lines.append(
            "note: the repo has no .github/workflows/release.yml; the tag publishes nothing"
        )
    if not args.apply:
        lines.extend(f"would run: git {' '.join(command)}" for command in (create, push))
        return {"outcome": "WOULD_TAG", "lines": lines}

    try:
        created = run_git(create, root, timeout=SIGNING_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        message = f"signing prompt not answered within {SIGNING_TIMEOUT_SECONDS}s"
        return {"outcome": "FAILED", "lines": [*lines, f"error: {message}", "nothing was pushed"]}
    if created.returncode != 0:
        return {
            "outcome": "FAILED",
            "lines": [*lines, f"error: {error_text(created)}", "nothing was pushed"],
        }
    pushed = run_git(push, root)
    if pushed.returncode != 0:
        removed = run_git(["tag", "--delete", name], root).returncode == 0
        left = "the local tag was removed" if removed else f"the local tag {name} is still there"
        return {
            "outcome": "FAILED",
            "lines": [*lines, f"error: {error_text(pushed)}", f"nothing was pushed; {left}"],
        }
    lines.append("pushed: origin now has the tag; a tag-triggered workflow starts from it")
    return {"outcome": "TAGGED", "lines": lines}


# --- CLI ------------------------------------------------------------------


def format_report(result: dict[str, Any]) -> str:
    """Render a result as the outcome line and its indented details."""
    return "\n".join([result["outcome"], *(f"  {line}" for line in result["lines"])])


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    steps = parser.add_subparsers(dest="step", required=True)

    prep = steps.add_parser("prepare", help="choose the version and cut the changelog section")
    choice = prep.add_mutually_exclusive_group()
    choice.add_argument("--version", metavar="X.Y.Z", help="release this version")
    choice.add_argument("--bump", choices=LEVELS, help="bump the latest tag by this level")
    prep.add_argument(
        "--date",
        default=datetime.datetime.now().astimezone().date().isoformat(),
        metavar="YYYY-MM-DD",
        help="the release date the section carries (default: today)",
    )
    prep.add_argument("--apply", action="store_true", help=f"write {CHANGELOG}")

    tagger = steps.add_parser("tag", help="tag the default branch's head and push the tag")
    tagger.add_argument(
        "--version",
        metavar="X.Y.Z",
        help=f"tag this version (default: the newest section in {CHANGELOG})",
    )
    tagger.add_argument("--apply", action="store_true", help="create and push the tag")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Run one step and print its report; return the outcome's exit code."""
    args = parse_args(argv)
    try:
        result = prepare(args) if args.step == "prepare" else tag(args)
    except Blocked as reason:
        result = {"outcome": "BLOCKED", "lines": [f"blocked: {reason}"]}
    print(format_report(result))
    return EXIT_CODES[result["outcome"]]


if __name__ == "__main__":
    sys.exit(main())
