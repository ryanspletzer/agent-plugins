#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Merge GitHub pull requests once they are ready, one at a time.

Resolves the PR (the argument, or the current branch's), checks readiness,
picks the merge method the repository's rules call for, merges (or queues
auto-merge with ``--auto``) via the ``gh`` CLI, verifies the result by
re-reading the PR from GitHub, and syncs the local clone when it is one.
All decisions live in pure functions; ``gh`` and ``git`` calls live in thin
wrappers. Where GitHub's GraphQL API is refused (Claude Code cloud sessions),
the same steps run over the REST API through ``gh api``; queuing auto-merge
has no REST equivalent and is reported BLOCKED there. A draft is BLOCKED
unless ``--ready`` is passed, which marks it ready for review first. Exactly one outcome
is reported: MERGED, QUEUED, WOULD_MERGE, WOULD_QUEUE, BLOCKED, or FAILED.
Several targets are handled strictly in order; a real run stops at the
first BLOCKED or FAILED one and reports the rest as NOT_ATTEMPTED.
"""

from __future__ import annotations

import argparse
import json
import re
import shlex
import subprocess
import sys
import time
from typing import Any

METHOD_PREFERENCE = ["merge", "squash", "rebase"]
REPO_METHOD_FIELDS = {
    "merge": "allow_merge_commit",
    "squash": "allow_squash_merge",
    "rebase": "allow_rebase_merge",
}
LONG_LIVED_BRANCHES = {"main", "master", "develop", "dev"}
FAILED_BUCKETS = {"fail", "cancel"}
PR_FIELDS = (
    "number,title,url,state,isDraft,mergeable,mergeStateStatus,reviewDecision,"
    "baseRefName,headRefName,headRepositoryOwner,isCrossRepository"
)
EXIT_CODES = {
    "MERGED": 0,
    "QUEUED": 0,
    "WOULD_MERGE": 0,
    "WOULD_QUEUE": 0,
    "BLOCKED": 2,
    "FAILED": 1,
    "NOT_ATTEMPTED": 2,
}
STOPPING_OUTCOMES = {"BLOCKED", "FAILED"}
DRAFT_REASON = "pull request is a draft"
UNKNOWN_RETRIES = 3
UNKNOWN_DELAY_SECONDS = 3
# What the proxy of a Claude Code cloud session answers to any GraphQL call.
GRAPHQL_REFUSED = "GraphQL is not available"
REST_NOTE = "GitHub's GraphQL API is refused in this session; used the REST API instead"
REST_POLL_SECONDS = 10
REST_PASS = {"success"}
REST_SKIP = {"neutral", "skipped"}
REST_FAIL = {"failure", "error", "timed_out", "action_required", "startup_failure"}
REST_CANCEL = {"cancelled"}
PULL_URL_RE = re.compile(r"^https?://[^/]+/([^/]+)/([^/]+)/pull/(\d+)")

# Set once gh reports the refusal; every later read and the merge then use REST.
_rest_only = False


class GhError(Exception):
    """A ``gh`` call failed unexpectedly; the message is gh's stderr verbatim."""


# --- I/O wrappers ---------------------------------------------------------


def run_gh(args: list[str]) -> subprocess.CompletedProcess[str]:
    """Run a ``gh`` command and return the completed process."""
    return subprocess.run(["gh", *args], capture_output=True, text=True, check=False)


def run_git(args: list[str]) -> subprocess.CompletedProcess[str]:
    """Run a ``git`` command in the current directory and return the process."""
    return subprocess.run(["git", *args], capture_output=True, text=True, check=False)


def gh_json(args: list[str]) -> Any:
    """Run ``gh`` and parse its stdout as JSON, raising GhError on failure."""
    result = run_gh(args)
    if result.returncode != 0:
        raise GhError(result.stderr.strip() or f"gh {' '.join(args[:2])} failed")
    return json.loads(result.stdout)


def rest_mode() -> bool:
    """Return True once a GraphQL refusal has switched this run to REST."""
    return _rest_only


def note_graphql(result: subprocess.CompletedProcess[str]) -> bool:
    """Switch to REST if this gh call was refused for using GraphQL."""
    global _rest_only  # noqa: PLW0603 - process-wide REST switch
    if result.returncode != 0 and graphql_refused(result.stderr):
        _rest_only = True
    return _rest_only


def origin_repo() -> str:
    """Return OWNER/NAME of the clone's origin remote."""
    result = run_git(["remote", "get-url", "origin"])
    repo = repo_from_remote_url(result.stdout) if result.returncode == 0 else None
    if repo is None:
        raise GhError("cannot tell the repository: no usable origin remote here; pass a PR URL")
    return repo


