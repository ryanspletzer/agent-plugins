# agent-plugins

A multi-plugin marketplace of agent skills.
It targets Claude (claude.ai and Claude Code), Codex CLI, Copilot CLI,
Cursor (Grok Build), and the Antigravity CLI.

## Layout

- `.claude-plugin/marketplace.json` — the catalog Claude, Codex CLI, and Copilot CLI read.
  The marketplace name is `ryanspletzer`.
- `.cursor-plugin/marketplace.json` — the same catalog in Cursor's format.
- `plugins/<name>/` — one directory per plugin, each with three manifests
  (`.claude-plugin/plugin.json`, `.cursor-plugin/plugin.json`, `.antigravity-plugin/plugin.json`)
  and its components (`skills/<skill>/SKILL.md`).
- `tests/<name>/` — pytest suites for a plugin's scripts, kept outside the plugin so installs stay lean.
- `ruff.toml`, `Makefile` — one Python lint config and the verification targets.
- `.github/workflows/ci.yml` — markdownlint, actionlint, ruff, pytest, and manifest consistency checks.
- `.github/workflows/close-outside-contributions.yml` — closes outside issues; the repo is closed to contributions.
  It is a byte-for-byte copy of the `repo-baseline` asset, so change the asset and copy it here.

## Commands

- Everything: `make check`.
- Lint and format check: `make lint`.
- Tests: `make test`.
- Markdown: `make docs`.

## Conventions

- Skill scripts are PEP 723 standalone scripts run with `uv run --script`, with no dependencies where possible.
  A script may import only from its own plugin directory,
  because each tool installs a plugin as a self-contained copy.

- All Markdown must pass `markdownlint-cli2` (config in `.markdownlint.yaml`):
  `npx --yes markdownlint-cli2@0.24.2 "**/*.md" "#node_modules"`.
- Use semantic line breaks (one sentence per line).
- Adding a plugin means adding its directory and an entry in both marketplace files.
  CI fails when the two catalogs list different plugins or a listed plugin lacks a manifest.
- Keep a plugin's three manifests consistent with each other when changing its name or version.
- The Claude manifest carries no `version`, so Claude Code tracks the commit;
  the Antigravity and Cursor manifests carry one because their validators expect it.
- Skills reference their bundled files by path relative to the skill directory,
  never by an absolute or home-relative path, so they work wherever a tool installs them.
- Code shared by several skills of one plugin lives in that plugin's `lib/` directory,
  and scripts import it by a path relative to their own file;
  nothing imports across plugins, because each tool installs a plugin as a self-contained copy.
- A plugin derived from differently licensed material carries its own `LICENSE`;
  everything else falls under the root Unlicense.
- `plugins/house-baseline/skills/house-rules/SKILL.md` is the source of truth for the house rules;
  the home repo's `~/.agents/AGENTS.md` only points to it, so change the rules here.
- `AGENTS.md` is the only agent-instruction file; do not add a `CLAUDE.md`.

## House-rule exceptions

- No `CHANGELOG.md`, release tags, or `release.yml` (2026-12-22):
  installs track the commit rather than a published version.
  The Claude manifests carry no `version`, so Claude Code updates on every new commit,
  and no plugin here is depended on by a version range, the one case that needs tags.
  Revisit if a plugin gains dependents or a tool starts needing versioned releases.
