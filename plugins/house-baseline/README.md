# house-baseline

Ryan Spletzer's house standards, as three skills an agent reads before it sets up or changes a repo.

| Skill | What it covers |
| ----- | -------------- |
| `repo-baseline` | GitHub repo settings, the `protect-main` ruleset, security features, standard files, CI layout, Dependabot, and releases, with scripts that place the standard files, audit drift, and apply the settings |
| `house-rules` | The rules for every change: Markdown style, git workflow, GitHub Actions hardening, scripted work, Python packaging with uv, and PowerShell module management |
| `code-baseline` | Per-language tooling rules for Python, TypeScript, shell, PowerShell, C#, YAML, and Dockerfiles, the three-day dependency cool-down, and a scaffold for the Python configuration |

Each skill is a short entry point plus reference files, so an agent loads only the topic in hand.
Templates live in each skill's `assets/` directory.

## Enforcement hooks

In Claude Code the plugin also runs nine hooks before every shell command.
Each blocks one way of breaking a rule in `house-rules` that leaves no room for judgment
(Python packaging, git staging, signing and git hooks, PowerShell modules) and names what to do instead,
so the rules hold in a session that never loaded the skill, including a cloud session.

| Hook | Blocks |
| ---- | ------ |
| `check-pip-install.py` | `pip install`, in favor of `uv pip install`, `uv add`, or `uv tool install` |
| `check-pipx.py` | `pipx`, in favor of `uvx` or `uv tool install` |
| `check-uv-venv.py` | `python -m venv` and `virtualenv`, in favor of `uv venv` |
| `check-uv-pytest.py` | bare `pytest`, in favor of `uv run pytest` |
| `check-uv-cooldown.py` | `uvx`, `uv tool`, `uv run --with`, and `uv pip install` without `--exclude-newer "3 days"` |
| `check-python-script.py` | a script file run with bare `python`, in favor of `uv run`; `-c`, stdin, `-m`, a venv's interpreter, and the hooks themselves pass |
| `check-git-bypass.py` | `--no-verify`, `--no-gpg-sign`, `git commit -n`, a `-c` or `git config` change that turns signing off or moves `core.hooksPath`, and `SKIP=` on a commit |
| `check-git-staging.py` | `git add -A`, `-u`, `.`, and the like, and `git commit -a`, in favor of naming each file |
| `check-psresourceget.py` | the legacy PowerShellGet cmdlets in a `pwsh` command, in favor of the PSResourceGet ones |

The hooks only block or stay silent; they never approve a command.
A blocked command is one the agent ran: a person at the shell is not affected.
Two house rules have no hook because they depend on whose repo it is:
the merge method, and pushing to a default branch.
They need `python3` on `PATH` and use only the standard library.
Other tools do not load them from the plugin.

## Requirements

- [`uv`](https://docs.astral.sh/uv/) on `PATH`, for the scripts.
- An authenticated [`gh`](https://cli.github.com/) CLI.
  `check_repo_baseline.py` only reads;
  `apply_repo_baseline.py --apply` needs admin rights on the repo it changes.

## Scope

The baselines describe repos owned by `ryanspletzer` and are opinionated on purpose.
A repo's own `AGENTS.md` can extend or override a house rule.
In forks and other people's repos the project's conventions apply instead,
apart from the machine-level rules and three hard limits;
`house-rules` says how each case combines.
`house-rules` is the source of truth for the house rules.
The global agent instructions in the home repo (`~/.agents/AGENTS.md`) only point to it,
so the rules live in one place and reach every session that has this plugin.

## Safety

- `check_repo_baseline.py` is read-only.
- `apply_repo_baseline.py` is a dry run unless `--apply` is passed,
  prints the exact `gh api` commands first, and changes or deletes an existing ruleset
  only when `--fold-ruleset` names one to merge into `protect-main`
  or `--replace-checks` sets the checks `protect-main` requires.
- `scaffold.py` is a dry run unless `--apply` is passed and never overwrites existing configuration.
- `scaffold_repo.py` and `scaffold_devcontainer.py` are dry runs unless `--apply` is passed,
  and create only files the repo lacks.

## Installation

In Claude Code, after adding the `ryanspletzer` marketplace:

```text
/plugin install house-baseline@ryanspletzer
```

For claude.ai and the other tools, see the [marketplace README](../../README.md#install).