def rest_locate(target: str) -> tuple[str, int]:
    """Resolve a PR URL, number, or branch (default: current) to (repo, number)."""
    match = PULL_URL_RE.match(target.strip())
    if match:
        return f"{match.group(1)}/{match.group(2)}", int(match.group(3))
    repo = origin_repo()
    if target.strip().isdigit():
        return repo, int(target)
    branch = target.strip() or current_branch()
    if not branch:
        raise GhError("not on a branch and no PR given")
    owner = repo.split("/")[0]
    pulls = gh_json(["api", f"repos/{repo}/pulls?head={owner}:{branch}&state=all&per_page=100"])
    number = pick_branch_pr(pulls)
    if number is None:
        raise GhError(f'no pull requests found for branch "{branch}"')
    return repo, number


def rest_pull(target: str) -> dict[str, Any]:
    """Read a pull request's REST object."""
    repo, number = rest_locate(target)
    return gh_json(["api", f"repos/{repo}/pulls/{number}"])


def rest_read_checks(url: str) -> list[dict[str, Any]]:
    """Read a PR's checks over REST: check runs plus commit statuses."""
    repo, _ = rest_locate(url)
    sha = rest_pull(url)["head"]["sha"]
    runs = run_gh(
        [
            "api",
            "--paginate",
            f"repos/{repo}/commits/{sha}/check-runs?per_page=100",
            *("--jq", ".check_runs[]"),
        ]
    )
    if runs.returncode != 0:
        raise GhError(runs.stderr.strip() or "reading check runs failed")
    status = gh_json(["api", f"repos/{repo}/commits/{sha}/status?per_page=100"])
    return checks_from_rest(parse_json_stream(runs.stdout), status.get("statuses") or [])


def rest_watch_checks(url: str, timeout: int) -> int | None:
    """Poll checks until none is pending or one failed; None on timeout."""
    started = time.monotonic()
    while True:
        checks = rest_read_checks(url)
        if failed_check_names(checks) or not pending_check_names(checks):
            return round(time.monotonic() - started)
        if time.monotonic() - started + REST_POLL_SECONDS > timeout:
            return None
        time.sleep(REST_POLL_SECONDS)


def rest_delete_branch(repo: str, branch: str) -> str | None:
    """Delete the merged head branch on GitHub; return a note, or None if gone."""
    result = run_gh(["api", "--method", "DELETE", f"repos/{repo}/git/refs/heads/{branch}"])
    if result.returncode == 0:
        return f"deleted branch {branch} on GitHub"
    if "Reference does not exist" in result.stderr + result.stdout:
        return None
    detail = result.stderr.strip() or "gh api failed"
    return f"branch {branch} was not deleted on GitHub: {detail}"


def current_branch() -> str | None:
    """Return the current git branch, or None when not on one."""
    result = run_git(["symbolic-ref", "--short", "HEAD"])
    return result.stdout.strip() or None if result.returncode == 0 else None


def default_branch() -> str:
    """Return the default branch of the repo in the current directory."""
    if not rest_mode():
        result = run_gh(["repo", "view", "--json", "defaultBranchRef"])
        if result.returncode == 0:
            return json.loads(result.stdout)["defaultBranchRef"]["name"]
        if not note_graphql(result):
            raise GhError(result.stderr.strip() or "gh repo view failed")
    return gh_json(["api", f"repos/{origin_repo()}"])["default_branch"]


def read_pr(target: str) -> tuple[dict[str, Any] | None, str]:
    """Read a PR; return (pr, stderr). pr is None when gh failed."""
    if not rest_mode():
        args = ["pr", "view"]
        if target:
            args.append(target)
        result = run_gh([*args, "--json", PR_FIELDS])
        if result.returncode == 0:
            return json.loads(result.stdout), ""
        if not note_graphql(result):
            return None, result.stderr.strip()
    try:
        return pr_from_rest(rest_pull(target)), ""
    except GhError as exc:
        return None, str(exc)


def read_pr_settled(url: str) -> dict[str, Any]:
    """Re-read a PR, retrying while GitHub still reports mergeable UNKNOWN."""
    pr, err = read_pr(url)
    if pr is None:
        raise GhError(err or "gh pr view failed")
    for _ in range(UNKNOWN_RETRIES):
        if pr.get("state") != "OPEN" or pr.get("mergeable") != "UNKNOWN":
            break
        time.sleep(UNKNOWN_DELAY_SECONDS)
        pr, err = read_pr(url)
        if pr is None:
            raise GhError(err or "gh pr view failed")
    return pr


def read_checks(url: str) -> list[dict[str, Any]]:
    """Read a PR's checks. gh exits 8 when pending and 1 when none exist."""
    return read_checks_fields(url, "name,bucket")


