#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Report the open Dependabot alerts in every repo an owner has on GitHub.

Lists the owner's repos through the GitHub REST API (via the `gh` CLI), reads
each repo's open Dependabot alerts, gives each repo exactly one outcome, and
prints the alerts most severe first as a human-readable or JSON report. A
Dependabot alert says a dependency in one of the repo's manifests or lockfiles
has a known vulnerability; it is not a Dependabot pull request.

This script is read-only: it never dismisses, reopens, or otherwise changes an
alert. It uses REST only, so it also works where GraphQL is refused.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

# Most severe first, as the advisory rates the vulnerability.
SEVERITIES = ["critical", "high", "medium", "low", "unknown"]
RANK = {severity: index for index, severity in enumerate(SEVERITIES)}

# Where the dependency is used, as GitHub reads it from the manifest.
SCOPES = ["runtime", "development"]

# Repo outcomes, in the order the report lists them.
OUTCOMES = ["ALERTS", "CLEAN", "NOT_ENABLED", "ERROR"]

# The advisory's long text and link lists, which the report never prints.
ALERTS_JQ = (
    ".[] | del(.security_advisory.description, .security_advisory.references, "
    ".security_advisory.vulnerabilities)"
)
# Repos read at once; each read is one short `gh api` call.
WORKERS = 8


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


def fetch_alerts(repo: str) -> list[dict[str, Any]]:
    """Return the repo's open Dependabot alerts, as GitHub gives them."""
    args = ["--paginate", f"repos/{repo}/dependabot/alerts?state=open&per_page=100"]
    lines = run_gh([*args, "--jq", ALERTS_JQ]).splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def classify_failure(stderr: str) -> tuple[str, str]:
    """Return (outcome, detail) for a failed read of a repo's alerts.

    GitHub answers 403 "Dependabot alerts are disabled" where the feature is
    off for the repo. Anything else is an error the report shows as gh wrote it.
    """
    text = stderr.lower()
    if "http 403" in text and ("disabled" in text or "not enabled" in text):
        return "NOT_ENABLED", "Dependabot alerts are not enabled"
    lines = stderr.strip().splitlines()
    return "ERROR", lines[0] if lines else "gh api failed"


def severity_of(alert: dict[str, Any]) -> str:
    """Return the advisory's severity, or else the vulnerability's."""
    for key in ("security_advisory", "security_vulnerability"):
        value = str((alert.get(key) or {}).get("severity") or "").lower()
        if value in RANK and value != "unknown":
            return value
    return "unknown"


def age_days(created_at: object, now: datetime) -> int | None:
    """Return whole days since the alert was created, or None if the date is unusable."""
    try:
        created = datetime.fromisoformat(str(created_at).replace("Z", "+00:00"))
    except ValueError:
        return None
    if created.tzinfo is None:
        return None
    return max((now - created).days, 0)


def normalize_alert(repo: str, alert: dict[str, Any], now: datetime) -> dict[str, Any]:
    """Flatten one alert into the record both report formats use."""
    dependency = alert.get("dependency") or {}
    package = dependency.get("package") or {}
    advisory = alert.get("security_advisory") or {}
    vulnerability = alert.get("security_vulnerability") or {}
    patched = vulnerability.get("first_patched_version") or {}
    return {
        "repo": repo,
        "number": alert.get("number"),
        "severity": severity_of(alert),
        "package": package.get("name"),
        "ecosystem": package.get("ecosystem"),
        "manifest": dependency.get("manifest_path"),
        "scope": dependency.get("scope"),
        "relationship": dependency.get("relationship"),
        "vulnerable_range": vulnerability.get("vulnerable_version_range"),
        "fixed_in": patched.get("identifier"),
        "ghsa": advisory.get("ghsa_id"),
        "cve": advisory.get("cve_id"),
        "summary": advisory.get("summary"),
        "created_at": alert.get("created_at"),
        "age_days": age_days(alert.get("created_at"), now),
        "url": alert.get("html_url"),
    }


def keep(
    alert: dict[str, Any], ecosystems: set[str], scope: str | None, min_severity: str | None
) -> bool:
    """Return True when the alert passes the --ecosystem, --scope, and --min-severity filters."""
    if ecosystems and str(alert["ecosystem"] or "").lower() not in ecosystems:
        return False
    if scope is not None and alert["scope"] != scope:
        return False
    return min_severity is None or RANK[alert["severity"]] <= RANK[min_severity]


