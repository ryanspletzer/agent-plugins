# agent-plugins

[![CI](https://github.com/ryanspletzer/agent-plugins/actions/workflows/ci.yml/badge.svg)](https://github.com/ryanspletzer/agent-plugins/actions/workflows/ci.yml)

Ryan Spletzer's plugin marketplace for AI coding agents.
One repository serves Claude (claude.ai, Claude Code, cloud sessions),
OpenAI Codex CLI, GitHub Copilot CLI, Cursor (Grok Build), and the Antigravity CLI.

## Plugins

| Plugin | What it adds | License |
| ------ | ------------ | ------- |
| [`pr-flow`](plugins/pr-flow/README.md) | Scripted pull request flow: open a PR from named files or from one command run in every repo, report why its checks fail, merge it once it is ready, and cut a release | Unlicense |
| [`house-baseline`](plugins/house-baseline/README.md) | House standards for GitHub repos and code: always-on rules, settings, rulesets, standard files, CI, and per-language tooling rules. In Claude Code, hooks check every shell command and block those that break the Python packaging, git staging and signing, and PowerShell module rules | Unlicense |
| [`dep-hygiene`](plugins/dep-hygiene/README.md) | Dependency hygiene checks and fixes: cool-downs, pinned tools, stale uv locks, uv pins, and Dependabot pull requests | Unlicense |
| [`security-hygiene`](plugins/security-hygiene/README.md) | Security alert triage across GitHub repos: open code scanning alerts and Dependabot alerts, most severe first | Unlicense |
| [`powershell-style`](plugins/powershell-style/README.md) | PowerShell best practices and style guidance, based on the PoshCode Practice and Style guide | CC BY-SA 4.0 |

## Install

The marketplace is named `ryanspletzer`.

### Claude (claude.ai, cloud sessions, Claude Code)

Add the marketplace to your claude.ai account:
open [claude.ai/customize/plugins](https://claude.ai/customize/plugins),
choose **Add > Add marketplace**, and enter `ryanspletzer/agent-plugins`.
Then turn on the plugins you want.
They load in chat and cloud sessions,
and sync to Claude Code in the terminal as `<plugin>@synced` the next time it starts.

To install in Claude Code only, without the account:

```text
/plugin marketplace add ryanspletzer/agent-plugins
/plugin install powershell-style@ryanspletzer
```

Use one of the two routes, not both, or the plugin loads twice.

### Codex CLI

```bash
codex plugin marketplace add ryanspletzer/agent-plugins
```

Then enable plugins from `/plugins` in the TUI.

### GitHub Copilot CLI

```bash
copilot plugin marketplace add ryanspletzer/agent-plugins
copilot plugin install powershell-style@ryanspletzer
```

### Cursor (Grok Build)

```bash
cursor-agent plugin marketplace add https://github.com/ryanspletzer/agent-plugins
```

Then install plugins from the Marketplace tab of `/plugin`.

### Antigravity CLI

`agy` has no third-party marketplaces, so install each plugin by its folder URL:

```bash
agy plugin install https://github.com/ryanspletzer/agent-plugins/tree/main/plugins/powershell-style
```

The install is a copy.
Re-run the command to pick up new commits.

## Layout

```text
.claude-plugin/marketplace.json   # catalog for Claude and Copilot CLI
.cursor-plugin/marketplace.json   # catalog for Cursor (Grok Build)
.agents/plugins/marketplace.json  # catalog for Codex
plugins/<name>/
├── plugin.json                   # portable Agent Plugins manifest (Codex, Copilot CLI)
├── .claude-plugin/plugin.json
├── .cursor-plugin/plugin.json
├── .antigravity-plugin/plugin.json
├── assets/icon.png
└── skills/<skill>/SKILL.md
tests/<name>/                     # pytest suites for a plugin's scripts
tests/<name>/evals/               # skill eval cases, run by `make eval`
tests/marketplace/                # checks that the catalogs and manifests agree
```

Tests live outside the plugin directories so installs do not carry them.

## Local development

`make check` runs ruff, the pytest suites, markdownlint, and `claude plugin validate`.
`make eval` checks, against a model on your own Claude login, that each skill loads when it should;
it is not part of `make check`.

Load a plugin from the working tree, without installing:

```bash
claude --plugin-dir ~/git/agent-plugins/plugins/powershell-style
```

## Contributing

This repository is public for reference only.
Outside issues are closed automatically,
and pull request creation is limited to collaborators.
Feel free to fork it.

## License

The repository is released under [the Unlicense](LICENSE).
Each plugin directory carries its own `LICENSE` file, so the terms travel with an install.
`plugins/powershell-style` is CC BY-SA 4.0, matching the PoshCode guide it derives from;
the others repeat the Unlicense.