def read_checks_fields(url: str, fields: str) -> list[dict[str, Any]]:
    """Read the named ``gh pr checks`` fields, or their REST equivalents."""
    if not rest_mode():
        result = run_gh(["pr", "checks", url, "--json", fields])
        try:
            parsed = json.loads(result.stdout)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, list):
            return parsed
        if "no checks reported" in result.stderr:
            return []
        if not note_graphql(result):
            raise GhError(result.stderr.strip() or "gh pr checks failed")
    return rest_read_checks(url)


def watch_checks(url: str, timeout: int) -> int | None:
    """Watch checks to completion; return seconds waited, or None on timeout.

    gh redraws its status table every few seconds, so its output is discarded:
    the caller re-reads the checks afterwards and reports one line instead.
    """
    if rest_mode():
        return rest_watch_checks(url, timeout)
    started = time.monotonic()
    try:
        subprocess.run(
            ["gh", "pr", "checks", url, "--watch", "--fail-fast"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None
    return round(time.monotonic() - started)


def read_repo_settings(repo: str) -> dict[str, Any]:
    """Read a repository's settings object."""
    return gh_json(["api", f"repos/{repo}"])


def mark_ready(repo: str, number: int, url: str) -> None:
    """Mark a draft pull request ready for review; raise GhError if that fails.

    GitHub's own REST API cannot do this. The proxy of a Claude Code cloud
    session adds the ``ccr/ready_for_review`` path for it.
    """
    if not rest_mode():
        result = run_gh(["pr", "ready", url])
        if result.returncode == 0:
            return
        if not note_graphql(result):
            raise GhError(f"marking the pull request ready failed: {error_detail(result)}")
    result = run_gh(build_rest_ready_argv(repo, number)[1:])
    if result.returncode != 0:
        raise GhError(f"marking the pull request ready failed: {error_detail(result)}")


def error_detail(result: subprocess.CompletedProcess[str]) -> str:
    """Return gh's stderr, or a stand-in when it printed none."""
    return result.stderr.strip() or f"gh exited {result.returncode}"


def run_merge(argv: list[str]) -> subprocess.CompletedProcess[str]:
    """Run the prepared merge command (``gh pr merge``, or the REST call)."""
    return run_gh(argv)


def read_merge_state(url: str) -> dict[str, Any]:
    """Re-read the post-merge state of a PR."""
    if not rest_mode():
        fields = "state,mergedAt,mergeCommit,autoMergeRequest"
        result = run_gh(["pr", "view", url, "--json", fields])
        if result.returncode == 0:
            return json.loads(result.stdout)
        if not note_graphql(result):
            raise GhError(result.stderr.strip() or "gh pr view failed")
    return merge_state_from_rest(rest_pull(url))


# --- Pure decisions -------------------------------------------------------


def parse_repo_from_url(url: str) -> str | None:
    """Return OWNER/NAME from a GitHub pull request URL."""
    match = re.match(r"^https?://[^/]+/([^/]+)/([^/]+)/pull/\d+", url.strip())
    return f"{match.group(1)}/{match.group(2)}" if match else None


def graphql_refused(stderr: str) -> bool:
    """Return True when gh's error says the session refuses GraphQL."""
    return GRAPHQL_REFUSED.lower() in stderr.lower()


def repo_from_remote_url(url: str) -> str | None:
    """Return OWNER/NAME from a remote URL: its last two path segments.

    Not tied to github.com, because a cloud session's remote is a local proxy.
    """
    match = re.search(r"[:/]([^/:\s]+)/([^/\s]+?)(?:\.git)?/?$", url.strip())
    return f"{match.group(1)}/{match.group(2)}" if match else None


def pick_branch_pr(pulls: list[dict[str, Any]]) -> int | None:
    """Pick a branch's PR from a REST listing: an open one, else the newest."""
    for pull in pulls:
        if pull.get("state") == "open":
            return pull["number"]
    return pulls[0]["number"] if pulls else None


def pr_from_rest(data: dict[str, Any]) -> dict[str, Any]:
    """Map a REST pull request onto the fields ``gh pr view --json`` gives.

    REST has no review decision; a review requirement that is not met shows up
    only when GitHub refuses the merge.
    """
    head, base = data.get("head") or {}, data.get("base") or {}
    head_repo, base_repo = head.get("repo") or {}, base.get("repo") or {}
    mergeable = {True: "MERGEABLE", False: "CONFLICTING"}.get(data.get("mergeable"), "UNKNOWN")
    return {
        "number": data["number"],
        "title": data["title"],
        "url": data["html_url"],
        "state": "MERGED" if data.get("merged") else str(data.get("state", "")).upper(),
        "isDraft": bool(data.get("draft")),
        "mergeable": mergeable,
        "mergeStateStatus": str(data.get("mergeable_state") or "unknown").upper(),
        "reviewDecision": None,
        "baseRefName": base.get("ref"),
        "headRefName": head.get("ref"),
        "headRefOid": head.get("sha"),
        "headRepository": {"nameWithOwner": head_repo.get("full_name")},
        "headRepositoryOwner": {"login": (head_repo.get("owner") or {}).get("login", "")},
        "isCrossRepository": head_repo.get("full_name") != base_repo.get("full_name"),
    }


def merge_state_from_rest(data: dict[str, Any]) -> dict[str, Any]:
    """Map a REST pull request onto the post-merge fields of ``gh pr view``."""
    merged = bool(data.get("merged"))
    return {
        "state": "MERGED" if merged else str(data.get("state", "")).upper(),
        "mergedAt": data.get("merged_at"),
        "mergeCommit": {"oid": data.get("merge_commit_sha")} if merged else None,
        "autoMergeRequest": data.get("auto_merge"),
    }


def rest_bucket(state: str | None) -> str:
    """Map a check-run conclusion or commit-status state onto gh's buckets."""
    if state in REST_PASS:
        return "pass"
    if state in REST_SKIP:
        return "skipping"
    if state in REST_FAIL:
        return "fail"
    return "cancel" if state in REST_CANCEL else "pending"


def checks_from_rest(
    runs: list[dict[str, Any]], statuses: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Map REST check runs and commit statuses onto ``gh pr checks`` records."""
    checks = []
    for run in runs:
        done = run.get("status") == "completed"
        checks.append(
            {
                "name": run["name"],
                "bucket": rest_bucket(run.get("conclusion")) if done else "pending",
                "link": run.get("html_url") or "",
                "workflow": "",
            }
        )
    checks.extend(
        {
            "name": status["context"],
            "bucket": rest_bucket(status.get("state")),
            "link": status.get("target_url") or "",
            "workflow": "",
        }
        for status in statuses
    )
    return checks


def parse_json_stream(text: str) -> list[Any]:
    """Parse the concatenated JSON values ``gh api --paginate --jq`` prints."""
    decoder = json.JSONDecoder()
    values, index = [], 0
    while True:
        while index < len(text) and text[index].isspace():
            index += 1
        if index >= len(text):
            return values
        value, index = decoder.raw_decode(text, index)
        values.append(value)


def build_rest_ready_argv(repo: str, number: int) -> list[str]:
    """Build the cloud-session proxy call that marks a draft ready for review."""
    return ["gh", "api", "--method", "POST", f"repos/{repo}/pulls/{number}/ccr/ready_for_review"]


def build_rest_merge_argv(repo: str, number: int, method: str, sha: str | None) -> list[str]:
    """Build the REST merge call; ``sha`` makes GitHub refuse a moved head."""
    argv = ["gh", "api", "--method", "PUT", f"repos/{repo}/pulls/{number}/merge"]
    argv += ["-f", f"merge_method={method}"]
    if sha:
        argv += ["-f", f"sha={sha}"]
    return argv


def failed_check_names(checks: list[dict[str, Any]]) -> list[str]:
    """Return the names of failed or cancelled checks."""
    return [c["name"] for c in checks if c.get("bucket") in FAILED_BUCKETS]


def pending_check_names(checks: list[dict[str, Any]]) -> list[str]:
    """Return the names of checks that are still running."""
    return [c["name"] for c in checks if c.get("bucket") == "pending"]


def readiness_reasons(pr: dict[str, Any], checks: list[dict[str, Any]], auto: bool) -> list[str]:
    """Return every reason the PR cannot be merged now; pending checks excluded."""
    reasons: list[str] = []
    if pr.get("state") != "OPEN":
        reasons.append(f"pull request is {pr.get('state')}, not OPEN")
    if pr.get("isDraft"):
        reasons.append(DRAFT_REASON)
    mergeable = pr.get("mergeable")
    if mergeable == "CONFLICTING":
        reasons.append("pull request has merge conflicts")
    elif mergeable == "UNKNOWN" and pr.get("state") == "OPEN":
        reasons.append("GitHub could not determine mergeability (UNKNOWN)")
    if pr.get("mergeStateStatus") == "BEHIND":
        reasons.append("branch is behind its base; not updating it unasked")
    decision = pr.get("reviewDecision")
    if decision == "CHANGES_REQUESTED":
        reasons.append("changes were requested in review")
    elif decision == "REVIEW_REQUIRED" and not auto:
        reasons.append("review is required")
    failed = failed_check_names(checks)
    if failed:
        reasons.append(f"failed checks: {', '.join(failed)}")
    return reasons


def choose_method(
    repo_owner: str, house_owner: str, requested: str, allowed: list[str]
) -> tuple[str | None, str | None]:
    """Pick the merge method; return (method, None) or (None, reason)."""
    if repo_owner.lower() == house_owner.lower():
        if requested in ("squash", "rebase"):
            return None, f"--method {requested} refused: house rule is merge commits only"
        if "merge" not in allowed:
            return None, "merge commits are not allowed by the repo settings"
        return "merge", None
    if requested == "auto":
        for method in METHOD_PREFERENCE:
            if method in allowed:
                return method, None
        return None, "the repo allows no merge method"
    if requested not in allowed:
        return None, (
            f"--method {requested} is not allowed by the repo settings "
            f"(allowed: {', '.join(allowed) or 'none'})"
        )
    return requested, None


def allowed_methods(settings: dict[str, Any]) -> list[str]:
    """Return the merge methods a repo's settings allow, in preference order."""
    return [m for m in METHOD_PREFERENCE if settings.get(REPO_METHOD_FIELDS[m], False)]


def is_long_lived(branch: str) -> bool:
    """Return True for branches that must never be deleted after a merge."""
    return branch in LONG_LIVED_BRANCHES or branch.startswith("release")


def should_delete_branch(pr: dict[str, Any], house_owner: str, keep_branch: bool) -> bool:
    """Decide whether ``gh pr merge`` may delete the head branch."""
    if keep_branch or is_long_lived(pr.get("headRefName", "")):
        return False
    if pr.get("isCrossRepository"):
        owner = (pr.get("headRepositoryOwner") or {}).get("login", "")
        return owner.lower() == house_owner.lower()
    return True


def build_merge_argv(url: str, method: str, auto: bool, delete_branch: bool) -> list[str]:
    """Build the ``gh pr merge`` argv. Never includes ``--admin``."""
    argv = ["gh", "pr", "merge", url, f"--{method}"]
    if auto:
        argv.append("--auto")
    if delete_branch:
        argv.append("--delete-branch")
    return argv


def classify_verification(
    view: dict[str, Any], auto: bool, merge_rc: int, merge_stderr: str
) -> tuple[str, str | None, list[str], str | None]:
    """Return (outcome, short sha, notes, error) from the post-merge PR state."""
    state = view.get("state")
    if state == "MERGED":
        oid = (view.get("mergeCommit") or {}).get("oid")
        notes = []
        if merge_rc != 0 and merge_stderr:
            notes.append(f"gh pr merge exited {merge_rc} after the merge: {merge_stderr}")
        return "MERGED", oid[:7] if oid else None, notes, None
    if auto and state == "OPEN" and view.get("autoMergeRequest"):
        return "QUEUED", None, [], None
    return "FAILED", None, [], merge_stderr or f"post-merge state is {state}"


def remote_repos(remote_text: str) -> set[str]:
    """Parse ``git remote -v`` output into lower-cased owner/name strings."""
    repos: set[str] = set()
    for line in remote_text.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        match = re.search(r"github\.com[:/]([^/\s]+)/([^/\s]+?)(?:\.git)?/?$", parts[1])
        if match:
            repos.add(f"{match.group(1)}/{match.group(2)}".lower())
    return repos


def remotes_match(remote_text: str, repo: str) -> bool:
    """Return True if any remote URL points at OWNER/NAME (case-insensitive)."""
    return repo.lower() in remote_repos(remote_text)


def waiting_on(pr: dict[str, Any], checks: list[dict[str, Any]]) -> list[str]:
    """Describe what GitHub still waits on before a queued PR merges."""
    waits = []
    pending = pending_check_names(checks)
    if pending:
        waits.append(f"pending checks: {', '.join(pending)}")
    if pr.get("reviewDecision") == "REVIEW_REQUIRED":
        waits.append("required review")
    return waits


# --- Local sync -----------------------------------------------------------


def step(ok: bool | None, text: str) -> dict[str, Any]:
    """Build one local-sync record (ok None means informational/skipped)."""
    return {"ok": ok, "text": text}


def git_step(args: list[str], label: str) -> tuple[bool, dict[str, Any]]:
    """Run one git command and record it without raising."""
    result = run_git(args)
    if result.returncode == 0:
        return True, step(True, label)
    detail = result.stderr.strip() or "failed"
    return False, step(False, f"{label}: {detail}")


def branch_worktree(branch: str) -> str | None:
    """Return the path of the worktree that has the branch checked out, or None."""
    listing = run_git(["worktree", "list", "--porcelain"])
    if listing.returncode != 0:
        return None
    path = None
    for line in listing.stdout.splitlines():
        if line.startswith("worktree "):
            path = line.removeprefix("worktree ")
        elif line == f"branch refs/heads/{branch}":
            return path
    return None


def sync_local(repo: str, base: str, head: str) -> list[dict[str, Any]]:
    """Sync the local clone after a merge; never raises, never discards work.

    A branch can be checked out in only one worktree of a clone, so a base
    branch that another worktree holds is not switched to, and a head branch
    that a worktree holds is not deleted; each is reported, not attempted.
    """
    inside = run_git(["rev-parse", "--is-inside-work-tree"])
    remotes = run_git(["remote", "-v"]) if inside.returncode == 0 else None
    if remotes is None or remotes.returncode != 0 or not remotes_match(remotes.stdout, repo):
        return [step(None, f"skipped: not a clone of {repo}")]

    log: list[dict[str, Any]] = []
    on_base = False
    branch = current_branch()
    held = branch_worktree(base) if branch == head and head != base else None
    if held:
        log.append(
            step(
                None,
                f"{base} is checked out in the worktree at {held}: "
                f"left this checkout on {head} and did not pull",
            )
        )
    elif branch == head and head != base:
        ok, record = git_step(["switch", base], f"git switch {base}")
        log.append(record)
        if not ok:
            return log
        on_base = True
    elif branch == base:
        on_base = True
    else:
        shown = branch or "a detached HEAD"
        log.append(
            step(None, f"on {shown}, not the base branch: left the checkout and did not pull")
        )

    if on_base:
        log.append(git_step(["pull", "--ff-only"], "git pull --ff-only")[1])

    if head != base:
        exists = run_git(["show-ref", "--verify", "--quiet", f"refs/heads/{head}"])
        held = branch_worktree(head) if exists.returncode == 0 else None
        if held:
            log.append(
                step(
                    None,
                    f"local branch {head} is checked out in the worktree at {held}: left in place",
                )
            )
        elif exists.returncode == 0:
            ok, record = git_step(["branch", "-d", head], f"git branch -d {head}")
            if not ok:
                record["text"] += " (left in place)"
            log.append(record)
        else:
            log.append(step(None, f"local branch {head} already gone"))

    log.append(git_step(["fetch", "--prune"], "git fetch --prune")[1])
    return log


# --- Orchestration --------------------------------------------------------


def new_result() -> dict[str, Any]:
    """Return an empty result record."""
    return {
        "outcome": None,
        "number": None,
        "title": None,
        "url": None,
        "repo": None,
        "base": None,
        "head": None,
        "method": None,
        "auto": False,
        "merge_commit": None,
        "command": None,
        "blockers": [],
        "notes": [],
        "waiting_on": [],
        "error": None,
        "local": [],
    }


def fill_pr(result: dict[str, Any], pr: dict[str, Any]) -> None:
    """Copy PR identity fields into the result."""
    result.update(
        number=pr["number"],
        title=pr["title"],
        url=pr["url"],
        repo=parse_repo_from_url(pr["url"]),
        base=pr["baseRefName"],
        head=pr["headRefName"],
    )


def blocked(result: dict[str, Any], *reasons: str) -> dict[str, Any]:
    """Mark the result BLOCKED with the given reasons."""
    result["outcome"] = "BLOCKED"
    result["blockers"].extend(reasons)
    return result


def failed(result: dict[str, Any], error: str) -> dict[str, Any]:
    """Mark the result FAILED with gh's error text."""
    result["outcome"] = "FAILED"
    result["error"] = error
    return result


def resolve_pr(args: argparse.Namespace, result: dict[str, Any]) -> dict[str, Any] | None:
    """Resolve the target PR; on a precondition failure, mark BLOCKED and return None."""
    if not args.target:
        branch = current_branch()
        if branch is not None and branch == default_branch():
            blocked(result, "on the default branch and no PR given")
            return None
    pr, err = read_pr(args.target or "")
    if pr is None:
        blocked(result, err or "no pull request found")
        return None
    fill_pr(result, pr)
    if result["repo"] is None:
        blocked(result, f"cannot derive OWNER/NAME from PR URL {pr['url']}")
        return None
    return pr


def evaluate(args: argparse.Namespace, url: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Re-read the PR (settling UNKNOWN) and its checks."""
    return read_pr_settled(url), read_checks(url)


def prepare(args: argparse.Namespace, result: dict[str, Any]) -> dict[str, Any] | None:
    """Run readiness and method decisions; return merge inputs or None if blocked.

    Raises GhError on unexpected gh failures.
    """
    pr = resolve_pr(args, result)
    if pr is None:
        return None
    url, repo = pr["url"], result["repo"]
    pr, checks = evaluate(args, url)
    settings = read_repo_settings(repo)

    reasons = readiness_reasons(pr, checks, args.auto)
    if args.auto and rest_mode():
        reasons.append(
            "auto-merge cannot be queued in this session: "
            "it needs GitHub's GraphQL API, which is refused here"
        )
    if args.auto and not settings.get("allow_auto_merge", False):
        reasons.append("repo does not allow auto-merge; not changing the setting")
    method, method_reason = choose_method(
        repo.split("/")[0], args.owner, args.method, allowed_methods(settings)
    )
    if method_reason:
        reasons.append(method_reason)

    pending = [] if args.auto else pending_check_names(checks)
    if args.ready and pr.get("isDraft"):
        others = [reason for reason in reasons if reason != DRAFT_REASON]
        if others or (pending and args.no_wait):
            result["notes"].append("left as a draft: not marking it ready while otherwise blocked")
        elif args.dry_run:
            reasons = others
            result["notes"].append("draft; a real run would mark it ready for review first")
        else:
            mark_ready(repo, pr["number"], url)
            result["notes"].append("marked ready for review")
            pr, checks = evaluate(args, url)
            reasons = readiness_reasons(pr, checks, args.auto)
            pending = [] if args.auto else pending_check_names(checks)
    if pending:
        listed = ", ".join(pending)
        if args.no_wait:
            reasons.append(f"checks still pending: {listed}")
        elif args.dry_run:
            result["notes"].append(f"checks pending ({listed}); a real run would wait for them")
        elif not reasons:
            waited = watch_checks(url, args.timeout)
            if waited is None:
                reasons.append(f"timed out after {args.timeout}s waiting for checks")
            else:
                result["notes"].append(f"waited {waited}s for checks: {listed}")
                pr, checks = evaluate(args, url)
                reasons = readiness_reasons(pr, checks, args.auto)
                still = pending_check_names(checks)
                if still:
                    reasons.append(f"checks still pending: {', '.join(still)}")
        else:
            result["notes"].append(f"checks pending ({listed}); not waiting while blocked")

    if reasons:
        blocked(result, *reasons)
        return None
    result["method"] = method
    result["auto"] = args.auto
    result["waiting_on"] = waiting_on(pr, checks) if args.auto else []
    return {"pr": pr, "method": method}


def execute(
    args: argparse.Namespace, result: dict[str, Any], pr: dict[str, Any], method: str
) -> None:
    """Merge (or dry-run), verify, and sync the local clone."""
    delete = should_delete_branch(pr, args.owner, args.keep_branch)
    rest = rest_mode()
    if rest:
        argv = build_rest_merge_argv(result["repo"], pr["number"], method, pr.get("headRefOid"))
    else:
        argv = build_merge_argv(pr["url"], method, args.auto, delete)
    result["command"] = shlex.join(argv)
    if args.dry_run:
        result["outcome"] = "WOULD_QUEUE" if args.auto else "WOULD_MERGE"
        return

    merged = run_merge(argv[1:])
    stderr = merged.stderr.strip()
    try:
        view = read_merge_state(pr["url"])
    except GhError as exc:
        raise GhError(
            f"gh pr merge ran (exit {merged.returncode}) but the result could not be "
            f"verified; check the PR before doing anything else. merge stderr: "
            f"{stderr or 'none'}; verify error: {exc}"
        ) from exc
    outcome, sha, notes, error = classify_verification(view, args.auto, merged.returncode, stderr)
    result["outcome"], result["merge_commit"], result["error"] = outcome, sha, error
    result["notes"].extend(notes)
    if outcome == "QUEUED":
        result["notes"].append("local branch left in place until GitHub merges")
    if outcome == "MERGED" and rest and delete:
        head_repo = (pr.get("headRepository") or {}).get("nameWithOwner") or result["repo"]
        note = rest_delete_branch(head_repo, pr["headRefName"])
        if note:
            result["notes"].append(note)
    if outcome == "MERGED" and not args.no_sync:
        result["local"] = sync_local(result["repo"], result["base"], result["head"])


def run(args: argparse.Namespace) -> dict[str, Any]:
    """Run the whole flow and return the result record."""
    result = new_result()
    try:
        prepared = prepare(args, result)
        if prepared is not None:
            execute(args, result, prepared["pr"], prepared["method"])
    except GhError as exc:
        failed(result, str(exc))
    if rest_mode():
        result["notes"].insert(0, REST_NOTE)
    return result


# --- Reporting ------------------------------------------------------------


def format_report(result: dict[str, Any]) -> str:
    """Render the human-readable report."""
    lines = []
    if result["number"] is not None:
        lines.append(f"#{result['number']}  {result['title']}")
        lines.append(f"  {result['url']}")
    outcome = result["outcome"]
    line = f"  {outcome}"
    if result["method"]:
        line += f" ({result['method']}{', auto' if result['auto'] else ''})"
    if result["merge_commit"]:
        line += f" {result['merge_commit']}"
    lines.append(line)
    if outcome == "QUEUED":
        lines.append("  queued for auto-merge, NOT yet merged")
        waits = result["waiting_on"] or ["GitHub's merge requirements"]
        lines.extend(f"  waiting on: {wait}" for wait in waits)
    lines.extend(f"  blocked: {reason}" for reason in result["blockers"])
    lines.extend(f"  note: {note}" for note in result["notes"])
    if result["command"] and outcome in ("WOULD_MERGE", "WOULD_QUEUE"):
        lines.append(f"  would run: {result['command']}")
    if result["error"]:
        lines.append(f"  error: {result['error']}")
    if result["local"]:
        lines.append("  local clone:")
        for entry in result["local"]:
            mark = {True: "ok", False: "FAILED", None: "--"}[entry["ok"]]
            lines.append(f"    [{mark}] {entry['text']}")
    return "\n".join(lines)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description="Merge GitHub pull requests once they are ready, one at a time.",
        epilog="Exit codes: 1 if any PR FAILED, else 2 if any BLOCKED or not attempted, else 0.",
    )
    parser.add_argument(
        "targets",
        nargs="*",
        metavar="target",
        help=(
            "PR number, URL, or branch (default: the current branch's PR). Several may be "
            "given: they are merged one at a time, in order, and the run stops at the first "
            "that is BLOCKED or FAILED."
        ),
    )
    parser.add_argument(
        "--auto",
        action="store_true",
        help="Queue GitHub auto-merge instead of waiting for checks and reviews.",
    )
    parser.add_argument(
        "--ready",
        action="store_true",
        help=(
            "Mark a draft ready for review before merging, when nothing else blocks it. "
            "Without this a draft is BLOCKED."
        ),
    )
    parser.add_argument(
        "--method",
        choices=["auto", *METHOD_PREFERENCE],
        default="auto",
        help=(
            "Merge method. 'auto' (default) uses merge in your own repos and the first "
            "allowed of merge, squash, rebase elsewhere."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report the decision and the exact gh command without merging.",
    )
    parser.add_argument(
        "--no-wait",
        action="store_true",
        help="Do not wait for pending checks; report them as a blocker.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=1800,
        metavar="SECONDS",
        help="Longest to wait for pending checks (default: 1800).",
    )
    parser.add_argument(
        "--keep-branch",
        action="store_true",
        help="Do not delete the head branch after merging.",
    )
    parser.add_argument(
        "--no-sync",
        action="store_true",
        help="Skip syncing the local clone after a merge.",
    )
    parser.add_argument(
        "--owner",
        default="ryanspletzer",
        help="House owner whose repos always get merge commits (default: ryanspletzer).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit one JSON object instead of a human-readable report.",
    )
    return parser.parse_args(argv)


def unique_targets(targets: list[str]) -> list[str]:
    """Drop repeated targets, keeping the first occurrence and the given order."""
    return list(dict.fromkeys(targets))


def overall_exit_code(outcomes: list[str]) -> int:
    """Exit 1 if any PR FAILED, else 2 if any was BLOCKED or not attempted, else 0."""
    codes = {EXIT_CODES[outcome] for outcome in outcomes}
    if 1 in codes:
        return 1
    return 2 if 2 in codes else 0


def run_all(
    args: argparse.Namespace,
    runner: Any = None,
) -> list[dict[str, Any]]:
    """Run each target in order, one full merge at a time.

    A real run stops at the first BLOCKED or FAILED pull request and records
    the rest as NOT_ATTEMPTED. A dry run changes nothing, so it evaluates
    every target. Each target is re-read from GitHub when its turn comes, so
    it sees the effect of the merges before it.
    """
    runner = runner or run
    results: list[dict[str, Any]] = []
    stopped = False
    for target in unique_targets(args.targets) or [""]:
        if stopped:
            skipped = new_result()
            skipped["outcome"] = "NOT_ATTEMPTED"
            skipped["notes"].append(
                f"{target}: not attempted because an earlier PR stopped the run"
            )
            results.append(skipped)
            continue
        result = runner(argparse.Namespace(**{**vars(args), "target": target}))
        results.append(result)
        if not args.dry_run and result["outcome"] in STOPPING_OUTCOMES:
            stopped = True
    return results


def format_summary(results: list[dict[str, Any]]) -> str:
    """One line counting the outcomes of a multi-target run."""
    counts: dict[str, int] = {}
    for result in results:
        counts[result["outcome"]] = counts.get(result["outcome"], 0) + 1
    parts = ", ".join(f"{name}: {count}" for name, count in counts.items())
    return f"{len(results)} pull requests. {parts}"


def main() -> None:
    """Entry point: merge the named PRs one at a time and report."""
    args = parse_args()
    results = run_all(args)
    if args.json:
        print(json.dumps(results[0] if len(results) == 1 else results, indent=2))
    else:
        print("\n\n".join(format_report(result) for result in results))
        if len(results) > 1:
            print("\n" + format_summary(results))
    sys.exit(overall_exit_code([result["outcome"] for result in results]))


if __name__ == "__main__":
    main()
