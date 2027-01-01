#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Deterministically triage open Dependabot pull requests for mergeability.

Queries the GitHub GraphQL API (via the `gh` CLI) for every open Dependabot
PR across an owner's repositories (or the REST API, in a session that
refuses GraphQL), classifies each PR's mergeability using a
pure, precedence-ordered rule set, and prints a human-readable or JSON
report. This script is read-only: it never merges, approves, or otherwise
mutates anything on GitHub.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))

import gh_rest

SEARCH_QUERY = """
query($searchQuery: String!, $first: Int!, $after: String) {
  search(query: $searchQuery, type: ISSUE, first: $first, after: $after) {
    pageInfo {
      hasNextPage
      endCursor
    }
    nodes {
      ... on PullRequest {
        number
        title
        body
        url
        isDraft
        createdAt
        headRefName
        baseRefName
        repository {
          nameWithOwner
        }
        mergeable
        mergeStateStatus
        reviewDecision
        commits(last: 1) {
          nodes {
            commit {
              statusCheckRollup {
                state
                contexts(first: 100) {
                  nodes {
                    __typename
                    ... on CheckRun {
                      name
                      conclusion
                    }
                    ... on StatusContext {
                      context
                      state
                    }
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}
"""

PR_QUERY = """
query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      number
      title
      body
      url
      isDraft
      createdAt
      headRefName
      baseRefName
      repository {
        nameWithOwner
      }
      mergeable
      mergeStateStatus
      reviewDecision
      commits(last: 1) {
        nodes {
          commit {
            statusCheckRollup {
              state
              contexts(first: 100) {
                nodes {
                  __typename
                  ... on CheckRun {
                    name
                    conclusion
                  }
                  ... on StatusContext {
                    context
                    state
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}
"""

FAILING_CHECK_RUN_CONCLUSIONS = {
    "FAILURE",
    "TIMED_OUT",
    "CANCELLED",
    "ACTION_REQUIRED",
    "STARTUP_FAILURE",
}
FAILING_STATUS_CONTEXT_STATES = {"FAILURE", "ERROR"}
FAILING_ROLLUP_STATES = {"FAILURE", "ERROR"}
PENDING_ROLLUP_STATES = {"PENDING", "EXPECTED"}

# Verdicts in first-match-wins precedence order.
VERDICT_PRECEDENCE = [
    "DRAFT",
    "CONFLICTS",
    "CHECKS_FAILING",
    "CHECKS_PENDING",
    "CHANGES_REQUESTED",
    "NEEDS_APPROVAL",
    "BEHIND_BASE",
    "UNKNOWN",
    "COOLING_DOWN",
    "READY",
]

MAX_UNKNOWN_RETRY_ROUNDS = 3
UNKNOWN_RETRY_DELAY_SECONDS = 3

DEFAULT_COOLDOWN_DAYS = 3
GITHUB_ACTIONS_BRANCH_PREFIX = "dependabot/github_actions/"
# Anchored to the start of a line: Dependabot writes its own update lines
# there, while quoted release notes and changelogs sit inside HTML tags.
UPDATE_PATTERN = re.compile(
    r"^(?:Updates|Bumps) (?:`|\[)([\w.-]+/[\w./-]+?)(?:`|\]\([^)]*\)) "
    r"from (\S+) to (\S+)",
    re.MULTILINE,
)
SHA_PATTERN = re.compile(r"[0-9a-fA-F]{7,40}")
FULL_SHA_LENGTH = 40
# What a tag may hold to go into a git refspec, where `:` and `*` have a meaning.
GIT_TAG_PATTERN = re.compile(r"[\w.+/-]+")
GIT_TIMEOUT_SECONDS = 60


class GraphQLRefusedError(Exception):
    """The session refuses GitHub's GraphQL API; the caller falls back to REST."""


# Set once gh reports the refusal; later reads then go straight to REST.
_rest_only = False


