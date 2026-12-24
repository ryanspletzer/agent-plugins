---
name: merge-fleet-prs
description: >-
  Merge the pull request on one branch name in every local clone of the
  owner's GitHub repos that has one open, such as the pull requests an
  open-fleet-prs run opened. Checks each for readiness, merges with a merge
  commit, verifies, and syncs the clone. Use only when the user explicitly
  asks to merge a fleet-wide set of pull requests and names the branch or
  the rollout.
argument-hint: "--branch NAME [--apply] [--repo NAME ...] [--no-wait] [--keep-branch]"
---

# Merge fleet pull requests

This skill is scripted and deterministic.
The model must not loop over the repos, run `gh pr merge`, or drive git itself.
It runs the script below and reports its output.

Companion to the `open-fleet-prs` skill:
that one opens a pull request on the same branch in many repos, this one lands them.
One pull request is the `merge-pr` skill.

Merging is outward-facing and hard to undo.
Run this skill only on an explicit request to merge a fleet rollout,
and only for the branch the user named or the rollout they pointed at.
Never guess a branch name.

Paths below are relative to this skill's directory,
the base directory your harness reports when it loads the skill.

## How it works

The script visits every clone directly under the git root (`--git-root`, default `~/git`)
whose `origin` belongs to the owner (`--owner`, default `ryanspletzer`),
and asks GitHub for the pull request whose head is `--branch`.
An open one is handed to the `merge-pr` script,
so readiness, the merge commit, the verification, and the local sync are the same as for one pull request.

Repos are independent:
one that is `BLOCKED` or `FAILED` does not stop the others.
Pending checks are waited for, one pull request at a time, up to `--timeout` seconds each;
pass `--no-wait` to report them as a blocker instead.

## Steps

1. Run without `--apply` and read the plan:

   ```bash
   uv run --script scripts/merge_fleet_prs.py --branch TYPE/kebab-slug
   ```

   Pass `--repo NAME` (repeatable) to limit the run to some clones by directory name.
   Run the script with `--help` for the other options.

2. Show the user which pull requests would merge and which are blocked, and why.
   Only when they confirm, run the same command with `--apply`.

3. Relay each repo's outcome:

   - `MERGED`: merged and verified on GitHub.
     Report the short SHA and the local-clone lines.
   - `WOULD_MERGE`: dry run; the pull request is ready, or will be once its pending checks pass.
   - `BLOCKED`: a precondition stopped this pull request before any merge attempt.
     Report every listed reason.
     Do not fix them unasked, do not update the branch, and do not change repo settings.
   - `FAILED`: the merge was attempted and did not land, or `gh` errored.
     Relay the error text verbatim.
     Do not retry by hand.
   - `SKIPPED`: the repo was left alone, for the reason shown
     (not the owner's, no pull request on the branch, or it is already merged or closed).

   `BLOCKED` alone on the first line means the run as a whole could not start and no repo was visited.
   Report every listed reason and stop.

Exit codes: `1` if any repo is `FAILED`; otherwise `2` if the run or any repo is `BLOCKED`; otherwise `0`.

## Running it again

A repo whose pull request is already merged is `SKIPPED`.
So after whatever blocked some pull requests is fixed,
the same command picks up only the ones still open.

## Guarantees

Everything the `merge-pr` script guarantees holds for each pull request:
no `--admin`, no retry with a different method, merge commits only in the owner's repos,
no auto-merge, and no force-push, rebase, or reset.
The script merges only a pull request whose head branch is `--branch` in the owner's own repo,
never one from a fork,
and refuses a long-lived branch name such as `main`.
Local sync never stashes or discards uncommitted changes.
