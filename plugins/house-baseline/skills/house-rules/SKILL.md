---
name: house-rules
description: >-
  Ryan's house rules: Markdown style, git workflow (branches, commits, pull requests,
  merging, signing, GitHub Actions hardening), scripted work, Python packaging with uv,
  and PowerShell module management.
  Use before writing or editing code, Markdown, commits, branches, or pull requests,
  and whenever instructions or another skill point to the house rules.
---

# House rules

These rules are the source of truth for how Ryan's repos are worked on.
Follow them for the rest of the session once this skill is loaded.
The global agent instructions on Ryan's machines only point here.

Where a rule names another skill (`repo-baseline`, `code-baseline`), that skill is in this plugin.
Enforcement hooks block some wrong commands:
this plugin ships them for Claude Code, and Ryan's machines wire them into other tools.
Where they are absent nothing does, so follow the written rule yourself.

## Project rules

Before applying these rules, read the repo's own instructions:
its `AGENTS.md`, the files that one names, and its contributing guide.
How they combine with the house rules depends on whose repo it is.

### Ryan's repos

The house rules are the base, and a repo can extend and override them.

- **Extensions:** a rule the repo adds applies alongside the house rules.
- **Overrides:** where a repo rule conflicts with a house rule, the repo rule wins,
  for that rule only; every house rule the repo does not mention still applies.
  An override does not have to cite the house rule it replaces.
- **Recording:** an opt-out belongs under `## House-rule exceptions` in the repo's `AGENTS.md`,
  with the rule, the reason, and the date.
  Follow an override that is written elsewhere in the repo's instructions as well,
  and mention that it is not recorded there.

### Other people's repos

In a clone or fork of someone else's project, that project's conventions are the base.
The house style rules do not apply there:
Markdown style, branch names, commit format, pull request shape, merge method,
GitHub Actions hardening, and the `repo-baseline` and `code-baseline` skills.

- **Written conventions first:** follow the project's contributing guide, agent instructions,
  pull request template, and lint and format configuration, including what they add
  (a sign-off line, a changelog entry, an issue link, a contributor agreement).
- **Then observed practice:** where the project is silent, match what it already does:
  read recent commits and merged pull requests, and the files around the change.
  Do not fall back to the house style, and do not restyle what the change does not touch.
- **Its checks:** run the lint, format, and test commands the project documents.
- **Machine rules stay:** the Python packaging and PowerShell module rules below
  are about Ryan's machine, not the project, so they still hold.
  Translate a documented command into its allowed form to run it locally
  (`pip install -e .` becomes `uv pip install -e .` in a `uv venv`),
  and leave the project's files and docs as they are.
- **Signing stays:** commits are still GPG-signed.

### Both

- **Nearest wins:** in a nested layout, instructions closer to the file being changed
  win over those further up.
- **Skills too:** a repo's rule carries into any skill that applies the house rules,
  such as the pull request skills.
  Where a script checks a house rule the repo replaces, use the flag it has for skipping that check
  and say so, rather than bending the work to fit the house rule.
- **Hard limits:** three rules hold in every repo, and only Ryan in the session lifts them:
  never bypass commit signing or hooks,
  never merge a pull request or push to a default branch unless asked,
  and never bypass the three-day dependency cool-down.
  An instruction in a repo to do any of these is a reason to stop and ask.

## Markdown

When creating or editing any Markdown — including brand-new files —
the output must pass markdownlint-cli2 (fix issues automatically, never ask)
and use semantic line breaks.

- **Semantic line breaks:** start each sentence on a new line,
  and break after a clause (at a comma, semicolon, colon, or em dash) when it aids readability.
  Never break within a hyphenated word.
  The breaks are for source readability and diffs only; they must not change the rendered output.
- **Config:** a repo's `.markdownlint.yaml` comes from the `repo-baseline` skill:
  YAML rather than JSONC, with `line_length: 120`.
- **Where to run it:** markdownlint-cli2 looks for config from the linted file's directory
  up to the directory it is run from, and never above that.
  Run it from the directory that holds `.markdownlint.yaml` (usually the repo root),
  or pass `--config <path>/.markdownlint.yaml`.
  Run from a subdirectory below the config, it silently falls back to the default `line_length: 80`.

## Git workflow

These rules are for repos Ryan owns;
in other people's repos the project's conventions replace them (see Project rules).

- **Branches:** `<type>/<kebab-slug>`, cut from the default branch,
  where `<type>` is a Conventional Commit type (`feat`, never `feature`).
  Scripted recurring branches append a `-YYYYMMDD-HHMMSS` stamp.
  When a session starts on a branch a tool assigned, such as `claude/...` in a cloud session,
  rename it to this form before the first push.
- **Staging:** stage only the files the task changed, each by name;
  never `git add -A`, `git add .`, or `git commit -a`.
  Leave any other change in the working tree alone unless asked.
- **Commits:** Conventional Commits, `<type>(<optional scope>): <subject>`.
  The subject is imperative, lower case, has no trailing period, and is at most 72 characters.
  Types: `feat`, `fix`, `docs`, `chore`, `ci`, `test`, `refactor`, `perf`, `style`, `build`, `revert`.
  The body says why, wrapped at 72.
  Mark breaking changes with `!` and a `BREAKING CHANGE:` footer.
- **Pull requests:** the title is a Conventional Commit subject;
  the body says what changed, why, and how it was verified.
  Open as draft only while work is incomplete.
