# dep-hygiene

Eight scripted skills that keep dependencies current without skipping the three-day cool-down.
Each is deterministic: a script does the scanning, and the agent reports what it printed.

| Skill | What it does | Changes anything |
| ----- | ------------ | ---------------- |
| `check-cooldowns` | Reports where the dependency cool-down is missing or too short, on the machine and in repos | No |
| `check-pinned-tools` | Reports outdated GitHub Action SHAs, uv versions, `exclude-newer` dates, pre-commit revs, and tools pinned through `uvx`, `npx`, or `docker` | No |
| `check-stale-locks` | Reports which packages in each `uv.lock` would move on `uv lock --upgrade` | No |
| `check-dependabot-prs` | Reports whether each open Dependabot pull request is ready to merge | No |
| `refresh-uv-locks` | Refreshes stale `uv.lock` files and opens one pull request per repo | Opens pull requests |
| `update-uv-pins` | Bumps uv and `setup-uv` pins in workflows and Dockerfiles, one pull request per repo | Opens pull requests |
| `update-pinned-tools` | Bumps outdated `uvx`, `npx`, hook, and Docker Hub tool pins, one pull request per repo | Opens pull requests |
| `merge-dependabot-prs` | Merges the Dependabot pull requests whose verdict is `READY` | Merges pull requests |

## Scope

The six skills that read local files cover Ryan Spletzer's clones by default:
the home repo (`~`) and every repo under `~/git` whose `origin` belongs to `ryanspletzer`.
Pass `--current` to cover only the repo containing the working directory,
which is the mode to use in a cloud session or on a machine without that layout.
`--owner NAME` and `--git-root PATH` point the default scan somewhere else.
A linked worktree under `~/git` is not scanned as a repo of its own;
`--current` works inside one.

The two Dependabot skills query GitHub for every repo the owner has;
`--repo OWNER/NAME` limits them to one.

## Requirements

- [`uv`](https://docs.astral.sh/uv/) on `PATH`; the scripts are PEP 723 standalone scripts.
- An authenticated [`gh`](https://cli.github.com/) CLI for every skill except `check-cooldowns`,
  with permission to push and merge for the four that change something.
- `git`, with commit signing already working if the repo requires it.

## Layout

`lib/repo_discovery.py` is shared by the scripts, which import it by a path relative to their own file.
`lib/checkout.py` records the checkout a script must return to, whether a branch or a detached HEAD.
`lib/gh_rest.py` holds the REST fallbacks for a session that refuses GitHub's GraphQL API,
as a Claude Code cloud session does.
`lib/signing.py` checks that commit signing works before a script rewrites anything.
`refresh-uv-locks`, `update-pinned-tools`, and `merge-dependabot-prs` import a `check-` sibling the same way,
so the skills work only when the plugin is installed whole.

## Installation

In Claude Code, after adding the `ryanspletzer` marketplace:

```text
/plugin install dep-hygiene@ryanspletzer
```

For claude.ai and the other tools, see the [marketplace README](../../README.md#install).