def sort_alerts(alerts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Order alerts most severe first, then by alert number."""
    return sorted(alerts, key=lambda alert: (RANK[alert["severity"]], alert["number"] or 0))


def repo_report(repo: str, alerts: list[dict[str, Any]]) -> dict[str, Any]:
    """Build the record of a repo whose alerts were read."""
    outcome = "ALERTS" if alerts else "CLEAN"
    return {"repo": repo, "outcome": outcome, "detail": None, "alerts": sort_alerts(alerts)}


def check_repo(
    repo: str, ecosystems: set[str], scope: str | None, min_severity: str | None, now: datetime
) -> dict[str, Any]:
    """Read one repo's open alerts and return its record with one outcome."""
    try:
        raw = fetch_alerts(repo)
    except GhError as error:
        outcome, detail = classify_failure(str(error))
        return {"repo": repo, "outcome": outcome, "detail": detail, "alerts": []}
    alerts = [normalize_alert(repo, alert, now) for alert in raw]
    kept = [alert for alert in alerts if keep(alert, ecosystems, scope, min_severity)]
    return repo_report(repo, kept)


def format_alert(alert: dict[str, Any]) -> list[str]:
    """Render one alert as the lines of the human-readable report."""
    age = "" if alert["age_days"] is None else f"  {alert['age_days']}d"
    marks = "".join(f"  [{alert[key]}]" for key in ("scope", "relationship") if alert[key])
    head = f"  #{alert['number']}  {alert['severity']}  {alert['package']}  {alert['ecosystem']}"
    lines = [f"{head}{age}{marks}"]
    fix = f"fixed in {alert['fixed_in']}" if alert["fixed_in"] else "no fixed version"
    affected = f"  affects {alert['vulnerable_range']}" if alert["vulnerable_range"] else ""
    lines.append(f"    {alert['manifest'] or '(no manifest)'}{affected}  {fix}")
    ids = "  ".join(str(alert[key]) for key in ("ghsa", "cve") if alert[key])
    summary = str(alert["summary"]).splitlines()[0] if alert["summary"] else ""
    if ids or summary:
        lines.append(f"    {'  '.join(part for part in (ids, summary) if part)}")
    if alert["url"]:
        lines.append(f"    {alert['url']}")
    return lines


def format_report(reports: list[dict[str, Any]], filters: str) -> list[str]:
    """Render the whole human-readable report as lines."""
    if not reports:
        return ["No repos to check."]

    lines: list[str] = []
    for report in reports:
        if report["outcome"] == "ALERTS":
            lines.append(f"{report['repo']}  ALERTS ({len(report['alerts'])})")
            for alert in report["alerts"]:
                lines.extend(format_alert(alert))
            lines.append("")

    for outcome in OUTCOMES[1:]:
        matching = [report for report in reports if report["outcome"] == outcome]
        if not matching:
            continue
        lines.append(f"{outcome} ({len(matching)}):")
        if outcome == "ERROR":
            lines.extend(f"  {report['repo']}  {report['detail']}" for report in matching)
        else:
            lines.append(f"  {', '.join(report['repo'] for report in matching)}")
        lines.append("")

    alerts = [alert for report in reports for alert in report["alerts"]]
    with_alerts = sum(1 for report in reports if report["outcome"] == "ALERTS")
    lines.append(
        f"Total: {len(alerts)} open alert(s) in {with_alerts} of {len(reports)} repo(s){filters}"
    )
    counts = Counter(alert["severity"] for alert in alerts)
    lines.extend(f"  {name}: {counts[name]}" for name in SEVERITIES if counts[name])
    runtime = sum(1 for alert in alerts if alert["scope"] == "runtime")
    unfixed = sum(1 for alert in alerts if not alert["fixed_in"])
    if alerts:
        lines.append(f"  in runtime dependencies: {runtime}")
    if unfixed:
        lines.append(f"  with no fixed version: {unfixed}")
    return lines


def describe_filters(ecosystems: set[str], scope: str | None, min_severity: str | None) -> str:
    """Return the filters in effect as a suffix for the total line."""
    parts = [f"ecosystem {', '.join(sorted(ecosystems))}"] if ecosystems else []
    if scope is not None:
        parts.append(f"scope {scope}")
    if min_severity is not None:
        parts.append(f"severity {min_severity} or higher")
    return f" (filtered: {'; '.join(parts)})" if parts else ""


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description="Report open Dependabot alerts across an owner's GitHub repos."
    )
    parser.add_argument(
        "--owner",
        default="ryanspletzer",
        help="GitHub user or org whose repos are checked (default: ryanspletzer).",
    )
    parser.add_argument(
        "--repo",
        action="append",
        metavar="OWNER/NAME",
        help="Check only this repo, without listing the owner's repos. Repeatable.",
    )
    parser.add_argument(
        "--include-forks",
        action="store_true",
        help="Also check the owner's forks, which are skipped by default.",
    )
    parser.add_argument(
        "--ecosystem",
        action="append",
        metavar="NAME",
        help="Report only alerts in this ecosystem, such as npm or pip. Repeatable.",
    )
    parser.add_argument(
        "--scope",
        choices=SCOPES,
        help="Report only alerts on dependencies of this scope.",
    )
    parser.add_argument(
        "--min-severity",
        choices=SEVERITIES[:-1],
        metavar="LEVEL",
        help=(
            "Report only alerts at this severity or higher. Levels, highest first: "
            f"{', '.join(SEVERITIES[:-1])}."
        ),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit a JSON array of repo records instead of the human-readable report.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Check every repo and print the report; return 1 when any read failed."""
    args = parse_args(argv)
    ecosystems = {name.lower() for name in args.ecosystem or []}

    if args.repo:
        repos = sorted(set(args.repo), key=str.lower)
    else:
        try:
            repos = list_repos(args.owner, args.include_forks)
        except GhError as error:
            print(error, file=sys.stderr)
            return 1

    now = datetime.now(UTC)
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        reports = list(
            pool.map(
                lambda repo: check_repo(repo, ecosystems, args.scope, args.min_severity, now),
                repos,
            )
        )

    if args.json:
        print(json.dumps(reports, indent=2))
    else:
        filters = describe_filters(ecosystems, args.scope, args.min_severity)
        print("\n".join(format_report(reports, filters)))
    return 1 if any(report["outcome"] == "ERROR" for report in reports) else 0


if __name__ == "__main__":
    sys.exit(main())
