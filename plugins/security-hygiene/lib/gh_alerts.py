"""What the security-hygiene scripts share: reading alerts through `gh api`.

Each script lists an owner's repos and reads one kind of alert from each over
the GitHub REST API, so the `gh` call, the repo listing, the paged read, and
the age of an alert live here. Scripts import this module by a path relative
to their own file.
"""

from __future__ import annotations

import json
import subprocess
from datetime import datetime
from typing import Any


class GhError(Exception):
    """A `gh api` call failed; the message is what gh wrote to stderr."""


def run_gh(args: list[str]) -> str:
    """Run `gh api` with the given arguments and return its stdout."""
    result = subprocess.run(["gh", "api", *args], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise GhError(result.stderr.strip() or f"gh api {' '.join(args)} failed")
    return result.stdout


def list_repos(owner: str, include_forks: bool) -> list[str]:
    """Return OWNER/NAME for each of the owner's repos that is not archived."""
    query = f"user:{owner} archived:false"
    if include_forks:
        query += " fork:true"
    args = ["--paginate", "--method", "GET", "search/repositories"]
    args += ["-f", f"q={query}", "-F", "per_page=100", "--jq", ".items[].full_name"]
    return sorted(set(run_gh(args).split()), key=str.lower)


def read_alerts(path: str, jq: str) -> list[dict[str, Any]]:
    """Return every alert a paged endpoint lists, one object per line of `jq` output."""
    lines = run_gh(["--paginate", path, "--jq", jq]).splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def age_days(created_at: object, now: datetime) -> int | None:
    """Return whole days since the alert was created, or None if the date is unusable."""
    try:
        created = datetime.fromisoformat(str(created_at).replace("Z", "+00:00"))
    except ValueError:
        return None
    if created.tzinfo is None:
        return None
    return max((now - created).days, 0)
