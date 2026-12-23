---
name: open-fleet-prs
description: >-
  Run one command in every local clone of the owner's GitHub repos and open a pull request
  in each repo the command changed.
  Use only when the user explicitly asks to roll a change out across their repos as pull requests.
argument-hint: "[--draft] [--repo NAME] --branch NAME -- command ..."
---

# Open fleet pull requests

This skill is scripted and deterministic.
The model must not loop over the repos, drive git, or run `gh pr create` itself.
It writes the command, the commit message, and the pull request body,
and runs the script below.

Companion to the `open-pr` skill:
that one publishes edits already made in one work tree,
this one makes the same change in many repos.
Merging the resulting pull requests is the `merge-pr` skill, one at a time.

Paths below are relative to this skill's directory,
the base directory your harness reports when it loads the skill.

## How it works

The script visits every clone directly under the git root (`--git-root`, default `~/git`)
whose `origin` belongs to the owner (`--owner`, default `ryanspletzer`).
Forks and archived repos are skipped, and so is the home-folder repo, which is not under the git root.

For each repo it fetches the default branch
and checks the fetched tip out into a temporary worktree outside the clone.
The command runs with that worktree as its working directory.
The clone's own checkout, index, and uncommitted work are never touched,
so it does not matter which branch a clone is on or whether it is dirty.

The command is the change.
It must be idempotent and must exit `0` in a repo it has nothing to do in:
a repo the command leaves unchanged gets no branch and no pull request.

- The worktree is a fresh checkout: ignored and untracked files of the clone
  (`.venv`, `node_modules`, local settings) are not there.
- Every change the command leaves is committed, new files included, except what `.gitignore` ignores.
- Give paths outside the repo as absolute paths; a relative path resolves inside the worktree.
- For anything beyond a one-line command, write a script in a scratch directory and pass its absolute path.
- The command runs in a dry run too.
  Whatever it does outside its working directory is not undone.

## Steps

1. Write the command, or a script for it, and try it in one repo's work tree if that is cheap.

2. Write two files in a scratch or temp directory:

   - The commit message: subject, blank line, body, following the house rules,
     and ending with any attribution lines the session requires.
     The subject is also the title of every pull request.
   - The pull request body in Markdown: what changed, why, and how it was verified,
     ending with any attribution line the session requires.
     Every pull request gets the same body, so do not name one repo in it.

3. Run without `--apply` and read the plan:

   ```bash
   uv run --script scripts/open_fleet_prs.py \
     --branch TYPE/kebab-slug --message-file MSG --pr-body-file BODY -- COMMAND ARG ...
   ```

   Everything after `--` is the command and its arguments; no shell reads it.
   For a pipeline or a glob, pass `sh -c '...'`.
   Pass `--repo NAME` (repeatable) to limit the run to some clones by directory name.
   Run the script with `--help` for the other options.

4. Show the user which repos would get a pull request and which files change in each.
   Only when they confirm, run the same command with `--apply`.
   A commit-signing prompt may appear; the user has to answer it.

5. Relay each repo's outcome:

   - `OPENED`: a pull request is open.
     Give the URL.
   - `WOULD_OPEN`: dry run; the command changed the listed files.
   - `UNCHANGED`: the command changed nothing, so nothing was opened.
   - `SKIPPED`: the repo was left alone, for the reason shown
     (not the owner's, a fork, archived, or the branch already exists).
   - `FAILED`: the command exited non-zero, or a `git` or `gh` step failed.
     Relay the error text verbatim and what was left behind.
     Do not retry by hand.

   `BLOCKED` means the run as a whole could not start and no repo was visited.
   Report every listed reason and stop.

Exit codes: `0` for success or a dry run, `2` for `BLOCKED`, `1` when any repo is `FAILED`.

## Running it again

A repo where the branch already exists, locally or on origin, is `SKIPPED`.
So after fixing whatever made some repos fail,
the same command picks up only the repos that have no branch yet.
To redo a repo, delete its branch first; the script never does.

## Sessions without GraphQL

A Claude Code cloud session refuses GitHub's GraphQL API, which `gh repo view`, `gh pr list`, and `gh pr create` use.
The script notices the refusal and does those steps over the REST API through `gh api`.
Such a session holds one clone, not the fleet under `~/git`,
so the skill is still meant for the user's own machine.

## Guarantees

The script never passes `--no-verify` or `--no-gpg-sign`, never force-pushes,
never commits to or moves a default branch, never merges,
and never changes a clone beyond fetching its default branch and adding the new branch.
With `--apply` the new local branch stays in the clone after the worktree is removed.
