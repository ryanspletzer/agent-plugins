---
name: check-dependabot-prs
description: >-
  Query all github.com/ryanspletzer repos for open Dependabot PRs and
  deterministically analyze each for mergeability (merge conflicts, CI check
  status, review requirements, behind-base, release age of bumped GitHub
  Actions). Use when asked to check,
  analyze, or triage open Dependabot PRs.
---

# Check Dependabot PRs

This skill is fully scripted, deterministic, and read-only.
The model must not query GitHub itself.
Instead, run the script below and report its output.
The script never merges anything — it only inspects and reports.

Paths below are relative to this skill's directory,
the base directory your harness reports when it loads the skill.

## Steps

Run the script and report the results table and summary to the user:

```bash
uv run --script scripts/check_dependabot_prs.py
```

## Options

Run the script with `--help` to see every option.
Flags you will most often need:

- `--repo OWNER/NAME`: limit results to a specific repo. Repeatable.
- `--cooldown-days N`: minimum age in days of the GitHub Actions versions a PR bumps.
  Defaults to `3`; `0` disables the gate.
- `--json`: emit machine-readable JSON instead of the human-readable report.

## Verdicts

Each pull request is assigned exactly one verdict:

- `READY` — no conflicts, checks green (or none), no outstanding review
  requirement, and (for GitHub Actions PRs) every bumped version is at
  least `--cooldown-days` old.
- `COOLING_DOWN` — would otherwise be `READY`, but a GitHub Actions PR bumps
  a version released less than `--cooldown-days` ago,
  or its release age could not be established.
  Each blocker is listed with its release and eligible dates.
- `NEEDS_APPROVAL` — mergeable and green but branch protection requires a
  review.
- `CHANGES_REQUESTED` — a reviewer requested changes.
- `CHECKS_PENDING` — CI is still running.
- `CHECKS_FAILING` — one or more checks failed (failing check names are
  listed).
- `BEHIND_BASE` — branch protection requires the branch to be up to date
  with base.
- `CONFLICTS` — merge conflicts with base.
- `DRAFT` — the PR is a draft.
- `UNKNOWN` — GitHub had not finished computing mergeability after
  retries.

## Cool-down gate

Dependabot's own cooldown has been observed to leak,
so the script enforces release age itself.
The gate applies only to PRs whose branch starts with
`dependabot/github_actions/`;
PRs of other ecosystems are classified as before.
Release dates are looked up only for PRs that would otherwise be `READY`.
The effective date is the later of the release publication date
and the tagged commit's committer date.

Where the GitHub API call fails,
as it does in a cloud session for every repo not attached to it,
the script fetches the tag from `https://github.com` with anonymous `git`
and uses the later of its tagger date and its commit's committer date.
Git cannot show when the release was published,
so the report adds a `note:` line to each PR with a date read this way,
whatever its verdict.
Relay those notes to the user.

The gate fails closed:
a PR whose body yields no parsable updates,
or any bumped version whose date neither the API nor git gives,
is `COOLING_DOWN`.
The JSON report carries a `cooling_down` list per PR,
and a `git_dates` list of the versions dated from git.

## Note

The script queries every repo the owner has on GitHub, so it does not need local clones.
Where `gh` can reach only one repo, as in a cloud session, pass `--repo OWNER/NAME`.

In a session that refuses GitHub's GraphQL API, as a Claude Code cloud session does,
the script reads the same things over the REST API.
REST gives no review decision, so there a pull request that GitHub reports as blocked
is `NEEDS_APPROVAL`, whatever rule blocks it.

This skill requires an authenticated `gh` CLI, and `git` for the release-date fallback.
Verify with `gh auth status` if the script reports authentication errors.

## Merging

To merge the `READY` PRs, use the `merge-dependabot-prs` skill,
which reuses this skill's verdicts and picks each repo's allowed
merge method.
