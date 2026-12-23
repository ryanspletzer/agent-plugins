"""REST fallbacks for sessions that refuse GitHub's GraphQL API.

A Claude Code cloud session answers every GraphQL call with HTTP 403, and
most `gh pr` commands use GraphQL. The helpers here recognise that refusal
and do the same step with `gh api`. Imported by the Dependabot and
`*-uv-*` skill scripts.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

# What the proxy of a Claude Code cloud session answers to any GraphQL call.
GRAPHQL_REFUSED = "GraphQL is not available"
REMOTE_REPO_RE = re.compile(r"[:/]([^/:\s]+)/([^/\s]+?)(?:\.git)?/?$")
PULL_URL_RE = re.compile(r"^https?://[^/]+/([^/]+/[^/]+)/pull/(\d+)")


def graphql_refused(text: str | None) -> bool:
    """Return True when gh's error says the session refuses GraphQL."""
    return GRAPHQL_REFUSED.lower() in (text or "").lower()


def remote_repo(url: str) -> str | None:
    """Return OWNER/NAME from a remote URL: its last two path segments.

    Not tied to github.com, because a cloud session's remote is a local proxy.
    """
    match = REMOTE_REPO_RE.search(url.strip())
    return f"{match.group(1)}/{match.group(2)}" if match else None


def pull_path(url: str) -> str | None:
    """Return the REST path of a pull request from its web URL."""
    match = PULL_URL_RE.match(url.strip())
    return f"repos/{match.group(1)}/pulls/{match.group(2)}" if match else None


def create_pr_argv(repo: str, head: str, base: str, title: str, body: str) -> list[str]:
    """Return the REST call that opens a pull request and prints its URL."""
    argv = ["gh", "api", "--method", "POST", f"repos/{repo}/pulls"]
    argv += ["-f", f"title={title}", "-f", f"head={head}", "-f", f"base={base}"]
    return [*argv, "-f", f"body={body}", "--jq", ".html_url"]


def _run(cmd: list[str], cwd: Path) -> str:
    result = subprocess.run(cmd, capture_output=True, text=True, check=True, cwd=str(cwd))
    return result.stdout.strip()


def create_pr(repo_path: Path, head: str, base: str, title: str, body: str) -> str:
    """Open a pull request for a pushed branch and return its URL.

    Uses `gh pr create`, and the REST API when that is refused for using
    GraphQL. Raises CalledProcessError when the pull request is not opened.
    """
    create = ["gh", "pr", "create", "--head", head, "--base", base]
    try:
        return _run([*create, "--title", title, "--body", body], repo_path)
    except subprocess.CalledProcessError as exc:
        if not graphql_refused(exc.stderr):
            raise
    repo = remote_repo(_run(["git", "remote", "get-url", "origin"], repo_path))
    if repo is None:
        raise subprocess.CalledProcessError(
            1, create, "", "cannot derive OWNER/NAME from the origin remote"
        )
    return _run(create_pr_argv(repo, head, base, title, body), repo_path)
