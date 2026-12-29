# Standard files

Templates are in `assets/`; copy them, then adapt to the repo.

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
| `.vscode/extensions.json` | The base extensions below, plus what the project needs |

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
| `.github/workflows/ci.yml` | See `ci-and-releases.md` |
| `.github/zizmor.yml` | From `assets/zizmor.yml`; only where the repo has workflows |
| `.typos.toml` | From `assets/typos.toml`; only where the repo has workflows |
| `.betterleaksignore` | Only where the secret scan has accepted findings; see `ci-and-releases.md` |

## Public repos add

| File | Notes |
| ---- | ----- |
| `LICENSE` | Unlicense by default; MIT for a published package or extension |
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
  Place it with the `devcontainer` skill's scaffold, never by hand;
  every other repo runs in a container through that skill's launcher with nothing committed.
- `CODEOWNERS` and a pull request template: not used; Ryan is the sole owner,
  and the pull request body rules live in the house rules (the `house-rules` skill).
