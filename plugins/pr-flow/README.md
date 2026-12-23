# pr-flow

Two scripted skills that take a change from the working tree to a merged pull request.
Both are deterministic: the agent writes the commit message and pull request body,
and a script does every `git` and `gh` step.

| Skill | What it does |
| ----- | ------------ |
| `open-pr` | Commits the files you name on a new or current branch, pushes, and opens a pull request |
| `merge-pr` | Checks a pull request is ready, merges it with the method the repo allows, verifies, and syncs the local clone |

## Requirements

- [`uv`](https://docs.astral.sh/uv/) on `PATH`; the scripts are PEP 723 standalone scripts with no dependencies.
- An authenticated [`gh`](https://cli.github.com/) CLI with permission to push and merge.
- `git`, with commit signing already working if the repo requires it.

## House rules

The scripts apply Ryan Spletzer's conventions in repos owned by `ryanspletzer`:
Conventional Commit subjects, `<type>/<kebab-slug>` branches, and merge commits only.
Pass `--owner NAME` to apply them to another owner's repos.
In any other repo `open-pr` skips the format checks and `merge-pr` uses the method the repo allows.

## Safety

- Both scripts are dry-run capable and report exactly one outcome.
- `open-pr` stages only the named files and never force-pushes, stashes, or bypasses hooks or signing.
- `merge-pr` never passes `--admin`, never retries with another method, and never rewrites a branch.

## Installation

In Claude Code, after adding the `ryanspletzer` marketplace:

```text
/plugin install pr-flow@ryanspletzer
```

For claude.ai and the other tools, see the [marketplace README](../../README.md#install).
