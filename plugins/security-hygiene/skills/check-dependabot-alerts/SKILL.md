---
name: check-dependabot-alerts
description: >-
  Report the open Dependabot alerts (dependencies with a known vulnerability)
  across all github.com/ryanspletzer repos, most severe first, with package,
  manifest, scope, the fixed version, and age. Use when asked to check, list,
  review, or triage Dependabot alerts, security advisories, or vulnerable
  dependencies, in one repo or across the fleet. Not for Dependabot pull requests.
---

# Check Dependabot alerts

This skill is fully scripted, deterministic, and read-only.
The model must not query GitHub for alerts itself.
Instead, run the script below and report its output.
The script never dismisses or changes an alert — it only inspects and reports.

A Dependabot alert says a dependency in a repo's manifest or lockfile has a known vulnerability.
It is not a Dependabot pull request:
those are the `check-dependabot-prs` skill's, in the `dep-hygiene` plugin.

Paths below are relative to this skill's directory,
the base directory your harness reports when it loads the skill.

## Steps

Run the script and report the alerts and the summary to the user:

```bash
uv run --script scripts/check_dependabot_alerts.py
```

## Options

Run the script with `--help` to see every option.
Flags you will most often need:

- `--repo OWNER/NAME`: check only this repo, without listing the owner's repos. Repeatable.
- `--min-severity LEVEL`: report only alerts at this severity or higher.
- `--scope runtime` or `--scope development`: report only alerts on dependencies of that scope.
- `--ecosystem NAME`: report only alerts in this ecosystem, such as `npm` or `pip`. Repeatable.
- `--include-forks`: also check the owner's forks, which are skipped by default.
- `--json`: emit machine-readable JSON instead of the human-readable report.

## Outcomes

Each repo is assigned exactly one outcome:

- `ALERTS` — the repo has open alerts, listed most severe first.
- `CLEAN` — Dependabot alerts are on and none is open.
  With a filter, no open alert passed it.
- `NOT_ENABLED` — Dependabot alerts are off for the repo.
  Whether they should be on is the `repo-baseline` skill's check, in the `house-baseline` plugin.
- `ERROR` — the alerts could not be read; the line carries what `gh` reported.

The script exits `1` when any repo is `ERROR` or the repos cannot be listed, and `0` otherwise.

## Reading an alert

```text
  #26  critical  cross-spawn  npm  9d  [development]  [transitive]
    bun.lock  affects >= 7.0.0, < 7.1.0  fixed in 7.1.0
    GHSA-ghv9-86vm-4v8m  CVE-2026-137199  cross-spawn: Command injection on Windows
    https://github.com/OWNER/NAME/security/dependabot/26
```

The first line is the alert number, the advisory's severity, the package, its ecosystem, the alert's age in days,
and, when GitHub knows them, the dependency's scope (`runtime` or `development`)
and whether the repo names it itself (`direct`) or gets it through another package (`transitive`).
The second line is the manifest or lockfile, the vulnerable version range,
and the first fixed version, or `no fixed version` when the advisory has none.

The summary counts the alerts by severity, how many are in runtime dependencies,
and how many have no fixed version.

## Triage

The script decides nothing about an alert: fixing or dismissing each one is the user's call.
When asked for a view, say what the report shows:
the severity, whether the dependency ships (`runtime`) or is only used in development,
and whether a fixed version exists.
A fix is a dependency update, which waits out the three-day cool-down like any other;
if one is urgent, say so and let the user decide.
Dismiss an alert only when the user explicitly asks, for that alert, with the reason they gave.

## Note

The script queries every repo the owner has on GitHub, so it does not need local clones.
Where `gh` can reach only one repo, as in a cloud session, pass `--repo OWNER/NAME`.
It uses GitHub's REST API only, so it also works in a session that refuses GraphQL.

This skill requires an authenticated `gh` CLI that can read the repos' security alerts.
Verify with `gh auth status` if the script reports authentication errors.
