# security-hygiene

Scripted skills for triaging the security alerts GitHub raises on a set of repos.
Each is deterministic: a script does the reading, and the agent reports what it printed.

| Skill | What it does | Changes anything |
| ----- | ------------ | ---------------- |
| `check-code-scanning-alerts` | Reports every open code scanning alert, CodeQL's included, most severe first, and the repos with no analysis | No |

## Scope

The skill queries GitHub for every repo the owner has that is not archived, forks excluded;
it needs no local clones.
`--repo OWNER/NAME` limits it to one repo, `--owner NAME` points it at another owner,
and `--include-forks` adds the forks.

Whether code scanning should be on in a repo is not this plugin's question:
the `repo-baseline` skill of the `house-baseline` plugin checks that.

## Requirements

- [`uv`](https://docs.astral.sh/uv/) on `PATH`; the scripts are PEP 723 standalone scripts.
- An authenticated [`gh`](https://cli.github.com/) CLI that can read the repos' security alerts.

## Installation

In Claude Code, after adding the `ryanspletzer` marketplace:

```text
/plugin install security-hygiene@ryanspletzer
```

For claude.ai and the other tools, see the [marketplace README](../../README.md#install).
