# pr-flow

Six scripted skills that take a change from the working tree to a merged pull request,
and a set of merged changes to a tagged release.
Each is deterministic: the agent writes the commit message and pull request body,
and a script does every `git` and `gh` step.

| Skill | What it does |
| ----- | ------------ |
| `open-pr` | Commits the files you name on a new or current branch, or takes the commits already made, pushes, and opens a pull request |
| `open-fleet-prs` | Runs one command in every local clone of your repos and opens a pull request in each repo it changed |
| `check-pr` | Reports a pull request's checks and, for each failed one, the failed step and the log around the error |
| `merge-pr` | Checks a pull request is ready, merges it with the method the repo allows, verifies, and syncs the local clone |
| `merge-fleet-prs` | Merges the pull request on one branch name in every local clone of your repos that has one open |
| `cut-release` | Picks the next version from the commits since the last tag, cuts the changelog section for it, and, after that pull request merges, pushes the signed tag |

## Requirements

- [`uv`](https://docs.astral.sh/uv/) on `PATH`; the scripts are PEP 723 standalone scripts with no dependencies.
- An authenticated [`gh`](https://cli.github.com/) CLI with permission to push and merge.
- `git`, with commit signing already working if the repo requires it.

In a Claude Code cloud session, which refuses GitHub's GraphQL API,
every skill falls back to the REST API through `gh api`;
`merge-pr --auto` is not available there.

## House rules

The scripts apply Ryan Spletzer's conventions in repos owned by `ryanspletzer`:
Conventional Commit subjects, `<type>/<kebab-slug>` branches, and merge commits only.
Pass `--owner NAME` to apply them to another owner's repos.
Where a repo's own rules add commit types, `open-pr --type NAME` adds each to the list it checks.
In any other repo `open-pr` skips the format checks and `merge-pr` uses the method the repo allows.
`open-fleet-prs` and `merge-fleet-prs` visit only the owner's repos, under `~/git` unless `--git-root PATH` says otherwise.

## Safety

- Every script that changes something is dry-run capable,
  and each reports exactly one outcome, per repo for the two fleet skills.
- `open-pr` stages only the named files and never force-pushes, stashes, or bypasses hooks or signing.
- `open-fleet-prs` works in a temporary worktree, so a clone's checkout and uncommitted work are never touched.
  Its dry run still runs the command, in that throwaway worktree.
- `check-pr` only reads: it never re-runs a job or changes the pull request.
- `merge-pr` never passes `--admin`, never retries with another method, and never rewrites a branch.
- `merge-fleet-prs` merges through `merge-pr`, one pull request per repo, and only with `--apply`.
- `cut-release` edits only `CHANGELOG.md`, and pushes only the one signed tag, each only with `--apply`.
  It never moves, deletes, or overwrites a tag, and never tags while entries are still unreleased.

## Layout

`open-fleet-prs` imports the `open-pr` script, `check-pr` the `merge-pr` script,
and `merge-fleet-prs` the `merge-pr` and `open-fleet-prs` scripts,
each by a path relative to its own file,
so the skills work only when the plugin is installed whole.

## Installation

In Claude Code, after adding the `ryanspletzer` marketplace:

```text
/plugin install pr-flow@ryanspletzer
```

For claude.ai and the other tools, see the [marketplace README](../../README.md#install).
