#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Write a .gitmessage commit template adapted to one repo.

The template is ``assets/gitmessage``. Two things are adapted from the repo's
own history, the subjects of the non-merge commits reachable from HEAD: the
``Scope:`` line names the scopes used most, and a commit type used outside the
house list gets a ``Types this repo adds:`` line. ``--scope`` and ``--type``
replace what the history says, for a repo whose written conventions differ
from its past, and ``--more`` adds a pointer to where those are written.

Without ``--apply`` it is a dry run that prints the template. An existing
.gitmessage that differs is kept unless ``--refresh`` is given. Exactly one
outcome is reported: WROTE, WOULD_WRITE, UNCHANGED, KEPT, or FAILED.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

ASSET = Path(__file__).resolve().parent.parent / "assets" / "gitmessage"
TARGET_NAME = ".gitmessage"
HOUSE_TYPES = [
    "feat",
    "fix",
    "docs",
    "chore",
    "ci",
    "test",
    "refactor",
    "perf",
    "style",
    "build",
    "revert",
]
MAX_SCOPES = 5
EXTRA_TYPE_MIN_USES = 3
SUBJECT_RE = re.compile(r"^(?P<type>[a-z]+)(?:\((?P<scope>[^)]+)\))?!?: \S")
TYPES_PREFIX = "# Types:"
SCOPE_PREFIX = "# Scope:"


# --- Pure decisions -------------------------------------------------------


def survey(subjects: list[str]) -> tuple[list[str], list[str]]:
    """Return (scopes, extra types) found in commit subjects, most used first.

    A scope spelled several ways counts once, under its most used spelling.
    A type outside the house list counts only when used often enough to be a
    convention rather than a slip.
    """
    types: Counter[str] = Counter()
    spellings: dict[str, Counter[str]] = {}
    for subject in subjects:
        match = SUBJECT_RE.match(subject)
        if not match:
            continue
        types[match["type"]] += 1
        for raw in (match["scope"] or "").split(","):
            scope = raw.strip()
            if scope and " " not in scope:
                spellings.setdefault(scope.lower(), Counter())[scope] += 1
    extra = sorted(
        (
            name
            for name, uses in types.items()
            if name not in HOUSE_TYPES and uses >= EXTRA_TYPE_MIN_USES
        ),
        key=lambda name: (-types[name], name),
    )
    ranked = sorted(spellings.items(), key=lambda item: (-sum(item[1].values()), item[0]))
    scopes = [
        sorted(counter.items(), key=lambda item: (-item[1], item[0]))[0][0] for _, counter in ranked
    ]
    return scopes[:MAX_SCOPES], extra


def render(
    template: str, scopes: list[str], extra: list[str], surveyed: bool, more: str | None
) -> str:
    """Return the template with its scope line, and any added lines, for one repo.

    With no scopes the template's own example line stays.
    """
    listed = ", ".join(f"({scope})" for scope in scopes)
    lead = "most used here:" if surveyed else "for example"
    separator = ";" if surveyed else ","
    lines = []
    for line in template.splitlines():
        if line.startswith(SCOPE_PREFIX):
            scoped = f"{SCOPE_PREFIX} optional area{separator} {lead} {listed}"
            lines.append(scoped if scopes else line)
            if more:
                lines.append(f"# Which type and scope fits which change: {more}")
            continue
        lines.append(line)
        if line.startswith(TYPES_PREFIX) and extra:
            lines.append(f"# Types this repo adds: {' '.join(extra)}")
    return "\n".join(lines) + "\n"


def decide(existing: str | None, wanted: str, apply: bool, refresh: bool) -> str:
    """Return the outcome for a repo, given its current .gitmessage if any."""
    if existing == wanted:
        return "UNCHANGED"
    if existing is not None and not refresh:
        return "KEPT"
    return "WROTE" if apply else "WOULD_WRITE"


# --- I/O ------------------------------------------------------------------


def read_subjects(repo_dir: Path) -> list[str] | None:
    """Return the subjects of the non-merge commits on HEAD, or None outside a repo.

    A repo with no commits yet has no subjects.
    """
    inside = subprocess.run(
        ["git", "rev-parse", "--is-inside-work-tree"],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    if inside.returncode != 0:
        return None
    log = subprocess.run(
        ["git", "log", "HEAD", "--no-merges", "--format=%s"],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    return log.stdout.splitlines() if log.returncode == 0 else []


def run(args: argparse.Namespace) -> tuple[str, str]:
    """Return (outcome, detail): the template text, or why the run failed."""
    repo_dir = Path(args.repo_dir).expanduser()
    subjects = read_subjects(repo_dir) if repo_dir.is_dir() else None
    if subjects is None:
        return "FAILED", f"{repo_dir} is not inside a git work tree"
    scopes, extra = survey(subjects)
    wanted = render(
        ASSET.read_text(encoding="utf-8"),
        args.scope or scopes,
        args.type or extra,
        surveyed=not args.scope,
        more=args.more,
    )
    target = repo_dir / TARGET_NAME
    existing = target.read_text(encoding="utf-8") if target.is_file() else None
    outcome = decide(existing, wanted, args.apply, args.refresh)
    if outcome == "WROTE":
        target.write_text(wanted, encoding="utf-8")
    return outcome, wanted


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description="Write a .gitmessage commit template adapted to one repo.",
        epilog="Exit codes: 0 for every outcome but FAILED, which is 1.",
    )
    parser.add_argument(
        "--apply", action="store_true", help="Write the file (default: dry run that prints it)."
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Replace an existing .gitmessage that differs (default: keep it).",
    )
    parser.add_argument(
        "--repo-dir",
        default=".",
        metavar="PATH",
        help="The repo's work tree (default: the current directory).",
    )
    parser.add_argument(
        "--scope",
        action="append",
        default=[],
        metavar="NAME",
        help="A scope to list instead of the ones found in history. Repeatable.",
    )
    parser.add_argument(
        "--type",
        action="append",
        default=[],
        metavar="NAME",
        help="A commit type the repo adds, instead of the ones found in history. Repeatable.",
    )
    parser.add_argument(
        "--more",
        metavar="PATH",
        help="Repo-relative path of the file that says which type and scope fits which change.",
    )
    return parser.parse_args(argv)


def main() -> None:
    """Entry point: run once and report."""
    args = parse_args()
    outcome, detail = run(args)
    print(f"{outcome} {TARGET_NAME}")
    if outcome == "FAILED":
        print(f"  error: {detail}")
        sys.exit(1)
    if outcome == "KEPT":
        print("  the existing file differs; pass --refresh to replace it")
    if outcome in ("WOULD_WRITE", "KEPT"):
        print("".join(f"  | {line}\n" for line in detail.splitlines()), end="")


if __name__ == "__main__":
    main()
