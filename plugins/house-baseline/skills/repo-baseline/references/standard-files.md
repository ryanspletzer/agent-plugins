# Standard files

Templates are in `assets/`.
Place them with `scripts/scaffold_repo.py` (see Placing the files), then adapt them to the repo.

## Every repo

| File | Notes |
| ---- | ----- |
| `README.md` | What the repo is and how to use it |
| `AGENTS.md` | Agent instructions; never add a `CLAUDE.md` |
| `.gitignore` | |
| `.editorconfig` | From `assets/editorconfig` |
| `.gitattributes` | From `assets/gitattributes`; LF everywhere |
| `.gitmessage` | From `assets/gitmessage`, written by `scripts/write_gitmessage.py`; see below |
| `.markdownlint.yaml` | From `assets/markdownlint.yaml`; YAML, `line_length: 120` |
| `.pre-commit-config.yaml` | From `assets/pre-commit-config.yaml`; the git hooks, run by prek; see below |
| `.vscode/extensions.json` | The base extensions below, plus what the project needs |

## Placing the files

Place the standard files with the script rather than by copying templates.
It is a dry run that prints the plan until `--apply` is passed:

```bash
uv run --script scripts/scaffold_repo.py --repo-dir PATH
```

It creates each file in the tables on this page that the repo lacks,
and never overwrites, merges, or deletes one that is already there,
so it is safe on a repo that has some of them.

- The default is the gated tier. Pass `--light` for a private repo without workflows,
  and `--public` to add `LICENSE` (the Unlicense) and `SECURITY.md`.
- `README.md` and `AGENTS.md` are stubs named after the repo, and `.gitignore` a starting point;
  fill them in.
- `.pre-commit-config.yaml` gets the hooks and pins of the CI the repo will have,
  by the rules under Git hooks.
- A repo whose CI is a workflow under another name gets no `ci.yml`; a note says so.
- A license under another name (`LICENSE.md`, `COPYING`) counts, and none is added.
  For MIT, write the file first.