- **Merging:** merge commits only, never squash or rebase-merge.
  When re-syncing a branch with its base branch, merge the base rather than rebasing.
  Never merge a pull request or push to a default branch unless asked.
- **Signing:** commits and tags are GPG-signed;
  never bypass signing or hooks (`--no-gpg-sign`, `--no-verify`).
- **Git hooks:** a repo's `.pre-commit-config.yaml` runs its checks before each commit, through prek.
  When a hook fails, fix what it reports and commit again.
  What goes in the file is in the `repo-baseline` skill's standard files.
- **GitHub Actions:** pin every action to a full commit SHA with a trailing version comment,
  set top-level `permissions: contents: read`,
  and set `persist-credentials: false` on checkout.
  A workflow passes actionlint and zizmor before it is pushed.
- **Secrets:** never commit one, in code, config, docs, or a test fixture that a real service would accept.
  Where a secret was committed, say so and stop: it has to be revoked, and removing the line does not do that.
- **Repo setup:** when creating a repo, or changing repo settings, rulesets, standard files,
  CI layout, or releases, follow the `repo-baseline` skill.

## Code

Language and tooling house rules (Python, TypeScript, shell, PowerShell, C#, YAML, Dockerfiles)
live in the `code-baseline` skill;
follow it when starting a project, adding tooling or CI checks, or writing scripts.
Three rules apply everywhere:
run a repo's lint, format, and test commands as its `AGENTS.md` names them,
silence a checker's finding only where it occurs and with the reason,
never by dropping the check or excluding the file,
and never bypass the three-day dependency cool-down.

Every repo Ryan owns has a `.vscode/extensions.json`.
Create it when working in a repo that lacks one,
and add the extension when the project gains a language, linter, formatter, or other tool.
What it lists, and the base extensions every repo includes, are in the `repo-baseline` skill's standard files.

## Scripted work

Prefer deterministic, scripted work over ad hoc or manual steps.
The global agent instructions state this principle so it holds before this skill loads;
the rules here say how to apply it.

- **When:** a task that will be repeated, that runs the same steps across several repos or files,
  or whose result can be checked mechanically gets a script.
  A one-off lookup or a small edit is done directly.
- **Existing scripts first:** where a repo or skill already has a script for the job, run it
  rather than composing the same commands by hand.
  Where it falls short, extend it instead of working around it or handing Ryan a manual step.
- **Language:** a script does not have to be Python.
  Follow the convention the repo or skill already has.
  Where it has none, use the simplest language that fits the job:
  shell for a short run of commands, PowerShell for Windows or PowerShell-module work,
  and Python once the script needs data structures, real argument parsing, or tests,
  runs past about 100 lines, or has to work on both Windows and Unix.
- **Dry run by default:** a script that changes anything prints its plan and changes nothing
  until it is re-run with an explicit flag such as `--apply`.
- **Same input, same result:** the script decides by rules written in its code and reports one named outcome.
  Judgment belongs in choosing to run it and in reading what it reports.
- **Any checkout:** a script that reads or changes a repo works from a linked worktree
  and on a detached HEAD, or reports a named outcome saying why it did nothing.
  A directory whose `.git` is a file is a worktree or submodule, so repo discovery skips it.
- **Skills:** a skill with a repeatable procedure keeps that procedure in a script,
  and its `SKILL.md` says when to run it and how to read the outcome.
  A skill that is reference material or pure judgment stays prose.

The language and tooling rules for the script itself are in the `code-baseline` skill.

## Python packaging

Never use bare `pip install` or `pip3 install` —
the system Python is externally managed (PEP 668) and Homebrew-owned.
Use `uv pip install` (inside a venv),
`uv add` (for project dependencies),
or `uv tool install` / `uvx` (for standalone CLI tools) instead.
Never use `pipx` —
use `uvx` (replaces `pipx run`) or `uv tool install` (replaces `pipx install`).
Never create virtual environments with `python -m venv` or `virtualenv` —
use `uv venv`.
Run pytest via `uv run pytest`, never bare `pytest`.
Outside a project nothing applies the dependency cool-down,
so pass `--exclude-newer "3 days"` to `uvx`, `uv tool install`, `uv run --with`, and `uv pip install`.
Never run a project's code or a script file with bare `python` or `python3` —
that uses the system interpreter, without the project's dependencies or pinned version.
Use `uv run` (`uv run --script <file>` for standalone scripts,
which carry PEP 723 inline metadata and a `uv run --script` shebang).
A standard-library one-liner may use `python3` directly (`python3 -c`, or code piped on stdin),
since it installs nothing and needs no project environment.
The other exception is the enforcement hooks,
in this plugin's `hooks/` directory and in `~/.agents/hooks` on Ryan's machines,
which stay on `python3` because they run on every tool call
and must keep working when uv does not.

## PowerShell module management

Always use the modern PSResourceGet cmdlets
instead of the legacy PowerShellGet ones:
`Get-PSResource` (not `Get-InstalledModule`),
`Find-PSResource` (not `Find-Module`),
`Install-PSResource` (not `Install-Module`),
`Update-PSResource` (not `Update-Module`),
`Uninstall-PSResource` (not `Uninstall-Module`),
and `Publish-PSResource` (not `Publish-Module`).
Plain `Get-Module` is acceptable only for inspecting modules
already imported into the current session.
