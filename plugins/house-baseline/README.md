# house-baseline

Ryan Spletzer's house standards, as three skills an agent reads before it sets up or changes a repo.

| Skill | What it covers |
| ----- | -------------- |
| `repo-baseline` | GitHub repo settings, the `protect-main` ruleset, security features, standard files, CI layout, Dependabot, and releases, with scripts that audit drift and apply the settings |
| `house-rules` | The always-on rules, for sessions that do not load the global agent instructions: Markdown style, git workflow, GitHub Actions hardening, Python packaging with uv, and PowerShell module management |
| `code-baseline` | Per-language tooling rules for Python, TypeScript, shell, PowerShell, C#, and YAML, the three-day dependency cool-down, and a scaffold for the Python configuration |

Each skill is a short entry point plus reference files, so an agent loads only the topic in hand.
Templates live in each skill's `assets/` directory.

## Requirements

- [`uv`](https://docs.astral.sh/uv/) on `PATH`, for the scripts.
- An authenticated [`gh`](https://cli.github.com/) CLI.
  `check_repo_baseline.py` only reads;
  `apply_repo_baseline.py --apply` needs admin rights on the repo it changes.

## Scope

The baselines describe repos owned by `ryanspletzer` and are opinionated on purpose.
They do not apply to forks or to other people's repos.
`house-rules` holds a verbatim copy of the global agent instructions (`~/.agents/AGENTS.md` in the home repo),
which stay the source of truth.
A session that already has those instructions loaded follows them and ignores the copy.

## Safety

- `check_repo_baseline.py` is read-only.
- `apply_repo_baseline.py` is a dry run unless `--apply` is passed,
  prints the exact `gh api` commands first, and never changes an existing ruleset.
- `scaffold.py` is a dry run unless `--apply` is passed and never overwrites existing configuration.

## Installation

In Claude Code, after adding the `ryanspletzer` marketplace:

```text
/plugin install house-baseline@ryanspletzer
```

For claude.ai and the other tools, see the [marketplace README](../../README.md#install).
