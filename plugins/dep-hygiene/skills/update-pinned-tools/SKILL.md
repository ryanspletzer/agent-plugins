---
name: update-pinned-tools
description: >-
  Bump the outdated tool pins that Dependabot does not see (`uvx`, `npx`, pre-commit hook dependencies,
  and Docker Hub image tags in workflows, Makefiles, and `.pre-commit-config.yaml`) across local repos,
  one PR per affected repo.
  Use only when the user explicitly asks to update or bump pinned tools.
  A remark that a pin is old or behind, or that a tool has a new release, is not that request.
---

# Update Pinned Tools

This skill is fully scripted and deterministic.
The model must not edit pins, resolve versions, or drive git itself.
Instead, run the script below and report its output.

The script reuses the scan from `check-pinned-tools`,
so a pin is bumped only when that skill would report it as `OUTDATED`,
and only for its `pypi-pin`, `npm-pin`, and `docker-pin` kinds.
Action SHAs and pre-commit revs are left to Dependabot, and uv pins to `update-uv-pins`.

Paths below are relative to this skill's directory,
the base directory your harness reports when it loads the skill.

By default the script covers Ryan's local clones: the home repo (`~`) and the repos under `~/git`.
Pass `--current` to cover only the repo containing the working directory.
Use it when `~/git` does not exist, as in a cloud session, or when the user asks about this repo alone.

## Steps

1. Run without `--apply` and read the plan:

   ```bash
   uv run --script scripts/update_pinned_tools.py
   ```

2. If the plan is what the user asked for, run the same command with `--apply`.
   A commit-signing prompt may appear; the user has to answer it.

3. Report the per-repo bumps, outcomes, notes, and pull request URLs.
   If any repo reports `FAILED`, relay the reason verbatim.
   Do not finish the bump by hand.

## What it changes

- Each outdated pin moves to the newest stable release at least `--cooldown-days` old (default `3`),
  so a release still inside the dependency cool-down is never pinned.
- A Docker Hub image pinned by digest gets the digest of the new tag.
  When that digest cannot be found, the pin is left as it is and a `note:` says so.
- When a PyPI pin is bumped, a workflow's `UV_EXCLUDE_NEWER` date that is older than the cool-down cutoff
  (today minus `--cooldown-days`) moves to the cutoff.
  uv cannot install a release newer than that date, and a workflow that keys its uv cache on the date
  needs it to change before the new tool is fetched.
  The report lists each date that moves.
- A tracked Markdown file that repeats a bumped pin moves with it,
  so a documented command stays the one CI runs.
  Changelogs and release histories are left alone.
- With `--apply`, each repo gets a branch off its default branch,
  one commit with only the rewritten files, and one pull request.
  The pins are read again from the default branch, so a stale clone does not matter,
  and the previous checkout is restored afterwards.

## Options

Run the script with `--help` to see every option.
Flags you will most often need:

- `--apply`: open the pull requests. Without it, nothing is changed.
- `--repo NAME`: limit to a repo by directory name (`home` selects the home repo). Repeatable.
- `--current`: act on only the repo containing the working directory.
- `--tool NAME`: bump only this package or image, such as `ruff` or `rhysd/actionlint`. Repeatable.
- `--json`: emit machine-readable JSON instead of the human-readable report.

## Outcomes

Each repo with an outdated pin is assigned exactly one outcome:

- `UPDATED` — the pull request is open; its URL is shown.
- `WOULD_UPDATE` — dry run; the bumps listed would be made.
- `SKIPPED` — nothing was changed; the reason is shown:
  the repo is archived on GitHub,
  a pinned-tools pull request from an earlier run is still open (its URL is shown),
  uncommitted changes in a file to rewrite, no pin that could be rewritten,
  or no outdated pin left on the default branch.
- `FAILED` — a `git` or `gh` command failed.
  A commit or push that did not go through leaves no rewritten file and no local branch behind.
  When the push went through and only the pull request failed, the reason names the pushed branch.

The script exits `1` if any repo is `FAILED`.

## Note

This skill requires an authenticated `gh` CLI, for the dry run too, with permission to push,
and network access to `pypi.org`, `registry.npmjs.org`, and `hub.docker.com`.