Outcomes are `CHANGED`, `WOULD_CHANGE`, `IN_SYNC`, `BLOCKED` (not a repository root,
`origin` is another owner's repo or a fork, or `--light` with `--public`), and `FAILED`.
The report ends with the steps the script leaves to a person or agent:
the language's CI job, Dependabot ecosystem, and hooks, the status badge,
`prek install`, and the repo settings.
It places no `.devcontainer`, `CHANGELOG.md`, or contribution-policy workflow; those need a reason.
The baseline does not apply to someone else's project, so the script stops at one:
a clone whose `origin` is another owner's GitHub repo is `BLOCKED`,
and so is a fork under Ryan's own account, which one read-only `gh api` call finds out.
A clone with no `origin` yet, or whose repo is not on GitHub yet, is scaffolded.
Where `gh` is missing or cannot answer, the plan carries a note saying the fork check did not run;
confirm the repo is not a fork before passing `--apply`.

## Commit message template

`.gitmessage` is the house commit format as a template for `git commit`,
adapted to the repo it sits in:

- The `Scope:` line names the scopes the repo uses most.
  A new repo keeps the template's generic examples until it has scopes of its own.
- A repo that adds commit types to the house list gets a `Types this repo adds:` line under `Types:`,
  and a line pointing at the file that says which type fits which change.
- Every line is a comment or blank, and the first line stays blank, so the message starts there.

Write the file with the script rather than by hand.
It is a dry run that prints the template until `--apply` is passed,
and it keeps an existing `.gitmessage` that differs unless `--refresh` is passed:

```bash
uv run --script scripts/write_gitmessage.py --repo-dir PATH
```

It reads the scopes and added types from the repo's commit history.
Where the repo's written conventions differ from its history,
pass them instead: `--scope NAME` and `--type NAME` (both repeatable),
and `--more PATH` for the file that holds the conventions.
Outcomes are `WROTE`, `WOULD_WRITE`, `UNCHANGED`, `KEPT` (an existing file differs), and `FAILED`.
To write it in every repo at once, pass the command to the `open-fleet-prs` skill of the `pr-flow` plugin.

Git does not read the file on its own:
each clone opts in through its own `commit.template` setting,
and without it the machine-wide template still applies.
Set it with the script, which visits every clone under `~/git` that has a `.gitmessage` at its root:

```bash
uv run --script scripts/set_commit_template.py
```

It is a dry run until `--apply` is passed; `--repo NAME` (repeatable) limits it to some clones.
Outcomes are `SET`, `WOULD_SET`, `IN_SYNC`, `KEPT` (the clone already names another template),
`SKIPPED` (no `.gitmessage` in the work tree), and `FAILED`.
Run it again after cloning a repo or adding the file to one.

Once a clone opts in, `git commit` without `-m` fails on a branch cut before the file existed,
with `could not read '.gitmessage'`.
Merge the default branch into that branch to bring the file in.

## Git hooks

`.pre-commit-config.yaml` lists the checks that run before each commit.
[prek](https://prek.j178.dev) runs them, and it is the only thing a machine needs installed:
it fetches every tool the file names, on macOS, Linux, and Windows.
Install prek with Homebrew, or with `uv tool install --exclude-newer "3 days" prek` anywhere uv runs.

What goes in the file:

- A failed hook stops the commit and nothing skips it, for a person or an agent,
  so a hook checks only what has no judgment in it:
  a broken file, a secret, or what CI rejects anyway.
  Style that a repo may deviate from on purpose stays a written rule.
- Every repo keeps the template's built-in hooks and the betterleaks scan of the staged files.
  A gated repo also keeps the checks its CI runs: typos, markdownlint-cli2, and zizmor.
  A light repo deletes those; a repo adds its language's linter and formatter check in the same form.
- A tool is a `repo: local` hook that names its language and pins the tool in `additional_dependencies`,
  to the exact version CI runs. Bump the two together.
  Never `language: system`: that works only on a machine that already has the tool.
- `default_env` carries the three-day cool-down into the environments prek builds; keep it.
- A rule an agent keeps breaking in one repo becomes a hook in that repo.
  Write the failure message as the instruction for fixing it, since the agent reads it and retries.
- actionlint and the betterleaks history scan stay in CI:
  the first needs Docker, and a commit being made is not in the history yet.

- markdownlint-cli2 lints the files prek passes it, never a glob:
  in a working clone a glob also matches ignored files, such as a virtual environment's.

Write the file with the script rather than by hand.
It is a dry run that prints the file until `--apply` is passed,
and it keeps an existing file that differs unless `--refresh` is passed:

```bash
uv run --script scripts/write_git_hooks.py --repo-dir PATH
```

It applies the rules above from the repo's own files:
a gated hook stays only where the repo has a workflow and its CI names that tool,
each tool takes the version the repo's CI pins,
and a `.betterleaksignore` is passed to betterleaks.
Outcomes are `WROTE`, `WOULD_WRITE`, `UNCHANGED`, `KEPT` (an existing file differs), and `FAILED`.
To write it in every repo at once, pass the command to the `open-fleet-prs` skill of the `pr-flow` plugin.

Check a changed file with `prek validate-config`, and try the hooks with `prek run --all-files`.

Git does not clone hooks: each clone opts in once, with `prek install --allow-missing-config`.
The flag skips the hooks on a branch cut before the file existed; without it, a commit there fails.
To do it in every clone at once, run the script,
which visits each clone under `~/git` that has the file at its root and whose `origin` is one of Ryan's repos:

```bash
uv run --script scripts/install_git_hooks.py
```

It is a dry run until `--apply` is passed; `--repo NAME` (repeatable) limits it to some clones,
and `--clone PATH` (repeatable) adds one outside `~/git`, such as the home folder.
Outcomes are `INSTALLED`, `WOULD_INSTALL`, `IN_SYNC`,
`SKIPPED` (no file in the work tree, or `origin` is someone else's repo), and `FAILED`.
Run it again after cloning a repo or adding the file to one.
A clone without the hook installed still commits; CI is the gate, and the hook only reports sooner.

## VS Code extensions

`.vscode/extensions.json` lists under `recommendations` only the extension IDs the project needs.
On Ryan's machines a shell-level `code` function reads the file
and disables every extension it does not list, so a missing ID means a missing tool.
When the file already exists, merge into it rather than replacing it.

Every repo lists these base extensions, whatever its language:

| Extension ID | What it is for |
| ------------ | -------------- |
| `anthropic.claude-code` | Claude Code IDE integration |
| `github.copilot-chat` | GitHub Copilot chat |
| `editorconfig.editorconfig` | EditorConfig support, which VS Code lacks natively |
| `oderwat.indent-rainbow` | Rainbow indent guides |
| `streetsidesoftware.code-spell-checker` | Spell checking for code and comments |
| `usernamehw.errorlens` | Inline errors and warnings |
| `eamodio.gitlens` | Git blame, history, and annotations |

Add the project's own on top:
language support, linters, formatters, debuggers, and framework tools
(for example `davidanson.vscode-markdownlint`, `ms-python.python`, `charliermarsh.ruff`, `astral-sh.ty`).

## Gated tier adds

| File | Notes |
| ---- | ----- |
| `.github/dependabot.yml` | From `assets/dependabot.yml`; always covers `github-actions` |
| `.github/workflows/ci.yml` | From `assets/ci.yml`, plus the language's jobs; see `ci-and-releases.md` |
| `.npmrc` | From `assets/npmrc`; carries the dependency cool-down to the runner's `npx` |
| `.github/zizmor.yml` | From `assets/zizmor.yml`; only where the repo has workflows |
| `.typos.toml` | From `assets/typos.toml`; only where the repo has workflows |
| `.betterleaksignore` | Only where the secret scan has accepted findings; see `ci-and-releases.md` |

## Public repos add

| File | Notes |
| ---- | ----- |
| `LICENSE` | Unlicense by default, from `assets/LICENSE`; MIT for a published package or extension |
| `SECURITY.md` | From `assets/SECURITY.md` |

## Status badge (public repos)

A public repo with a workflow shows that workflow's status badge under the title of its `README.md`,
linked to the workflow's runs:

```markdown
[![CI](https://github.com/OWNER/REPO/actions/workflows/ci.yml/badge.svg)](https://github.com/OWNER/REPO/actions/workflows/ci.yml)
```

- It is GitHub's own badge, which reports the default branch and depends on no outside service.
- `close-outside-contributions.yml` does not count as a workflow here.
- The profile repo and `ryanspletzer/.github` carry none; their READMEs are not about code.
- It is the only badge the baseline asks for.
  A version badge belongs only on a repo that publishes something,
  and license, coverage, and activity badges are not used.

Add it with the script rather than by hand.
It is a dry run that prints the badge until `--apply` is passed:

```bash
uv run --script scripts/write_ci_badge.py --repo-dir PATH
```

It picks `ci.yml`, or the repo's only workflow;
a repo with several and no `ci.yml` needs `--workflow FILE`.
Outcomes are `WROTE`, `WOULD_WRITE`, `UNCHANGED` (a badge for one of the repo's workflows is already there),
`SKIPPED` (for the reason shown: not public, no workflow, several workflows, or no `#` title), and `FAILED`.
To add it in every repo at once, pass the command to the `open-fleet-prs` skill of the `pr-flow` plugin.

## Contribution policy (public repos)

Every public repo falls into one of three classes.

| Class | Meaning | Gets |
| ----- | ------- | ---- |
| Open | Outside issues and pull requests are welcome | Nothing extra; may carry `CONTRIBUTING.md` |
| Issues only | Bug reports are welcome, pull requests are not | Pull request creation restricted to collaborators |
| Closed | Public for reference only | The restriction above, `.github/workflows/close-outside-contributions.yml`, and commit comments off |

- Copy the workflow from `assets/close-outside-contributions.yml` without changes.
  It comments on, closes, and locks any issue
  whose author is not the owner, a collaborator, or a bot.
  Outside pull requests never reach it; the repo setting blocks them.
- Issues stay enabled in every class, so Ryan can still file his own.
- The pull request restriction and the commit comment switch are repo settings; see `github-settings.md`.
- A closed or issues-only repo says so in its `README.md` and carries no `CONTRIBUTING.md`.
- A repo that is no longer maintained is archived instead.

## Account-wide defaults

Default community health files live once in `ryanspletzer/.github`.
GitHub applies them to every public repo in the account that lacks its own file of that kind.

- Issue templates come from that repo; do not add `.github/ISSUE_TEMPLATE/` to a repo.
  The exception is a repo whose outside users need project-specific questions.
  Its own folder replaces every default, so it restates whatever it still wants.
- `SECURITY.md` stays in each public repo as well; the checker looks for the file itself.
- Change the defaults in `ryanspletzer/.github`, never by copying them into a repo.

## Only when there is a reason

- `CONTRIBUTING.md`: only when the repo invites outside contributions.
- `CHANGELOG.md`: only when the repo publishes releases.
- `.devcontainer/devcontainer.json`: only when the repo has a real toolchain worth pinning.
  Place it with `scripts/scaffold_devcontainer.py`, never by hand; see Devcontainer below.
  Every other repo commits none.
- `CODEOWNERS` and a pull request template: not used; Ryan is the sole owner,
  and the pull request body rules live in the house rules (the `house-rules` skill).

## Devcontainer

A committed config runs the repo's work in the house image, `ghcr.io/ryanspletzer/claude-devcontainer`:
an egress firewall that allows only listed domains, and no signing key, SSH key, or GitHub token inside.
The container edits, builds, and tests; the host reviews, signs, commits, and pushes.

Place the config with the script.
It is a dry run that prints the plan and a diff until `--apply` is passed:

```bash
uv run --script scripts/scaffold_devcontainer.py --path PATH
```

It writes `.devcontainer/devcontainer.json` from `assets/devcontainer.json`,
named after the repo and carrying the extensions `.vscode/extensions.json` recommends,
and adds `ms-vscode-remote.remote-containers` to those recommendations.
It never overwrites or merges an existing devcontainer config,
and leaves an `extensions.json` that is missing or not strict JSON alone.
Outcomes are `CHANGED`, `WOULD_CHANGE`, `IN_SYNC`, `BLOCKED` (not a repository root), and `FAILED`.
Commit the result in its own pull request.

A committed config keeps these, or the isolation is gone:

- `remoteUser` is `node`, and no feature grants passwordless `sudo` (`common-utils` does).
- `runArgs` adds only `NET_ADMIN` and `NET_RAW`.
- `postStartCommand` runs `sudo /usr/local/bin/init-firewall.sh`, with `waitFor` set to it.

To allow extra domains for one repo, bind-mount a read-only `*.txt` file into `/etc/claude-firewall/`.

A repo that configures the host itself, such as a dotfiles or machine-setup repo, gets no container.
A fork or a clone of someone else's repo gets nothing committed.
On Ryan's machines a launcher in the home repo's `devcontainer` skill starts a session in the container,
for a repo with a committed config or without one; the scaffold does not need it.
