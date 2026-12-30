---
name: code-baseline
description: >-
  House rules per language: Python, TypeScript, shell, PowerShell, C#, YAML, Dockerfiles.
  Use when starting a project, adding tooling or CI checks, or writing scripts in one of them.
---

# Code Baseline

The baseline covers code in repos Ryan owns.
In forks and clones of other people's repos, follow that project's tooling instead.
Read only the reference file for the language or topic in hand.
Paths below are relative to this skill's directory,
the base directory your harness reports when it loads the skill.

## References

| Topic | Read |
| ----- | ---- |
| Python | `references/python.md` |
| TypeScript and JavaScript | `references/typescript.md` |
| Bash, sh, zsh, fish | `references/shell.md` |
| PowerShell | `references/powershell.md` |
| C# | `references/csharp.md` |
| YAML | `references/yaml.md` |
| Dockerfiles | `references/docker.md` |
| Dependency cool-down, any language | `references/cooldown.md` |
| Property-based testing and fuzzing, any language | `references/testing.md` |

Lua and Ruby have no house rules; follow the file's existing style.

## Every language

- **One command per job.**
  Each repo names one lint, one format, one type-check, and one test command in its `AGENTS.md`.
  Where the repo has a `Makefile`, `make check` runs all of them.
  CI runs the same commands, never a different invocation of the same tool.
- **Lockfiles are committed** and CI installs from them without updating
  (`uv sync --locked`, `bun install --frozen-lockfile`).
- **Versions are ranges, not exact pins.**
  The lockfile fixes what is installed; Dependabot and the lock-refresh skills move it.
- **New releases wait three days.**
  Each package manager keeps the cool-down in a different place:
  machine config for npm, pnpm, Bun, and NuGet; the project for uv; each repo for Dependabot.
  A CI runner has none of the machine config,
  so a workflow command that resolves packages fresh needs its own gate.
  `references/cooldown.md` has the settings, the CI rules, and the audit command.
  Never bypass it to pick up a release sooner;
  if a fix is urgent, say so and let Ryan decide.
- **Audit dependencies in CI** with the ecosystem's own tool, against the committed lockfile:
  `pip-audit` for Python, `bun audit` for Bun,
  and `dotnet list package --vulnerable --include-transitive` for NuGet.
- **Silence a finding where it occurs, with the reason.**
  Every checker here has an inline form (`# noqa: CODE`, `# ty: ignore[rule]`, `# zizmor: ignore[audit]`,
  `# hadolint ignore=CODE`, `# shellcheck disable=CODE`); use it with a comment saying why.
  Never drop a check, lower its threshold, or exclude a directory to get a green run.
- **Checks that apply to every repo** (spelling, the secret scan, the workflow audit)
  are in `references/ci-and-releases.md` of the `repo-baseline` skill.

## Adopting the baseline in an existing repo

Change tooling in its own pull request, separate from behaviour changes.
When a formatter is introduced or swapped, commit the reformat on its own
so the diff that changes configuration stays readable.

For Python, `scripts/scaffold.py` places the ruff configuration and the uv cool-down.
Run it without `--apply`, read the plan, then re-run with `--apply`:
`uv run --script scripts/scaffold.py --lang python --path <repo>`.
It never overwrites an existing ruff configuration or a different cool-down value.
Where a ruff configuration exists, the plan notes each house rule set it does not select,
such as `ANN` for type hints; add those by hand.

## Exceptions

A repo opts out the same way as in `repo-baseline`:
a bullet under `## House-rule exceptions` in its `AGENTS.md`, with the rule, the reason, and the date.
