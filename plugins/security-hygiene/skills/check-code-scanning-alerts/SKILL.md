---
name: check-code-scanning-alerts
description: >-
  Report the open code scanning alerts (CodeQL and any other tool that uploads
  results) across all github.com/ryanspletzer repos, most severe first, with
  rule, file and line, age, and whether the code is test code, plus the repos
  with no analysis. Use when asked to check, list, review, or triage CodeQL or
  code scanning alerts, in one repo or across the fleet.
---

# Check code scanning alerts

This skill is fully scripted, deterministic, and read-only.
The model must not query GitHub for alerts itself.
Instead, run the script below and report its output.
The script never dismisses or changes an alert — it only inspects and reports.

Paths below are relative to this skill's directory,
the base directory your harness reports when it loads the skill.

## Steps

Run the script and report the alerts and the summary to the user:

```bash
uv run --script scripts/check_code_scanning_alerts.py
```

## Options

Run the script with `--help` to see every option.
Flags you will most often need:

- `--repo OWNER/NAME`: check only this repo, without listing the owner's repos. Repeatable.
- `--tool NAME`: report only alerts from this tool, such as `CodeQL`. Repeatable.
- `--min-severity LEVEL`: report only alerts at this severity or higher.
- `--include-forks`: also check the owner's forks, which are skipped by default.
- `--json`: emit machine-readable JSON instead of the human-readable report.

## Outcomes

Each repo is assigned exactly one outcome:

- `ALERTS` — the repo has open alerts on its default branch, listed most severe first.
- `CLEAN` — code scanning has run and no alert is open.
  With `--tool` or `--min-severity`, no open alert passed the filter.
- `NO_ANALYSIS` — code scanning is available but no result has ever been uploaded.
  Whether CodeQL should be on there is the `repo-baseline` skill's check, in the `house-baseline` plugin.
- `NOT_ENABLED` — code scanning is off for the repo,
  as on a private repo without GitHub Code Security.
- `ERROR` — the alerts could not be read; the line carries what `gh` reported.

The script exits `1` when any repo is `ERROR` or the repos cannot be listed, and `0` otherwise.

## Reading an alert

```text
  #3  high  py/clear-text-logging-sensitive-data  CodeQL  12d  [test]
    src/tests/e2e/test_oauth.py:160
    This expression logs sensitive data (secret) as clear text.
    https://github.com/OWNER/NAME/security/code-scanning/3
```

The first line is the alert number, severity, rule, tool, age in days,
and GitHub's classification of the file (`test`, `generated`, `library`, or `documentation`), when it has one.

Severity is GitHub's security severity level (`critical`, `high`, `medium`, `low`).
An alert without one, such as a code quality finding, carries its rule's severity
(`error`, `warning`, `note`), and those rank below every security level.

## Triage

The script decides nothing about an alert: fixing or dismissing each one is the user's call.
When asked for a view on an alert, read the code at the reported file and line before giving one,
and say which it is: a real finding to fix, a false positive, or code used only in tests.
Dismiss an alert only when the user explicitly asks, for that alert, with the reason they gave.

## Note

The script queries every repo the owner has on GitHub, so it does not need local clones.
Where `gh` can reach only one repo, as in a cloud session, pass `--repo OWNER/NAME`.
It uses GitHub's REST API only, so it also works in a session that refuses GraphQL.

This skill requires an authenticated `gh` CLI.
Verify with `gh auth status` if the script reports authentication errors.
