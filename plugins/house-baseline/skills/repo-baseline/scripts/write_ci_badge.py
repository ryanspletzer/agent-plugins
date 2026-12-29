#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Add a workflow status badge under the title of one repo's README.md.

The badge is GitHub's own, for one workflow of the repo: ``ci.yml`` when the
repo has it, else its only workflow, else the one named with ``--workflow``.
The auto-close workflow never counts. The owner and repo name come from the
``origin`` remote, and the badge's label from the workflow's ``name:``.

Only a public repo gets a badge, and the profile repo and the community
health repo never do. A README that already shows the badge of one of the
repo's workflows is left alone.

Without ``--apply`` it is a dry run that prints the badge line. Exactly one
outcome is reported: WROTE, WOULD_WRITE, UNCHANGED, SKIPPED, or FAILED.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

# Imported after the path insert so the sibling module resolves.
import check_repo_baseline as checker

TARGET_NAME = "README.md"
PREFERRED_WORKFLOW = "ci.yml"
ORIGIN_RE = re.compile(r"github\.com[:/](?P<owner>[^/]+)/(?P<name>[^/]+?)(?:\.git)?/?$")
WORKFLOW_NAME_RE = re.compile(r"^name:\s*(.+?)\s*(?:#.*)?$", re.MULTILINE)
TITLE_RE = re.compile(r"^# \S")
FENCE_RE = re.compile(r"^(```|~~~)")
BADGE_PREFIX = "[!["


# --- Pure decisions -------------------------------------------------------


def parse_origin(url: str) -> tuple[str, str] | None:
    """Return (owner, name) from a github.com remote URL, or None."""
    match = ORIGIN_RE.search(url.strip())
    return (match["owner"], match["name"]) if match else None


def pick_workflow(workflows: list[str], requested: str | None) -> str | None:
    """Return the workflow file the badge is for, or None when it is unclear."""
    if requested is not None:
        return requested if requested in workflows else None
    if PREFERRED_WORKFLOW in workflows:
        return PREFERRED_WORKFLOW
    return workflows[0] if len(workflows) == 1 else None


def workflow_label(text: str, file_name: str) -> str:
    """Return the workflow's ``name:``, or its file name without the extension."""
    match = WORKFLOW_NAME_RE.search(text)
    label = match.group(1).strip("\"'") if match else ""
    return label or file_name.rsplit(".", 1)[0]


def badge_line(owner: str, name: str, file_name: str, label: str) -> str:
    """Return the Markdown for the badge, linked to the workflow's runs."""
    url = f"https://github.com/{owner}/{name}/actions/workflows/{file_name}"
    return f"[![{label}]({url}/badge.svg)]({url})"


def insert_badge(readme: str, badge: str) -> str | None:
    """Return the README with the badge under its title, or None without a title.

    The title is the first ``# `` heading outside a code fence. The badge joins
    a row of badges already there, and otherwise stands as its own paragraph.
    """
    lines = readme.split("\n")
    fenced = False
    for index, line in enumerate(lines):
        if FENCE_RE.match(line):
            fenced = not fenced
        if fenced or not TITLE_RE.match(line):
            continue
        rest = lines[index + 1 :]
        body = next((i for i, text in enumerate(rest) if text.strip()), len(rest))
        if body < len(rest) and rest[body].startswith(BADGE_PREFIX):
            new_rest = [*rest[:body], badge, *rest[body:]]
        else:
            new_rest = ["", badge, "", *rest[body:]]
        return "\n".join([*lines[: index + 1], *new_rest])
    return None


# --- I/O ------------------------------------------------------------------


def read_origin(repo_dir: Path) -> str | None:
    """Return the ``origin`` remote's URL, or None outside a repo or without one."""
    result = subprocess.run(
        ["git", "remote", "get-url", "origin"],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip() if result.returncode == 0 else None


def read_visibility(owner: str, name: str) -> str:
    """Return the repo's visibility on GitHub; raise GhError when it cannot be read."""
    return checker.run_gh(["api", f"repos/{owner}/{name}", "--jq", ".visibility"]).strip()


def run(args: argparse.Namespace) -> tuple[str, str]:
    """Return (outcome, detail): the badge line, or why nothing was written."""
    repo_dir = Path(args.repo_dir).expanduser()
    origin = read_origin(repo_dir) if repo_dir.is_dir() else None
    if origin is None:
        return "FAILED", f"{repo_dir} is not a git work tree with an origin remote"
    parsed = parse_origin(origin)
    if parsed is None:
        return "SKIPPED", f"origin is not a github.com repo: {origin}"
    owner, name = parsed
    if checker.badge_exempt(owner, name):
        return "SKIPPED", "the profile and community health repos carry no badge"

    workflows_dir = repo_dir / checker.WORKFLOWS_DIR
    found = {f"{checker.WORKFLOWS_DIR}{p.name}" for p in workflows_dir.glob("*") if p.is_file()}
    workflows = checker.badge_workflows(found)
    if not workflows:
        return "SKIPPED", "no workflow to show the status of"
    target = repo_dir / TARGET_NAME
    if not target.is_file():
        return "SKIPPED", f"no {TARGET_NAME}"
    with target.open(encoding="utf-8", newline="") as handle:
        readme = handle.read()
    if checker.has_workflow_badge(readme, owner, name, workflows):
        return "UNCHANGED", ""

    workflow = pick_workflow(workflows, args.workflow)
    if workflow is None:
        listed = ", ".join(workflows)
        if args.workflow is not None:
            return "FAILED", f"no workflow named {args.workflow}; the repo has {listed}"
        return "SKIPPED", f"several workflows ({listed}); pass --workflow FILE"
    try:
        visibility = read_visibility(owner, name)
    except checker.GhError as err:
        return "FAILED", f"could not read the repo's visibility ({checker.describe(err)})"
    if visibility != "public":
        return "SKIPPED", f"the repo is {visibility}; only a public repo gets a badge"

    label = workflow_label((workflows_dir / workflow).read_text(encoding="utf-8"), workflow)
    badge = badge_line(owner, name, workflow, label)
    wanted = insert_badge(readme, badge)
    if wanted is None:
        return "SKIPPED", f"{TARGET_NAME} has no '# ' title to put the badge under"
    if not args.apply:
        return "WOULD_WRITE", badge
    with target.open("w", encoding="utf-8", newline="") as handle:
        handle.write(wanted)
    return "WROTE", badge


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description="Add a workflow status badge under the title of one repo's README.md.",
        epilog="Exit codes: 0 for every outcome but FAILED, which is 1.",
    )
    parser.add_argument(
        "--apply", action="store_true", help="Write the file (default: dry run that prints it)."
    )
    parser.add_argument(
        "--repo-dir",
        default=".",
        metavar="PATH",
        help="The repo's work tree (default: the current directory).",
    )
    parser.add_argument(
        "--workflow",
        metavar="FILE",
        help="The workflow file to show, for a repo with several and no ci.yml.",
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
    if detail:
        print(f"  {detail}")


if __name__ == "__main__":
    main()
