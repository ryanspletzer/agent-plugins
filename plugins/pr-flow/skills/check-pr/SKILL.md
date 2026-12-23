---
name: check-pr
description: >-
  Report the state of a GitHub pull request's checks and, for each failed check,
  the failed step, the errors GitHub marked, and the log lines leading up to them.
  Use when asked whether a pull request's CI is green, why its checks fail, or to wait for its checks.
argument-hint: "[--wait] [pr-number | pr-url | branch]"
---

# Check a pull request

This skill is scripted, deterministic, and read-only.
Run the script and work from its report;
do not page through `gh run view` logs yourself unless the report says a log could not be read.

Companion to the `open-pr` and `merge-pr` skills:
this covers the time between them, while the checks run.

Paths below are relative to this skill's directory,
the base directory your harness reports when it loads the skill.

## Steps

1. Run the script:

   ```bash
   uv run --script scripts/check_pr.py [--wait] [target]
   ```

   `target` is a PR number, URL, or branch;
   omit it for the current branch's PR.
   Pass `--wait` to wait for pending checks to finish first.
   Run the script with `--help` for the other options.

2. Relay the outcome:

   - `PASSING`: every check passed or was skipped.
   - `PENDING`: no check failed and some are still running.
     Name them.
   - `FAILING`: at least one check failed or was cancelled.
     For each, give the failed step and say what went wrong, quoting the error lines.
   - `NO_CHECKS`: the pull request has no checks.
   - `BLOCKED`: the pull request or its checks could not be read.
     Report every listed reason and stop.

3. Stop there unless the user asked for a fix.
   When they did, make the fix in the work tree and publish it with the `open-pr` skill,
   which pushes to the same pull request.
   Never re-run a failed job to see whether it passes this time unless the user asks.

Exit codes: `0` when the checks were read, whatever their state; `2` for `BLOCKED`.

## Reading a failure

Each failed check shows its link, the failed step, the lines GitHub marked as errors,
and the log lines leading up to the last of them (`--tail LINES`, default 30).

- A check that is not a GitHub Actions job has only its link.
- When the report says the log could not be read, the run is usually still in progress:
  GitHub serves a job's log once the whole run has finished.
  Run again with `--wait`.
- A cancelled job has no failed step; look at the check that failed first.
- No failed step is named when `gh` cannot match log lines to steps;
  the log lines still lead up to the error.

## Guarantees

The script runs only `gh pr view`, `gh pr checks`, `gh repo view`, and `gh run view`, plus `git symbolic-ref`.
Where a session refuses GitHub's GraphQL API, as a Claude Code cloud session does,
it reads the same things with `gh api` `GET` calls and `git remote get-url`;
checks then carry no workflow name.
It never re-runs a job, pushes, comments, or changes the pull request.