def run_gh_graphql(extra_args: list[str]) -> dict[str, Any]:
    """Run `gh api graphql` with the given extra args and return parsed JSON.

    Raises `GraphQLRefusedError` in a session that refuses GraphQL.
    """
    global _rest_only  # noqa: PLW0603 - process-wide REST switch
    if _rest_only:
        raise GraphQLRefusedError
    command = ["gh", "api", "graphql", *extra_args]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        if gh_rest.graphql_refused(result.stderr):
            _rest_only = True
            raise GraphQLRefusedError
        print(result.stderr, file=sys.stderr, end="")
        sys.exit(1)
    return json.loads(result.stdout)


class GhLookupError(Exception):
    """A `gh api` REST call failed for a reason other than "not found"."""


def run_gh_rest(path: str, jq: str | None = None) -> dict[str, Any] | None:
    """Run `gh api <path>`; return parsed JSON, or None when not found.

    `jq` reshapes the response first, for an endpoint that returns a list.

    Unlike `run_gh_graphql` this never exits the script: a 404 (no such
    release or tag) is an expected outcome and simply means "not found".
    Any other failure (rate limit, network, bad output) raises
    `GhLookupError`, so a caller cannot mistake it for "not found".
    """
    result = subprocess.run(
        ["gh", "api", path, *(["--jq", jq] if jq else [])],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        if "HTTP 404" in result.stderr:
            return None
        raise GhLookupError(result.stderr.strip() or f"gh api {path} failed")
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise GhLookupError(f"gh api {path} returned invalid JSON") from error
    if not isinstance(data, dict):
        raise GhLookupError(f"gh api {path} returned an unexpected shape")
    return data


def parse_updates(body: str | None) -> list[tuple[str, str]]:
    """Return de-duplicated (repo, version) pairs bumped to, from a PR body.

    The repo is the first two path segments of the action name, so
    `github/codeql-action/init` yields `github/codeql-action`.
    """
    updates: list[tuple[str, str]] = []
    for name, _old, new in UPDATE_PATTERN.findall(body or ""):
        repo = "/".join(name.split("/")[:2])
        version = new.rstrip(".,;:")
        if (repo, version) not in updates:
            updates.append((repo, version))
    return updates


def _parse_timestamp(value: str) -> datetime:
    """Parse a GitHub ISO-8601 timestamp into an aware datetime."""
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _commit_date(repo: str, ref: str) -> datetime | None:
    """Return the committer date of a commit/tag, or None if unavailable."""
    data = run_gh_rest(f"repos/{repo}/commits/{ref}")
    if data is None:
        return None
    try:
        return _parse_timestamp(data["commit"]["committer"]["date"])
    except (KeyError, TypeError, ValueError):
        return None


class ReleaseDate(NamedTuple):
    """When a version was released, and where that date was read."""

    date: datetime
    source: str  # "github-api", "git-tag", or "git-commit"


def run_git(git_dir: str, args: list[str]) -> str | None:
    """Run git anonymously against `git_dir`; return stdout, or None on any failure."""
    command = ["git", f"--git-dir={git_dir}", "-c", "credential.helper=", *args]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=False,
            timeout=GIT_TIMEOUT_SECONDS,
            # Never ask for credentials: a repo that needs them is simply not found.
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": ""},
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def git_date(url: str, ref: str) -> datetime | None:
    """Return the later of a remote ref's tagger and committer dates, or None.

    Fetches only that ref, one commit deep and without its files, into a
    temporary repository. A lightweight tag or a commit has no tagger date.
    """
    target = "refs/cooldown/target"
    with tempfile.TemporaryDirectory() as git_dir:
        if run_git(git_dir, ["init", "--quiet", "--bare"]) is None:
            return None
        fetch = ["fetch", "--quiet", "--depth=1", "--filter=tree:0", "--no-tags"]
        if run_git(git_dir, [*fetch, url, f"{ref}:{target}"]) is None:
            return None
        committed = run_git(
            git_dir, ["log", "-1", "--no-show-signature", "--format=%cI", f"{target}^{{commit}}"]
        )
        tagged = run_git(git_dir, ["for-each-ref", "--format=%(taggerdate:iso-strict)", target])
    # An empty tagger date is a lightweight tag; None is a failed read.
    if not committed or tagged is None:
        return None
    try:
        dates = [_parse_timestamp(value) for value in (committed, tagged) if value]
        return max(dates).astimezone(UTC)
    except ValueError:
        return None


def _git_tag_date(repo: str, tag: str) -> datetime | None:
    """Return a tag's date read over anonymous git, or None."""
    if not GIT_TAG_PATTERN.fullmatch(tag):
        return None
    return git_date(f"https://github.com/{repo}", f"refs/tags/{tag}")


@functools.cache
def release_date(repo: str, version: str) -> ReleaseDate | None:
    """Return the latest known release/commit date for a version, or None.

    Uses the later of the release publication date and the tagged commit's
    committer date: publication can lag the commit, and commit dates can be
    backdated, so the later one is the conservative choice. A hex SHA
    "version" uses its commit date only.

    Where the API call fails, as it does in a cloud session for a repo not
    attached to it, the tag's own dates are read over anonymous git instead.
    None means the age could not be established, either because nothing
    was found or because both lookups failed; callers fail closed on it.
    """
    if SHA_PATTERN.fullmatch(version):
        return _sha_date(repo, version)

    bare = version.removeprefix("v")
    for tag in (f"v{bare}", bare):
        dates: list[ReleaseDate] = []
        try:
            release = run_gh_rest(f"repos/{repo}/releases/tags/{tag}")
            if release is not None and release.get("published_at"):
                with contextlib.suppress(ValueError):
                    published = _parse_timestamp(release["published_at"])
                    dates.append(ReleaseDate(published, "github-api"))
            commit_date = _commit_date(repo, tag)
            if commit_date is not None:
                dates.append(ReleaseDate(commit_date, "github-api"))
        except GhLookupError:
            tag_date = _git_tag_date(repo, tag)
            if tag_date is not None:
                dates.append(ReleaseDate(tag_date, "git-tag"))
            elif dates:
                # Published, but the tag could not be read either way.
                return None
        if dates:
            return max(dates, key=lambda found: found.date)
    return None


def _sha_date(repo: str, sha: str) -> ReleaseDate | None:
    """Return a commit's date, over git where the API call fails."""
    try:
        date, source = _commit_date(repo, sha), "github-api"
    except GhLookupError:
        # A remote serves a commit only by its full SHA.
        if len(sha) != FULL_SHA_LENGTH:
            return None
        date, source = git_date(f"https://github.com/{repo}", sha), "git-commit"
    return ReleaseDate(date, source) if date is not None else None


def cooldown_applies(pr: dict[str, Any], cooldown_days: int) -> bool:
    """Return whether the release-age gate covers a PR."""
    return cooldown_days > 0 and pr["headRefName"].startswith(GITHUB_ACTIONS_BRANCH_PREFIX)


def git_dated_updates(pr: dict[str, Any], cooldown_days: int) -> list[dict[str, Any]]:
    """Return the gated updates whose release date was read from git, not the API."""
    if not cooldown_applies(pr, cooldown_days):
        return []
    dated = [(*update, release_date(*update)) for update in parse_updates(pr.get("body"))]
    return [
        {
            "dependency": repo,
            "version": version,
            "released_at": released.date.isoformat(),
            "source": released.source,
        }
        for repo, version, released in dated
        if released is not None and released.source != "github-api"
    ]


def cooldown_blockers(
    pr: dict[str, Any],
    cooldown_days: int,
    now: datetime,
) -> list[dict[str, Any]]:
    """Return blockers for a GitHub Actions PR bumping too-new versions.

    Fails closed: no parsed updates, or an unknown release date, is a
    blocker. Non-Actions PRs and `cooldown_days <= 0` yield no blockers.
    """
    if not cooldown_applies(pr, cooldown_days):
        return []

    updates = parse_updates(pr.get("body"))
    if not updates:
        return [
            {
                "dependency": None,
                "version": None,
                "released_at": None,
                "eligible_at": None,
                "reason": "no updates could be parsed from the PR body",
            }
        ]

    blockers: list[dict[str, Any]] = []
    window = timedelta(days=cooldown_days)
    for repo, version in updates:
        released = release_date(repo, version)
        if released is None:
            blockers.append(
                {
                    "dependency": repo,
                    "version": version,
                    "released_at": None,
                    "eligible_at": None,
                    "reason": "release date unknown",
                }
            )
        elif now - released.date < window:
            blockers.append(
                {
                    "dependency": repo,
                    "version": version,
                    "released_at": released.date.isoformat(),
                    "eligible_at": (released.date + window).isoformat(),
                    "reason": f"released less than {cooldown_days} day(s) ago",
                }
            )
    return blockers


REST_FAILING = {"FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE"}
REST_DECIDING_REVIEWS = {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}


def rest_review_decision(pull: dict[str, Any], reviews: list[dict[str, Any]]) -> str | None:
    """Approximate GraphQL's reviewDecision, which REST does not give.

    Changes requested by anyone's latest review count. Otherwise a pull
    request GitHub reports as blocked counts as needing review: whatever
    rule blocks it, it is not ready.
    """
    latest: dict[str, str] = {}
    for review in reviews:
        state = str(review.get("state") or "").upper()
        if state in REST_DECIDING_REVIEWS:
            latest[review.get("login") or ""] = state
    if "CHANGES_REQUESTED" in latest.values():
        return "CHANGES_REQUESTED"
    return "REVIEW_REQUIRED" if pull.get("mergeable_state") == "blocked" else None


def rest_rollup(
    runs: list[dict[str, Any]], statuses: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """Build GraphQL's statusCheckRollup from REST check runs and statuses."""
    nodes: list[dict[str, Any]] = []
    states: list[str] = []
    for run in runs:
        done = run.get("status") == "completed"
        conclusion = str(run.get("conclusion") or "").upper() if done else None
        nodes.append({"__typename": "CheckRun", "name": run["name"], "conclusion": conclusion})
        states.append(conclusion or "PENDING")
    for status in statuses:
        state = str(status.get("state") or "").upper()
        nodes.append({"__typename": "StatusContext", "context": status["context"], "state": state})
        states.append(state)
    if not nodes:
        return None
    if any(state in REST_FAILING for state in states):
        overall = "FAILURE"
    else:
        overall = "PENDING" if "PENDING" in states else "SUCCESS"
    return {"state": overall, "contexts": {"nodes": nodes}}


def pr_from_rest(
    pull: dict[str, Any],
    runs: list[dict[str, Any]],
    statuses: list[dict[str, Any]],
    reviews: list[dict[str, Any]],
) -> dict[str, Any]:
    """Map a REST pull request onto the node shape the GraphQL queries return."""
    mergeable = {True: "MERGEABLE", False: "CONFLICTING"}.get(pull.get("mergeable"), "UNKNOWN")
    return {
        "number": pull["number"],
        "title": pull["title"],
        "body": pull.get("body"),
        "url": pull["html_url"],
        "isDraft": bool(pull.get("draft")),
        "createdAt": pull.get("created_at"),
        "headRefName": pull["head"]["ref"],
        "baseRefName": pull["base"]["ref"],
        "repository": {"nameWithOwner": pull["base"]["repo"]["full_name"]},
        "mergeable": mergeable,
        "mergeStateStatus": str(pull.get("mergeable_state") or "unknown").upper(),
        "reviewDecision": rest_review_decision(pull, reviews),
        "commits": {"nodes": [{"commit": {"statusCheckRollup": rest_rollup(runs, statuses)}}]},
    }


def _rest_or_exit(path: str, jq: str | None = None) -> dict[str, Any] | None:
    """Read a REST path, exiting like a failed GraphQL call on a failed lookup."""
    try:
        return run_gh_rest(path, jq)
    except GhLookupError as error:
        print(error, file=sys.stderr)
        sys.exit(1)


def rest_fetch_pr(owner: str, name: str, number: int) -> dict[str, Any] | None:
    """Read one pull request, its checks, and its reviews over REST."""
    base = f"repos/{owner}/{name}"
    pull = _rest_or_exit(f"{base}/pulls/{number}")
    if pull is None:
        return None
    sha = pull["head"]["sha"]
    runs = _rest_or_exit(f"{base}/commits/{sha}/check-runs?per_page=100") or {}
    status = _rest_or_exit(f"{base}/commits/{sha}/status?per_page=100") or {}
    reviews = _rest_or_exit(
        f"{base}/pulls/{number}/reviews?per_page=100",
        "{reviews: [.[] | {login: .user.login, state: .state}]}",
    )
    return pr_from_rest(
        pull,
        runs.get("check_runs") or [],
        status.get("statuses") or [],
        (reviews or {}).get("reviews") or [],
    )


def rest_search_dependabot_prs(owner: str) -> list[dict[str, Any]]:
    """Find every open Dependabot PR across an owner's repos over REST."""
    query = f"is:pr is:open author:app/dependabot user:{owner} archived:false"
    command = ["gh", "api", "--paginate", "--method", "GET", "search/issues"]
    command += ["-f", f"q={query}", "-F", "per_page=100"]
    command += ["--jq", '.items[] | "\\(.repository_url) \\(.number)"']
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        print(result.stderr, file=sys.stderr, end="")
        sys.exit(1)
    nodes: list[dict[str, Any]] = []
    for line in result.stdout.splitlines():
        repo_url, _, number = line.rpartition(" ")
        repo_owner, name = repo_url.rstrip("/").split("/")[-2:]
        node = rest_fetch_pr(repo_owner, name, int(number))
        if node is not None:
            nodes.append(node)
    return nodes


def search_dependabot_prs(owner: str) -> list[dict[str, Any]]:
    """Search GitHub for every open Dependabot PR across an owner's repos."""
    try:
        return graphql_search_dependabot_prs(owner)
    except GraphQLRefusedError:
        return rest_search_dependabot_prs(owner)


def graphql_search_dependabot_prs(owner: str) -> list[dict[str, Any]]:
    """Run the GraphQL search, page by page."""
    search_query = f"is:pr is:open author:app/dependabot user:{owner} archived:false"
    nodes: list[dict[str, Any]] = []
    after: str | None = None
    while True:
        extra_args = [
            "-f",
            f"query={SEARCH_QUERY}",
            "-f",
            f"searchQuery={search_query}",
            "-F",
            "first=100",
        ]
        if after is not None:
            extra_args += ["-f", f"after={after}"]
        data = run_gh_graphql(extra_args)
        search = data["data"]["search"]
        nodes.extend(search["nodes"])
        page_info = search["pageInfo"]
        if not page_info["hasNextPage"]:
            break
        after = page_info["endCursor"]
    return nodes


def fetch_pr(owner: str, name: str, number: int) -> dict[str, Any] | None:
    """Re-fetch a single pull request by repository owner, name, and number."""
    extra_args = [
        "-f",
        f"query={PR_QUERY}",
        "-f",
        f"owner={owner}",
        "-f",
        f"name={name}",
        "-F",
        f"number={number}",
    ]
    try:
        data = run_gh_graphql(extra_args)
    except GraphQLRefusedError:
        return rest_fetch_pr(owner, name, number)
    repository = data["data"]["repository"]
    if repository is None:
        return None
    return repository["pullRequest"]


def refresh_unknown_mergeability(prs: list[dict[str, Any]]) -> None:
    """Retry PRs stuck at UNKNOWN mergeability in place, up to a few rounds."""
    for _round in range(MAX_UNKNOWN_RETRY_ROUNDS):
        unknown = [pr for pr in prs if pr["mergeable"] == "UNKNOWN"]
        if not unknown:
            return
        time.sleep(UNKNOWN_RETRY_DELAY_SECONDS)
        for pr in unknown:
            owner, name = pr["repository"]["nameWithOwner"].split("/", 1)
            refreshed = fetch_pr(owner, name, pr["number"])
            if refreshed is not None:
                pr.update(refreshed)


def _status_check_rollup(pr: dict[str, Any]) -> dict[str, Any] | None:
    """Return the status-check rollup for a PR's most recent commit, if any."""
    commit_nodes = pr["commits"]["nodes"]
    if not commit_nodes:
        return None
    return commit_nodes[0]["commit"]["statusCheckRollup"]


def rollup_state(pr: dict[str, Any]) -> str | None:
    """Return the overall status-check rollup state for a PR, if any."""
    rollup = _status_check_rollup(pr)
    if rollup is None:
        return None
    return rollup["state"]


def failing_checks(pr: dict[str, Any]) -> list[str]:
    """Return the names of failing checks/statuses on a PR's latest commit."""
    rollup = _status_check_rollup(pr)
    if rollup is None:
        return []
    names: list[str] = []
    for context in rollup["contexts"]["nodes"]:
        typename = context["__typename"]
        if typename == "CheckRun":
            if context["conclusion"] in FAILING_CHECK_RUN_CONCLUSIONS:
                names.append(context["name"])
        elif typename == "StatusContext" and context["state"] in FAILING_STATUS_CONTEXT_STATES:
            names.append(context["context"])
    return names


def verdict(
    pr: dict[str, Any], cooldown_blockers: Sequence[dict[str, Any]] = ()
) -> tuple[str, list[str]]:
    """Deterministically classify a pull request's mergeability.

    Returns (verdict, failing_check_names), evaluating rules in precedence
    order and returning on the first match. Pure: precomputed release-age
    blockers are passed in and only turn an otherwise READY PR into
    COOLING_DOWN.
    """
    if pr["isDraft"]:
        return "DRAFT", []

    if pr["mergeable"] == "CONFLICTING" or pr["mergeStateStatus"] == "DIRTY":
        return "CONFLICTS", []

    state = rollup_state(pr)
    checks = failing_checks(pr)
    if state in FAILING_ROLLUP_STATES or checks:
        return "CHECKS_FAILING", checks

    if state in PENDING_ROLLUP_STATES:
        return "CHECKS_PENDING", []

    if pr["reviewDecision"] == "CHANGES_REQUESTED":
        return "CHANGES_REQUESTED", []

    if pr["reviewDecision"] == "REVIEW_REQUIRED":
        return "NEEDS_APPROVAL", []

    if pr["mergeStateStatus"] == "BEHIND":
        return "BEHIND_BASE", []

    if pr["mergeable"] == "UNKNOWN":
        return "UNKNOWN", []

    if cooldown_blockers:
        return "COOLING_DOWN", []

    return "READY", []


def build_report(
    pr: dict[str, Any],
    cooldown_days: int = DEFAULT_COOLDOWN_DAYS,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Build the flattened, verdict-annotated record used for both outputs.

    Release-date lookups happen only for PRs that would otherwise be READY.
    """
    verdict_name, checks = verdict(pr)
    blockers: list[dict[str, Any]] = []
    git_dates: list[dict[str, Any]] = []
    if verdict_name == "READY":
        blockers = cooldown_blockers(pr, cooldown_days, now or datetime.now(UTC))
        git_dates = git_dated_updates(pr, cooldown_days)
        verdict_name, checks = verdict(pr, blockers)
    return {
        "repo": pr["repository"]["nameWithOwner"],
        "number": pr["number"],
        "title": pr["title"],
        "url": pr["url"],
        "verdict": verdict_name,
        "failing_checks": checks,
        "cooling_down": blockers,
        "git_dates": git_dates,
        "mergeable": pr["mergeable"],
        "merge_state_status": pr["mergeStateStatus"],
        "review_decision": pr["reviewDecision"],
        "is_draft": pr["isDraft"],
        "base": pr["baseRefName"],
        "head": pr["headRefName"],
        "created_at": pr["createdAt"],
    }


def format_blocker(blocker: dict[str, Any]) -> str:
    """Render one cool-down blocker as a short human-readable string."""
    if blocker["dependency"] is None:
        return blocker["reason"]
    label = f"{blocker['dependency']} {blocker['version']}"
    if blocker["released_at"] is None:
        return f"{label} {blocker['reason']}"
    return f"{label} released {blocker['released_at'][:10]}, eligible {blocker['eligible_at'][:10]}"


def format_git_date(update: dict[str, Any]) -> str:
    """Render one git-dated update, saying what its date cannot show."""
    return (
        f"{update['dependency']} {update['version']} dated {update['released_at'][:10]} "
        f"from the {update['source'].replace('-', ' ')}; release publication date unknown"
    )


def print_human_report(reports: list[dict[str, Any]], owner: str) -> None:
    """Print the grouped, human-readable report to stdout."""
    if not reports:
        print(f"No open Dependabot PRs found for {owner}.")
        return

    by_repo: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for report in reports:
        by_repo[report["repo"]].append(report)

    for repo in sorted(by_repo):
        print(repo)
        for report in sorted(by_repo[repo], key=lambda r: r["number"]):
            print(f"  #{report['number']}  {report['verdict']}  {report['title']}")
            print(f"    {report['url']}")
            if report["verdict"] == "CHECKS_FAILING" and report["failing_checks"]:
                print(f"    failing: {', '.join(report['failing_checks'])}")
            if report["verdict"] == "COOLING_DOWN":
                for blocker in report["cooling_down"]:
                    print(f"    cooling down: {format_blocker(blocker)}")
            for update in report["git_dates"]:
                print(f"    note: {format_git_date(update)}")
        print()

    counts = Counter(report["verdict"] for report in reports)
    print(f"Total: {len(reports)} open Dependabot PR(s)")
    for verdict_name in VERDICT_PRECEDENCE:
        if counts[verdict_name]:
            print(f"  {verdict_name}: {counts[verdict_name]}")

    ready = [report for report in reports if report["verdict"] == "READY"]
    if ready:
        print()
        print("Ready to merge:")
        for report in sorted(ready, key=lambda r: (r["repo"], r["number"])):
            print(f"  {report['url']}")
        print()
        print(
            "Note: this script merges nothing. To merge the READY PRs with each "
            "repo's allowed merge method, run the merge-dependabot-prs skill:"
        )
        merge = (
            Path(__file__).resolve().parents[2]
            / "merge-dependabot-prs/scripts/merge_dependabot_prs.py"
        )
        print(f"  uv run --script {merge}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(description="Check open Dependabot PRs for mergeability.")
    parser.add_argument(
        "--owner",
        default="ryanspletzer",
        help="GitHub owner/org to search (default: ryanspletzer).",
    )
    parser.add_argument(
        "--repo",
        action="append",
        metavar="OWNER/NAME",
        help="Limit results to this repo. Repeatable.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit a JSON array instead of a human-readable report.",
    )
    parser.add_argument(
        "--cooldown-days",
        type=int,
        default=DEFAULT_COOLDOWN_DAYS,
        metavar="N",
        help=(
            "Minimum age in days of GitHub Actions versions a PR bumps "
            f"(default: {DEFAULT_COOLDOWN_DAYS}; 0 disables the gate)."
        ),
    )
    return parser.parse_args(argv)


def main() -> None:
    """Entry point: gather Dependabot PRs and print the requested report."""
    args = parse_args()

    prs = search_dependabot_prs(args.owner)
    if args.repo:
        allowed_repos = set(args.repo)
        prs = [pr for pr in prs if pr["repository"]["nameWithOwner"] in allowed_repos]

    refresh_unknown_mergeability(prs)

    reports = [build_report(pr, args.cooldown_days) for pr in prs]

    if args.json:
        reports_sorted = sorted(reports, key=lambda r: (r["repo"], r["number"]))
        print(json.dumps(reports_sorted, indent=2))
        return

    print_human_report(reports, args.owner)


if __name__ == "__main__":
    main()
