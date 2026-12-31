---
name: cut-release
description: >-
  Cut a release of a repo that publishes: pick the next version from the
  Conventional Commits since the last tag, move the changelog's Unreleased
  entries into a section for it, and, once that pull request is merged, create
  and push the signed vX.Y.Z tag that starts the release workflow.
  Use only when the user explicitly asks to cut, prepare, or tag a release.
  A remark that a release is due, or that changes are unreleased, is not that request.
argument-hint: "prepare [--version X.Y.Z | --bump LEVEL] [--apply] | tag [--version X.Y.Z] [--apply]"
---

# Cut a release

This skill is scripted and deterministic.
The model must not edit version headings in `CHANGELOG.md`, create a tag, or push one itself.
It writes the changelog entries when they are missing, and runs the script below for everything else.

Pushing a tag publishes: it starts the repo's `release.yml`,
and a `vX.Y.Z` tag can never be moved, deleted, or reused afterwards.
Run the `tag` step only on an explicit request to tag or release, for the version the user named or confirmed.

A release has two steps with a pull request between them.
Do one step per request unless the user asked for the whole release.

Paths below are relative to this skill's directory,
the base directory your harness reports when it loads the skill.

## Step 1: prepare

1. Run the script without `--apply` and read the plan:

   ```bash
   uv run --script scripts/cut_release.py prepare
   ```

   It picks the version from the commits since the latest `vX.Y.Z` tag:
   a breaking change is a major, `feat` a minor, `fix` a patch.
   Pass `--version X.Y.Z` when the user named one or the repo has no tag yet,
   or `--bump major|minor|patch` when the user named the level.
   Use one of them, and say so, where the repo's own rules number versions differently.

2. If it is `BLOCKED` because nothing is listed under `## [Unreleased]`,
   write the entries there from the commits since the last tag,
   in the Keep a Changelog groups the file already uses (`Added`, `Changed`, `Fixed`, and so on),
   for a reader who uses the project: what changed for them, not the commit subjects.
   Then run step 1 again.

3. Show the user the version and the section, then run the same command with `--apply`.
   It edits `CHANGELOG.md` and nothing else.

4. Open the release pull request with the `open-pr` skill:
   the one file `CHANGELOG.md`, on the branch and with the subject the script printed.
   Add any other file the repo's own rules say a release changes, such as a version in a manifest.

## Step 2: tag

After the release pull request is merged, which is its own request:

1. Run the script without `--apply` and read the plan:

   ```bash
   uv run --script scripts/cut_release.py tag
   ```

   It tags the head of the default branch on origin, whatever is checked out,
   with the newest version in that commit's `CHANGELOG.md`; pass `--version X.Y.Z` to name it.

2. If the plan is what the user asked for, run the same command with `--apply`.
   A signing prompt may appear; the user has to answer it.

3. Say that the tag is pushed and that the release workflow runs from it.
   Whether that workflow passed is the `check-pr` skill's kind of question, asked of the run, not of this script.

## Outcomes

Each run reports exactly one:

- `WOULD_PREPARE` / `PREPARED`: the version, how it was chosen, the branch and subject for the pull request,
  and the section, which `PREPARED` has written to `CHANGELOG.md`.
- `WOULD_TAG` / `TAGGED`: the tag, the commit, and the two `git` commands; `TAGGED` has run them.
- `BLOCKED`: a precondition failed and nothing was changed.
  Report every listed reason and stop, except for the empty `[Unreleased]` case in step 1.
  Never work around one: a version that is already tagged is never tagged again,
  and entries still under `[Unreleased]` on the default branch mean its head holds changes
  the version does not cover, so they need a release of their own.
- `FAILED`: a command failed after changes began.
  Relay the error text verbatim and what the report says was left behind.
  Do not retry by hand.

Exit codes: `0` for success or a dry run, `2` for `BLOCKED`, `1` for `FAILED`.

## Guarantees

Without `--apply` the script changes nothing in the work tree or on the remote; it does run `git fetch`.
`prepare` writes only `CHANGELOG.md` and never commits.
`tag` creates the tag with `git tag --sign`, never unsigned, pushes that one tag and nothing else,
and never moves, deletes, or overwrites a tag.
If the push fails it removes the local tag it made.
