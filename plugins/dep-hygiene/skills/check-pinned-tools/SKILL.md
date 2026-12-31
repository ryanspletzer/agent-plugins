---
name: check-pinned-tools
description: >-
  Report outdated version pins (GitHub Action SHAs, uv versions,
  exclude-newer dates, pre-commit revs, and the tools a Makefile, workflow,
  or git hook pins through uvx, npx, or docker) across local repo clones.
  Use when asked to check or audit pinned tool versions across repos.
---

# Check Pinned Tools

This skill is fully scripted, deterministic, and read-only.
The model must not resolve versions or query GitHub itself.
Instead, run the script below and report its output.
The script never edits files or drives git — it only inspects and reports.
To actually update the pins afterwards, use the `update-uv-pins` skill for uv
and the `update-pinned-tools` skill for the PyPI, npm, and Docker Hub pins.

Paths below are relative to this skill's directory,
the base directory your harness reports when it loads the skill.

By default the script covers Ryan's local clones: the home repo (`~`) and the repos under `~/git`.
Pass `--current` to cover only the repo containing the working directory.
Use it when `~/git` does not exist, as in a cloud session, or when the user asks about this repo alone.

## Steps

Run the script and report the findings and summary to the user:

```bash
uv run --script scripts/check_pinned_tools.py
```

## What it checks

The script scans the home repo (`~`) and every git repo under `~/git`
whose `origin` remote belongs to the owner
(clones of other people's repos are skipped),
looking at `.github/workflows/*.yml`/`*.yaml`, the root `Makefile` and `*.mk` files,
`.pre-commit-config.yaml`, `pyproject.toml`, and `uv.toml`,
and compares each pin against the latest upstream release.
GitHub releases are resolved via `gh api`;
PyPI, npm, and Docker Hub are read over HTTPS, and only the package or image name is sent.

- `action-pin` — `uses: owner/repo@<sha-or-tag>` pins in workflows,
  including verifying that a SHA pin actually matches its
  `# vX.Y.Z` version comment.
- `uv-version` — `UV_VERSION` env vars and `version:` inputs inside
  `astral-sh/setup-uv` steps, against the latest uv release.
- `exclude-newer` — `UV_EXCLUDE_NEWER` env vars and `exclude-newer`
  settings, flagged stale once older than the threshold.
- `precommit-rev` — `rev:` pins in `.pre-commit-config.yaml`,
  against each hook repo's latest release or tag.
- `pypi-pin` — a tool pinned as `uvx tool@X.Y.Z`, `uvx --from pkg@X.Y.Z`, or `uv tool run`
  in a workflow or Makefile, and `pkg==X.Y.Z` in the `additional_dependencies`
  of a `language: python` hook.
- `npm-pin` — a package pinned as `npx pkg@X.Y.Z`, `bunx`, or `pnpm dlx`
  in a workflow or Makefile, and `pkg@X.Y.Z` in the `additional_dependencies`
  of a `language: node` hook.
- `docker-pin` — a Docker Hub image tag on a line that runs docker,
  such as `rhysd/actionlint:1.7.7@sha256:...`, against the image's tags of the same form.
  The digest is not checked, and an image on another registry is `UNKNOWN`.

For these three kinds the latest release is the newest stable one at least three days old,
because the dependency cool-down does not let a younger one be installed.
A note names a newer release that is still cooling down.
`--cooldown-days N` changes the window.
Only exact pins are read: a range, a bare major version, or `@latest` is not a pin.

Action pins in repos whose `.github/dependabot.yml` covers the
`github-actions` ecosystem are still reported,
but marked `[dependabot-covered]` so the true gaps stand out.

## Options

Run the script with `--help` to see every option.
Flags you will most often need:

- `--repo NAME`: limit to a repo by directory name (`home` selects the home repo). Repeatable.
- `--current`: cover only the repo containing the working directory.
- `--all`: include CURRENT pins in the human-readable report.
- `--json`: emit machine-readable JSON instead of the human-readable report.

## Verdicts

Each pin is assigned exactly one verdict:

- `OUTDATED` — pinned version is behind the latest upstream release.
- `SHA_MISMATCH` — a SHA pin's version comment claims the latest tag,
  but the SHA does not match that tag's commit.
- `STALE` — an `exclude-newer` date is older than the threshold.
- `UNKNOWN` — the latest version could not be resolved,
  or the pin could not be interpreted (details in the note).
- `CURRENT` — the pin matches the latest upstream release.

## Note

This skill requires an authenticated `gh` CLI,
and network access to `pypi.org`, `registry.npmjs.org`, and `hub.docker.com` for the registry pins;
a pin whose registry cannot be reached is `UNKNOWN`.
Verify with `gh auth status` if the script reports authentication errors.
