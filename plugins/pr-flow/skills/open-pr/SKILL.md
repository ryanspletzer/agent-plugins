---
name: open-pr
description: >-
  Open a GitHub pull request: commit named files with uncommitted changes
  on a new or current branch and push, or push a branch whose commits are already made.
  Use only when the user explicitly asks to open a pull request, with or without a commit first.
argument-hint: "[--draft] [--branch NAME] file ... | --no-commit"
---

# Open a pull request

This skill is scripted and deterministic.
The model must not drive git or run `gh pr create` itself.
It writes the commit message and pull request body, names the files,
and runs the script below.
When the commits are already made, see "Commits already made".

Companion to the `merge-pr` skill:
this gets a change into a pull request, that lands it.
Reviewing the change is a separate step.

Paths below are relative to this skill's directory,
the base directory your harness reports when it loads the skill.

## House rules

The script checks these in repos the house owner owns (`--owner`, default `ryanspletzer`);
elsewhere follow that project's conventions.

- Branch: `<type>/<kebab-slug>`, where `<type>` is a Conventional Commit type (`feat`, never `feature`).
- Commit subject: `<type>(<optional scope>): <subject>`,
  imperative, lower case, no trailing period, at most 72 characters.
- Commit body: says why, wrapped at 72.

Where the repo's own rules add commit types, pass each one with `--type`,
such as `--type post --type page`;
the rest of the format is still checked.
Pass `--no-house-rules` only where the repo replaces the format itself, and say so.

## Steps

1. Write two files in a scratch or temp directory, outside the work tree:

   - The commit message: subject, blank line, body, following the house rules,
     and ending with any attribution lines the session requires.
     The subject is also the pull request title.
   - The pull request body in Markdown: what changed, why, and how it was verified,
     ending with any attribution line the session requires.

2. Name every file to commit explicitly.
   Nothing else is staged.

3. Run without `--apply` and read the plan:

   ```bash
   uv run --script scripts/open_pr.py \
     --branch TYPE/kebab-slug --message-file MSG --pr-body-file BODY FILE ...
   ```

   Pass `--branch` on the default branch and omit it on any other.
   Pass `--draft` only while the work is incomplete or when the user asks.
   Run the script with `--help` for the other options.

4. If the plan is what the user asked for, run the same command with `--apply`.
   A commit-signing prompt may appear; the user has to answer it.

5. Relay the outcome, with its notes:

   - `OPENED`: a new pull request is open.
     Give the URL.
   - `UPDATED`: the commit was pushed to the branch's existing pull request.
     Give the URL.
   - `WOULD_OPEN` / `WOULD_UPDATE`: dry run; shows the exact `git` and `gh` commands.
   - `BLOCKED`: a precondition failed and nothing was changed.
     Report every listed reason and stop.
   - `FAILED`: a `git` or `gh` command failed after changes began.
     Relay the error text verbatim and what was left behind.
     Do not retry by hand.

Exit codes: `0` for success or a dry run, `2` for `BLOCKED`, `1` for `FAILED`.

## Commits already made

When the work is committed and the user asks only for the pull request,
pass `--no-commit` on the branch that holds the commits.
The script makes no commit: it pushes the branch and opens the pull request.

Write only the pull request body file, and give the title in `--title`,
a Conventional Commit subject that covers the whole branch:

```bash
uv run --script scripts/open_pr.py \
  --no-commit --title "TYPE: subject" --pr-body-file BODY
```

Steps 3 to 5 apply as they are, with these differences:

- No `FILE`, `--message-file`, or `--branch` is given.
- Uncommitted changes stay where they are, and a `note:` line lists them.
- `UPDATED` means the commits were pushed to the branch's existing pull request.
- It is `BLOCKED` on the default branch, when the branch has no commits the default branch lacks,
  when origin's copy of the branch has commits the local one does not,
  and when the pull request is open and already has every commit.

## Sessions without GraphQL

A Claude Code cloud session refuses GitHub's GraphQL API, which `gh repo view`, `gh pr list`, and `gh pr create` use.
The script notices the refusal and does those steps over the REST API through `gh api`.
It says so in a `note:` line, and the commands it reports show the `gh api` call instead of `gh pr create`.

## Guarantees

The script never passes `--no-verify` or `--no-gpg-sign`, never force-pushes,
never stashes or discards changes, and never moves the default branch.
