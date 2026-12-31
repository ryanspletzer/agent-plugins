# agent-plugins

A multi-plugin marketplace of agent skills.
It targets Claude (claude.ai and Claude Code), Codex CLI, Copilot CLI,
Cursor (Grok Build), and the Antigravity CLI.

## Layout

- `.claude-plugin/marketplace.json` — the catalog Claude and Copilot CLI read.
  The marketplace name is `ryanspletzer`.
- `.cursor-plugin/marketplace.json` — the same catalog in Cursor's format.
- `.agents/plugins/marketplace.json` — the same catalog in Codex's format.
  Codex falls back to the Claude catalog only when this one is absent.
- `plugins/<name>/` — one directory per plugin, each with four manifests:
  the portable [Agent Plugins](https://agent-plugins.org) `plugin.json` at its root, which Codex and Copilot CLI read,
  and `.claude-plugin/plugin.json`, `.cursor-plugin/plugin.json`, and `.antigravity-plugin/plugin.json`.
  Beside them sit its icon (`assets/icon.png`) and its components (`skills/<skill>/SKILL.md`).
- `plugins/house-baseline/hooks/` — the enforcement hooks Claude Code runs before each shell command,
  and `claude-code.json`, the config that wires them.
- `tests/<name>/` — pytest suites for a plugin's scripts, kept outside the plugin so installs stay lean.
- `tests/<name>/evals/` — skill eval cases for the plugin, one directory per case, run by `make eval`.
- `tests/marketplace/` — checks that the catalogs and manifests agree with each other,
  and that each plugin's license and skills are in order.
- `tests/repo/` — checks on this repo's own files, such as the hook pins matching the `Makefile`.
- `ruff.toml`, `Makefile` — one Python lint config and the verification targets.
- `.pre-commit-config.yaml` — the git hooks, run by prek before each commit
  (`prek install --allow-missing-config` once per clone).
  Each tool is pinned to the version the `Makefile` runs; `tests/repo` fails when the two differ.
- `.github/workflows/ci.yml` — markdownlint, actionlint, zizmor, typos, a betterleaks history scan,
  ruff, pytest, and `claude plugin validate`.
- `.github/workflows/close-outside-contributions.yml` — closes outside issues; the repo is closed to contributions.
  It is a byte-for-byte copy of the `repo-baseline` asset, so change the asset and copy it here.

## Commands

- Everything: `make check`.
- Lint and format check: `make lint`.
- Tests: `make test`.
- Markdown: `make docs`.
- Workflow audit: `make audit` (zizmor, config in `.github/zizmor.yml`).
- Spelling: `make spell` (typos, config in `.typos.toml`).
- Secret scan of the git history: `make secrets` (betterleaks).
- Plugin validation: `make validate` (Claude Code's validator, pinned in the `Makefile`).
- Skill evals: `make eval` (`claude plugin eval`).
  It runs each case several times against a model on your own Claude login,
  so it is not part of `make check` and CI does not run it.
- Antigravity's validator: `make validate-agy`.
  It needs `agy` on `PATH` and is not part of `make check`, because CI has no pinned way to install it.

## Conventions

- Skill scripts are PEP 723 standalone scripts run with `uv run --script`, with no dependencies where possible.
  A script may import only from its own plugin directory,
  because each tool installs a plugin as a self-contained copy.

- Hook scripts are the exception: they are plain `python3`, standard library only,
  because they run on every tool call and must keep working when uv does not.
- A plugin's Claude Code hook config is named in `.claude-plugin/plugin.json` (`hooks`)
  and is never `hooks/hooks.json` or a root `hooks.json`.
  Codex and Cursor read the first and Antigravity the second, each in its own format,
  so a default name would hand one tool's config to another.
- `plugins/house-baseline/hooks/` is the source of truth for the enforcement hooks.
  Codex, Cursor, and Antigravity do not load them from the plugin and run them from `~/.agents/hooks`;
  the home repo's `sync-agent-plugins` skill copies them there, so change a hook here and run that skill.
- All Markdown must pass `markdownlint-cli2` (config in `.markdownlint.yaml`):
  `npx --yes markdownlint-cli2@0.25.0 "**/*.md" "#node_modules"`.
- Use semantic line breaks (one sentence per line).
- Adding a plugin means adding its directory and an entry in all three marketplace files.
  `tests/marketplace` fails when the catalogs list different plugins or a listed plugin lacks a manifest.
- Keep a plugin's four manifests consistent with each other when changing its name, description, or keywords;
  a catalog entry's `description` and `tags` repeat the manifest's `description` and `keywords`.
- The portable and Claude manifests carry no `version`, so Claude Code tracks the commit;
  the Antigravity and Cursor manifests carry one because their validators expect it.
  Codex reports a portable manifest without a version as `1.0.0` and still refreshes on `codex plugin add`.
- The portable manifest's schema is closed: tool-specific fields go in that tool's own manifest.
  Antigravity warns that the root `plugin.json` is shadowed by its own; that warning is expected.
- A plugin's `assets/` directory holds only `icon.png`, a square PNG of at least 512 px.
  Agent Plugins reserves the directory, so skill templates stay under the skill's own `assets/`.
- Skills reference their bundled files by path relative to the skill directory,
  never by an absolute or home-relative path, so they work wherever a tool installs them.
- Code shared by several skills of one plugin lives in that plugin's `lib/` directory,
  and scripts import it by a path relative to their own file;
  nothing imports across plugins, because each tool installs a plugin as a self-contained copy.
- Every plugin carries its own `LICENSE`, because an install copies only the plugin's directory.
  It is a copy of the root Unlicense, unless the plugin derives from differently licensed material.
- A skill whose description limits when it loads ("use only when the user explicitly asks")
  has an eval case that must load it and one that must not.
  Run `make eval` after changing a skill's `name` or `description`, and say in the pull request what it reported.
  A case's graders carry `arm: both`, and its `plugins` entry names the plugin whose `tests/` directory it is in.
- A plugin's `name` never changes once published, because installs are keyed on it.
  Where a rename cannot be avoided, add `"old-name": "new-name"` to a top-level `renames` map
  in `.claude-plugin/marketplace.json`, which moves Claude Code installs, and never reuse the old name.
- A skill directory holds only `SKILL.md`, `scripts/`, `references/`, and `assets/`,
  and its `SKILL.md` stays under 20,000 bytes, the length Claude Code keeps of a skill after a compaction.
  Notes and test scenarios for developing a skill go under `tests/`.
- `plugins/house-baseline/skills/house-rules/SKILL.md` is the source of truth for the house rules;
  the home repo's `~/.agents/AGENTS.md` only points to it, so change the rules here.
- `AGENTS.md` is the only agent-instruction file; do not add a `CLAUDE.md`.

## House-rule exceptions

- No `CHANGELOG.md`, release tags, or `release.yml` (2026-12-22):
  installs track the commit rather than a published version.
  The Claude manifests carry no `version`, so Claude Code updates on every new commit,
  and no plugin here is depended on by a version range, the one case that needs tags.
  Revisit if a plugin gains dependents or a tool starts needing versioned releases.
