# CI and releases

## CI layout (gated tier)

- The main workflow is `.github/workflows/ci.yml`,
  triggered on `pull_request` and on `push` to `main`.
- It ends with one aggregate job named `CI Summary` that needs every other job
  and fails unless each one succeeded or was skipped.
  The ruleset requires only that check, so adding or renaming jobs never touches the ruleset.
- Existing repos that list individual checks in the ruleset may keep doing so until they are next reworked.

Minimum jobs:

- Lint Markdown with markdownlint-cli2.
- Lint workflows with actionlint, and audit them with zizmor.
- Scan the git history for secrets with betterleaks.
- Check spelling with typos.
- The language's formatter, linter, and tests.

`assets/ci.yml` is the workflow with every job above but the language's, and the `CI Summary` job.
`scripts/scaffold_repo.py` places it in a repo that has no workflow (see `standard-files.md`).
Add one job per language in the same form, and name it in the summary job's `needs`.
Its `npx` step reads the cool-down from the repo-root `.npmrc`, which the scaffold places with it.

For a repo with workflows, the checker reports each of
`markdownlint-cli2`, `actionlint`, `zizmor`, `betterleaks`, and `typos`
that no workflow, root `Makefile`, or root `package.json` names,
and a missing `.github/zizmor.yml` or `.typos.toml`.

## Checks every gated repo runs

These apply whatever the repo's language.
Each has one command, which `make check` and CI both run.

### zizmor

- `zizmor .github/` audits the workflows and `dependabot.yml` for what the hardening rules below ask for:
  unpinned actions, credential persistence, excess permissions, unsafe triggers, and template injection.
  actionlint checks that a workflow is valid; zizmor checks that it is safe.
- Config is `.github/zizmor.yml`, from `assets/zizmor.yml`.
  It lowers zizmor's Dependabot cool-down threshold from its default of seven days to the house three.
- Silence a finding inline with `# zizmor: ignore[<audit>]` and a reason on the same line.

### betterleaks

- `betterleaks git . --redact` scans every commit, so a secret that was committed and later removed still fails.
  Checkout needs the full history: `fetch-depth: 0`.
- Scan the history, never the working tree (`betterleaks fs`):
  a tree scan also reads ignored build output, caches, and virtual environments.
- Never pass `--validate` or `--analyze` in CI or on someone else's finding;
  both send the candidate secret to its provider's API.
- betterleaks loads no config or ignore file on its own.
  A repo with accepted findings keeps a `.betterleaksignore` at its root
  and passes `--ignore-file .betterleaksignore` in the one command.
- Each line of `.betterleaksignore` is the fingerprint of one exact value,
  taken from `match.fingerprint` in the JSON report (`-o report.json`),
  under a comment saying what the value is and why it is not a secret
  (a truncated example token in a doc, a test fixture).
  `betterleaks:allow` on the line works only for commits that already carry the marker,
  so it cannot clear a finding in history.
- An ignore entry is only for a value that was never a secret.
  A real one is revoked at its provider first; ignoring it or rewriting history does not un-leak it.

### typos

- `typos` checks spelling in prose, comments, and identifiers, using a list of known misspellings
  rather than a dictionary, so an unknown word is not a finding.
- Config is `.typos.toml`, from `assets/typos.toml`.
  A word it misreads (a name, a product, a domain term) goes under `[default.extend-words]`, mapped to itself,
  with a comment saying what it is.
  Exclude generated and vendored files under `[files]` `extend-exclude`.

### Installing them in CI

- zizmor, typos, and betterleaks are each on PyPI (`zizmor`, `typos`, `betterleaks-cli`),
  so a workflow runs them through uvx, pinned to an exact version and carrying the cool-down:
  `uvx --exclude-newer "3 days" zizmor@X.Y.Z .github/`,
  `uvx --exclude-newer "3 days" --from betterleaks-cli@X.Y.Z betterleaks git . --redact`.
- Keep each pin in one place, a `Makefile` variable where the repo has a `Makefile`,
  so the local command and CI cannot drift apart.

## Workflow hardening

The always-on rules (SHA pins, read-only top-level permissions, `persist-credentials: false`)
are in the house rules (the `house-rules` skill).
In addition:

