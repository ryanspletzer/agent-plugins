#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Report a pull request's checks and, for each failed one, where it failed.

Resolves the PR (the argument, or the current branch's), reads its checks, and
for every failed GitHub Actions job fetches the log of the failed steps: the
step names, the lines GitHub marked as errors, and the log lines leading up
to them. It reads only; nothing is re-run, pushed, or changed. Exactly one
outcome is reported: PASSING, FAILING, PENDING, NO_CHECKS, or BLOCKED.

The PR lookup and the ``gh`` wrappers come from the sibling merge-pr script.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

MERGE_PR_SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "merge-pr" / "scripts"
sys.path.insert(0, str(MERGE_PR_SCRIPTS_DIR))

import merge_pr  # noqa: E402

CHECK_FIELDS = "name,bucket,link,workflow"
JOB_LINK_RE = re.compile(r"/actions/runs/(\d+)/job/(\d+)")
TIMESTAMP_RE = re.compile(r"^\ufeff?\d{4}-\d{2}-\d{2}T[\d:.]+Z ?")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
ERROR_MARK = "##[error]"
# What gh prints for a line it cannot place in a step.
UNKNOWN_STEP = "UNKNOWN STEP"
NOISE_MARKS = ("##[group]", "##[endgroup]", "##[debug]")
DEFAULT_TAIL_LINES = 30
MAX_ERROR_LINES = 20
EXIT_BLOCKED = 2


# --- Pure decisions -------------------------------------------------------


def job_ids(link: str) -> tuple[str, str] | None:
    """Return (run id, job id) from a GitHub Actions job link, or None."""
    match = JOB_LINK_RE.search(link or "")
    return (match.group(1), match.group(2)) if match else None


def classify(checks: list[dict[str, Any]]) -> str:
    """Return the outcome for a PR's checks; a failure outranks pending."""
    if not checks:
        return "NO_CHECKS"
    if merge_pr.failed_check_names(checks):
        return "FAILING"
    if merge_pr.pending_check_names(checks):
        return "PENDING"
    return "PASSING"


def clean_line(text: str) -> str:
    """Strip the timestamp and colour codes from one log line."""
    return ANSI_RE.sub("", TIMESTAMP_RE.sub("", text)).rstrip()


def parse_failed_log(text: str, tail_lines: int) -> dict[str, Any]:
    """Digest ``gh run view --log-failed`` output for one job.

    Each line is ``job<TAB>step<TAB>timestamp message``. Returns the failed
    step names in order, the messages GitHub marked as errors, and the log
    lines leading up to the last of those errors. When gh cannot tell the
    steps apart it returns the whole job log, so what follows the last error
    is the runner's cleanup, not the failure; with no error line at all, the
    end of the log is the best there is.
    """
    steps: list[str] = []
    errors: list[str] = []
    lines: list[str] = []
    end = None
    for raw in text.splitlines():
        parts = raw.split("\t", 2)
        step, message = (parts[1], parts[2]) if len(parts) == 3 else ("", raw)
        message = clean_line(message)
        if step and step != UNKNOWN_STEP and step not in steps:
            steps.append(step)
        if not message or message.startswith(NOISE_MARKS):
            continue
        if message.startswith(ERROR_MARK):
            message = message[len(ERROR_MARK) :].strip()
            if message not in errors:
                errors.append(message)
            message = f"error: {message}"
            end = len(lines) + 1
        lines.append(message)
    return {
        "steps": steps,
        "errors": errors[:MAX_ERROR_LINES],
        "tail": lines[:end][-tail_lines:] if tail_lines > 0 else [],
    }


def summarize(checks: list[dict[str, Any]]) -> dict[str, list[str]]:
    """Group check names by bucket, in the order GitHub listed them."""
    groups: dict[str, list[str]] = {}
    for check in checks:
        groups.setdefault(check.get("bucket") or "unknown", []).append(check["name"])
    return groups


# --- Gathering ------------------------------------------------------------


def read_checks(url: str) -> list[dict[str, Any]]:
    """Read a PR's checks. gh exits 8 when pending and 1 when none exist."""
    result = merge_pr.run_gh(["pr", "checks", url, "--json", CHECK_FIELDS])
    try:
        parsed = json.loads(result.stdout)
    except json.JSONDecodeError:
        parsed = None
    if isinstance(parsed, list):
        return parsed
    if "no checks reported" in result.stderr:
        return []
    raise merge_pr.GhError(result.stderr.strip() or "gh pr checks failed")


def read_failure(check: dict[str, Any], repo: str, tail_lines: int) -> dict[str, Any]:
    """Return the failure record of one failed check."""
    record: dict[str, Any] = {
        "name": check["name"],
        "workflow": check.get("workflow") or None,
        "bucket": check.get("bucket"),
        "link": check.get("link") or None,
        "steps": [],
        "errors": [],
        "tail": [],
        "note": None,
    }
    ids = job_ids(record["link"] or "")
    if ids is None:
        record["note"] = "not a GitHub Actions job; open the link for details"
        return record
    run_id, job_id = ids
    log = merge_pr.run_gh(["run", "view", run_id, "--repo", repo, "--job", job_id, "--log-failed"])
    if log.returncode != 0:
        record["note"] = f"the log could not be read: {log.stderr.strip() or 'gh run view failed'}"
        return record
    record.update(parse_failed_log(log.stdout, tail_lines))
    if not record["steps"] and not record["tail"]:
        record["note"] = "the job has no failed step log (cancelled, or it never started)"
    return record


# --- Orchestration --------------------------------------------------------


def new_result() -> dict[str, Any]:
    """Return an empty result record."""
    return {
        "outcome": None,
        "number": None,
        "title": None,
        "url": None,
        "repo": None,
        "head": None,
        "checks": {},
        "failures": [],
        "notes": [],
        "blockers": [],
    }


def run(args: argparse.Namespace) -> dict[str, Any]:
    """Read the PR, its checks, and the failed logs; return the result."""
    result = new_result()
    try:
        if not args.target:
            branch = merge_pr.current_branch()
            if branch is not None and branch == merge_pr.default_branch():
                return merge_pr.blocked(result, "on the default branch and no PR given")
        pr, err = merge_pr.read_pr(args.target or "")
        if pr is None:
            return merge_pr.blocked(result, err or "no pull request found")
        repo = merge_pr.parse_repo_from_url(pr["url"])
        result.update(
            number=pr["number"], title=pr["title"], url=pr["url"], repo=repo, head=pr["headRefName"]
        )
        if repo is None:
            return merge_pr.blocked(result, f"cannot derive OWNER/NAME from PR URL {pr['url']}")
        if pr.get("state") != "OPEN":
            result["notes"].append(f"the pull request is {pr.get('state')}, not OPEN")

        checks = read_checks(pr["url"])
        pending = merge_pr.pending_check_names(checks)
        if args.wait and pending:
            waited = merge_pr.watch_checks(pr["url"], args.timeout)
            if waited is None:
                result["notes"].append(f"timed out after {args.timeout}s waiting for checks")
            else:
                result["notes"].append(f"waited {waited}s for checks: {', '.join(pending)}")
            checks = read_checks(pr["url"])

        result["checks"] = summarize(checks)
        result["outcome"] = classify(checks)
        failed = [c for c in checks if c.get("bucket") in merge_pr.FAILED_BUCKETS]
        result["failures"] = [read_failure(check, repo, args.tail) for check in failed]
    except merge_pr.GhError as exc:
        return merge_pr.blocked(result, str(exc))
    return result


# --- Reporting ------------------------------------------------------------


def format_report(result: dict[str, Any]) -> str:
    """Render the human-readable report."""
    lines = []
    if result["number"] is not None:
        lines.append(f"#{result['number']}  {result['title']}")
        lines.append(f"  {result['url']}")
    lines.append(f"  {result['outcome']}")
    lines.extend(f"  blocked: {reason}" for reason in result["blockers"])
    lines.extend(f"  note: {note}" for note in result["notes"])
    for bucket, names in result["checks"].items():
        lines.append(f"  {bucket}: {', '.join(names)}")
    for failure in result["failures"]:
        title = failure["name"]
        if failure["workflow"]:
            title = f"{failure['workflow']} / {title}"
        lines.append("")
        lines.append(f"  {failure['bucket']}: {title}")
        if failure["link"]:
            lines.append(f"    {failure['link']}")
        if failure["note"]:
            lines.append(f"    note: {failure['note']}")
        if failure["steps"]:
            lines.append(f"    failed step: {'; '.join(failure['steps'])}")
        lines.extend(f"    error: {error}" for error in failure["errors"])
        if failure["tail"]:
            lines.append("    log:")
            lines.extend(f"      {line}" for line in failure["tail"])
    return "\n".join(lines)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description="Report a pull request's checks and where each failed one failed.",
        epilog="Exit codes: 0 when the checks were read, whatever their state; 2 BLOCKED.",
    )
    parser.add_argument(
        "target",
        nargs="?",
        default="",
        help="PR number, URL, or branch (default: the current branch's PR).",
    )
    parser.add_argument(
        "--wait",
        action="store_true",
        help="Wait for pending checks to finish before reporting.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=1800,
        metavar="SECONDS",
        help="Longest to wait with --wait (default: 1800).",
    )
    parser.add_argument(
        "--tail",
        type=int,
        default=DEFAULT_TAIL_LINES,
        metavar="LINES",
        help=f"Log lines to show per failed job (default: {DEFAULT_TAIL_LINES}; 0 for none).",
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
    sys.exit(EXIT_BLOCKED if result["outcome"] == "BLOCKED" else 0)


if __name__ == "__main__":
    main()