- Grant extra permissions per job, never at the top level.
- Do not use `pull_request_target` unless the job never checks out or runs pull request code.
- Pass untrusted values (titles, branch names, bodies) through `env:`, never inline in `run:`.
- Pin tool versions that CI installs (`UV_VERSION`, `UV_EXCLUDE_NEWER`), and key caches on those pins.
- A workflow command that resolves packages fresh (`uvx`, `npx`, `bunx`, an unfrozen install)
  carries the dependency cool-down itself; the runner has none of the machine config.
  The gates are listed in `references/cooldown.md` in the `code-baseline` skill.

## Toolchain defaults

| Language | Tools |
| -------- | ----- |
| Python | uv for everything, never bare `python3`; `uv run pytest`; ruff or black as the repo already uses, and ty |
| PowerShell | PSScriptAnalyzer and Pester, installed with `Install-PSResource` |
| Shell | shellcheck |
| Markdown | markdownlint-cli2 |
| Workflows | actionlint and zizmor |
| Dockerfiles | hadolint |
| Secrets | betterleaks |
| Spelling | typos |

## Dependabot

- Weekly schedule.
- Every `updates` entry sets `cooldown:` with `default-days: 3`.
  Dependabot does not always honor it, so the merge skill below re-checks release age;
  see `references/cooldown.md` in the `code-baseline` skill.
- GitHub Actions updates are grouped into one pull request, with commit prefix `ci`.
- Language ecosystems use commit prefix `chore`, which yields `chore(deps): ...`.
- An `ignore` entry carries a comment saying why and when to remove it.
- Dependabot pull requests are merged through the `merge-dependabot-prs` skill.

## Pin and lock cadence

Weekly, alongside the Dependabot run:

| What | Skill |
| ---- | ----- |
| Report outdated pins | `check-pinned-tools` |
| Bump uv pins in workflows | `update-uv-pins` |
| Bump `uvx`, `npx`, hook, and Docker tool pins | `update-pinned-tools` |
| Report stale lockfiles | `check-stale-locks` |
| Report missing cool-downs | `check-cooldowns` |
| Refresh `uv.lock` files | `refresh-uv-locks` |

## Versioning and releases

These apply only to repos that publish something (a package, an extension, a plugin).

- Semantic Versioning.
- Tags are `vMAJOR.MINOR.PATCH`, annotated and signed, created on `main` only.
- `CHANGELOG.md` follows Keep a Changelog and is updated in the release pull request.
- Conventional Commit types decide the bump:
  `fix` is a patch, `feat` is a minor, and a breaking change is a major.
- Publishing runs from a tag-triggered `release.yml`, never from a laptop.
- `release.yml` fails, before anything is published,
  when `CHANGELOG.md` has no section for the tagged version:

  ```yaml
  - name: Check the changelog has a section for this version
    run: |
      version="${GITHUB_REF_NAME#v}"
      if ! grep -qF "## [$version]" CHANGELOG.md; then
        echo "::error::CHANGELOG.md has no section for $version"
        exit 1
      fi
  ```

- A `release.yml` that creates a GitHub Release creates it as a draft, uploads every asset, then publishes it.
  Immutable releases (see `github-settings.md`) lock the assets at publication,
  so an upload after that fails.
- A published version is never changed.
  A fix is a new patch version.
- Cut a release with the `cut-release` skill of the `pr-flow` plugin:
  it picks the version, moves the changelog's `[Unreleased]` entries into its section,
  and pushes the signed tag once the release pull request is merged.

The checker reports a repo that has a `release.yml` and no `CHANGELOG.md`,
and one whose `release.yml` never reads the file.
No check runs on ordinary pull requests: the changelog is written in the release pull request.

### Withdrawing a release

A release that is compromised or badly broken is withdrawn, never repaired in place.

1. Rotate whatever credential let the bad release out, before publishing anything else.
2. Delete the GitHub Release, so its assets stop being served.
   Leave the tag: `protect-release-tags` blocks deleting it, and GitHub never lets that tag name be reused.
3. Unpublish the version from every registry it went to (a marketplace, a package index, a container registry).
   The GitHub Release is rarely where users install from.
4. Publish a fixed patch version, and a GitHub security advisory when users could have installed the bad one.
