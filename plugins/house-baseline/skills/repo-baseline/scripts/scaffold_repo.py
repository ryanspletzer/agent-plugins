#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Place the house standard files into one repository.

Creates each standard file the repo lacks, from the templates in ``assets/``,
and never overwrites, merges, or deletes a file that is already there:

- Every repo: ``README.md`` and ``AGENTS.md`` (stubs to fill in), ``.gitignore``,
  ``.editorconfig``, ``.gitattributes``, ``.gitmessage``, ``.markdownlint.yaml``,
  ``.pre-commit-config.yaml``, and ``.vscode/extensions.json``.
- Gated tier (the default): ``.github/dependabot.yml``,
  ``.github/workflows/ci.yml``, ``.github/zizmor.yml``, ``.typos.toml``, and the
  ``.npmrc`` that carries the dependency cool-down to the CI runner.
- ``--public``: ``LICENSE`` (the Unlicense) and ``SECURITY.md``.

The git hooks file is rendered by ``write_git_hooks`` for the CI the repo will
have once the plan is applied, so its hooks and pins match that workflow.

The house baseline does not apply to someone else's project, so a clone whose
``origin`` is another owner's GitHub repo is BLOCKED, and so is a fork under
the owner's own account, which one read-only ``gh api`` call finds out. A clone
with no origin yet, or whose repo is not on GitHub yet, is scaffolded. Where
``gh`` cannot answer, the plan carries a note saying the fork check did not run.

Without ``--apply`` it is a dry run that prints the plan. Decisions are pure
functions over names and text; only ``collect`` and ``apply_plan`` touch the
filesystem. Exactly one outcome is reported: IN_SYNC, WOULD_CHANGE, CHANGED,
BLOCKED, or FAILED.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

# Imported after the path insert so the sibling modules resolve.
import check_repo_baseline as checker
import install_git_hooks
import write_git_hooks
import write_gitmessage

EXIT_CODES = {"IN_SYNC": 0, "WOULD_CHANGE": 0, "CHANGED": 0, "BLOCKED": 2, "FAILED": 1}
CI_WORKFLOW = f"{checker.WORKFLOWS_DIR}ci.yml"
HOOKS_FILE = write_git_hooks.TARGET_NAME
GITMESSAGE = write_gitmessage.TARGET_NAME
EXTENSIONS_FILE = ".vscode/extensions.json"
LICENSE_FILE = "LICENSE"
# Target path -> the asset it is a copy of.
COPIED = {
    ".editorconfig": "editorconfig",
    ".gitattributes": "gitattributes",
    ".markdownlint.yaml": "markdownlint.yaml",
}
GATED_COPIED = {
    ".github/dependabot.yml": "dependabot.yml",
    CI_WORKFLOW: "ci.yml",
    ".github/zizmor.yml": "zizmor.yml",
    ".typos.toml": "typos.toml",
    ".npmrc": "npmrc",
}
PUBLIC_COPIED = {LICENSE_FILE: "LICENSE", "SECURITY.md": "SECURITY.md"}
# The extensions every repo recommends, whatever its language.
BASE_EXTENSIONS = [
    "anthropic.claude-code",
    "github.copilot-chat",
    "editorconfig.editorconfig",
    "oderwat.indent-rainbow",
    "streetsidesoftware.code-spell-checker",
    "usernamehw.errorlens",
    "eamodio.gitlens",
]
GITIGNORE = "# Operating system and editor files.\n.DS_Store\nThumbs.db\n"
README_STUB = "# {name}\n\nSay what this repo is and how to use it.\n"
AGENTS_STUB = (
    "# {name}\n"
    "\n"
    "Say what this repo is, how it is laid out, and what an agent must know to work in it.\n"
    "\n"
    "## Commands\n"
    "\n"
    '- Markdown: `npx --yes markdownlint-cli2@0.25.0 "**/*.md" "#node_modules"`.\n'
)
# Any of these names, with any extension, is the repo's license already.
LICENSE_STEMS = ("LICENSE", "LICENCE", "COPYING")
# `owner/name` in an https, ssh, or scp-style GitHub remote URL.
ORIGIN_SLUG_RE = re.compile(r"github\.com[:/]+([^/]+/[^/]+?)(?:\.git)?/?$")
GH_TIMEOUT_SECONDS = 20


class Blocked(Exception):
    """The repo cannot be scaffolded; the message says why."""


@dataclass
class Create:
    """One file to create, with the template it comes from."""

    path: str
    source: str
    text: str


# --- Pure decisions --------------------------------------------------------


def foreign_owner(origin: str | None, owner: str) -> str | None:
    """Return the owner ``origin`` names when it is not ``owner``, else None.

    None too for a clone with no origin, or one that is not on GitHub.
    """
    named = install_git_hooks.origin_owner(origin)
    if named is None or named.lower() == owner.lower():
        return None
    return named


def origin_slug(origin: str | None) -> str | None:
    """Return the ``owner/name`` a GitHub origin URL names, or None."""
    match = ORIGIN_SLUG_RE.search(origin or "")
    return match.group(1) if match else None


def read_fork_answer(returncode: int, stdout: str, stderr: str) -> str:
    """Turn one ``gh api repos/OWNER/NAME --jq .fork`` result into a state.

    ``fork``, ``owned``, ``absent`` (GitHub has no such repo yet), or
    ``unknown`` followed by a colon and why.
    """
    answer = stdout.strip()
    if returncode == 0 and answer in ("true", "false"):
        return "fork" if answer == "true" else "owned"
    if "HTTP 404" in stderr:
        return "absent"
    lines = stderr.strip().splitlines()
    return f"unknown: {lines[0] if lines else 'gh gave no answer'}"


def fork_note(state: str, slug: str) -> str | None:
    """The note for a fork check that could not answer, or None."""
    if not state.startswith("unknown"):
        return None
    return (
        f"Could not check whether {slug} is a fork ({state.partition(': ')[2]}); "
        "the baseline does not apply to a fork, so confirm it is not one."
    )


def has_license(root_names: set[str]) -> bool:
    """Whether a root file is a license under any of its usual names."""
    return any(name.upper().split(".")[0] in LICENSE_STEMS for name in root_names)


def wanted_paths(gated: bool, public: bool) -> list[str]:
    """Every standard file a repo of this tier carries, in the order reported."""
    paths = [
        "README.md",
        "AGENTS.md",
        ".gitignore",
        *COPIED,
        GITMESSAGE,
        HOOKS_FILE,
        EXTENSIONS_FILE,
    ]
    if gated:
        paths += GATED_COPIED
    if public:
        paths += PUBLIC_COPIED
    return paths


def render_file(
    path: str, name: str, assets: dict[str, str], gated: bool, ci_text: str, has_ignore: bool
) -> tuple[str, str]:
    """Return (source, text) for one standard file.

    ``assets`` maps an asset's file name to its text, and ``ci_text`` is the
    text of the CI the repo will have, which decides the git hooks.
    """
    if path == "README.md":
        return "a stub to fill in", README_STUB.format(name=name)
    if path == "AGENTS.md":
        return "a stub to fill in", AGENTS_STUB.format(name=name)
    if path == ".gitignore":
        return "a starting point", GITIGNORE
    if path == EXTENSIONS_FILE:
        text = json.dumps({"recommendations": BASE_EXTENSIONS}, indent=2) + "\n"
        return "the base extensions", text
    if path == GITMESSAGE:
        text = write_gitmessage.render(assets["gitmessage"], [], [], surveyed=False, more=None)
        return "assets/gitmessage", text
    if path == HOOKS_FILE:
        text = write_git_hooks.render(assets["pre-commit-config.yaml"], gated, ci_text, has_ignore)
        return "assets/pre-commit-config.yaml, fitted to the repo's CI", text
    asset = {**COPIED, **GATED_COPIED, **PUBLIC_COPIED}[path]
    return f"assets/{asset}", assets[asset]


def plan_repo(
    name: str,
    existing: set[str],
    assets: dict[str, str],
    gated: bool,
    public: bool,
    ci_text: str,
    has_workflow: bool,
) -> tuple[list[Create], list[str], list[str]]:
    """Return (files to create, paths kept as they are, notes).

    ``existing`` holds the repo's paths that matter here: the standard files
    it already has and the names in its root. ``ci_text`` and ``has_workflow``
    describe the CI it has now.
    """
    root_names = {path for path in existing if "/" not in path}
    creates: list[Create] = []
    kept: list[str] = []
    notes: list[str] = []
    wanted = wanted_paths(gated, public)
    missing = [path for path in wanted if path not in existing]
    if LICENSE_FILE in missing and has_license(root_names):
        missing.remove(LICENSE_FILE)
    adds_ci = CI_WORKFLOW in missing
    if adds_ci and has_workflow:
        # The repo's CI lives under another name; a second workflow would run beside it.
        missing.remove(CI_WORKFLOW)
        adds_ci = False
        notes.append(
            f"The repo has a workflow already, so {CI_WORKFLOW} was not added; "
            "check it against references/ci-and-releases.md."
        )
    future_ci = ci_text + ("\n" + assets["ci.yml"] if adds_ci else "")
    hooks_gated = gated and (has_workflow or adds_ci)
    for path in wanted:
        if path in existing:
            kept.append(path)
            continue
        if path not in missing:
            # Left out on purpose (a license under another name, a second workflow).
            continue
        source, text = render_file(
            path, name, assets, hooks_gated, future_ci, ".betterleaksignore" in existing
        )
        creates.append(Create(path, source, text))
    if any(forbidden in root_names for forbidden in checker.FORBIDDEN_ROOT_FILES):
        notes.append("The repo has a CLAUDE.md; AGENTS.md is the only agent-instruction file.")
    if not gated and has_workflow:
        notes.append("The repo has a workflow, which makes it gated; run again without --light.")
    return creates, kept, notes


def next_steps(created: set[str], public: bool) -> list[str]:
    """What is left for a person or agent, given the files just created."""
    steps = []
    if created & {"README.md", "AGENTS.md"}:
        steps.append("Fill in the README.md and AGENTS.md stubs.")
    if ".gitignore" in created:
        steps.append("Add the project's build output and caches to .gitignore.")
    if EXTENSIONS_FILE in created:
        steps.append(f"Add the project's own extensions to {EXTENSIONS_FILE}.")
    if CI_WORKFLOW in created:
        steps.append(
            f"Add a job per language to {CI_WORKFLOW}, its ecosystem to .github/dependabot.yml, "
            f"and its linter and formatter to {HOOKS_FILE}."
        )
        if public:
            steps.append("Add the status badge with scripts/write_ci_badge.py.")
    if HOOKS_FILE in created:
        steps.append("Run `prek install --allow-missing-config` in the clone.")
    if GITMESSAGE in created:
        steps.append("Run `git config commit.template .gitmessage` in the clone.")
    if created:
        steps.append(
            "Commit the files, then apply the repo settings with scripts/apply_repo_baseline.py."
        )
    return steps


def outcome_for(creates: list[Create], apply: bool) -> str:
    """The single outcome for a successful plan."""
    if not creates:
        return "IN_SYNC"
    return "CHANGED" if apply else "WOULD_CHANGE"


# --- I/O -------------------------------------------------------------------


def read_assets() -> dict[str, str]:
    """Every template the plan may need, by file name."""
    names = {*COPIED.values(), *GATED_COPIED.values(), *PUBLIC_COPIED.values()}
    names |= {"gitmessage", "pre-commit-config.yaml"}
    return {name: (checker.ASSETS_DIR / name).read_text(encoding="utf-8") for name in names}


def fork_state(slug: str) -> str:
    """Ask GitHub whether ``slug`` is a fork; see ``read_fork_answer``.

    One read-only REST call through ``gh``, which also works in a session that
    refuses GraphQL.
    """
    try:
        result = subprocess.run(
            ["gh", "api", f"repos/{slug}", "--jq", ".fork"],
            capture_output=True,
            text=True,
            check=False,
            timeout=GH_TIMEOUT_SECONDS,
        )
    except FileNotFoundError:
        return "unknown: gh is not installed"
    except subprocess.TimeoutExpired:
        return "unknown: gh did not answer in time"
    return read_fork_answer(result.returncode, result.stdout, result.stderr)


def collect(
    root: Path, gated: bool, public: bool, owner: str
) -> tuple[list[Create], list[str], list[str]]:
    """Read the repo at ``root`` and plan; raises Blocked."""
    if not root.is_dir():
        raise Blocked(f"{root} is not a directory.")
    if not (root / ".git").exists():
        raise Blocked(f"No .git in {root}; run this from a repository root.")
    origin = install_git_hooks.origin_url(root)
    other = foreign_owner(origin, owner)
    if other:
        raise Blocked(
            f"origin is {other}'s repo, not one of {owner}'s; "
            "the house baseline does not apply to someone else's project."
        )
    slug = origin_slug(origin)
    state = fork_state(slug) if slug else "owned"
    if state == "fork":
        raise Blocked(f"{slug} is a fork; the house baseline does not apply to a fork.")
    existing = {path.name for path in root.iterdir()}
    existing |= {path for path in wanted_paths(gated=True, public=True) if (root / path).exists()}
    has_workflow, ci_text = write_git_hooks.read_ci_text(root)
    creates, kept, notes = plan_repo(
        root.resolve().name, existing, read_assets(), gated, public, ci_text, has_workflow
    )
    note = fork_note(state, slug or "")
    return creates, kept, [*notes, *([note] if note else [])]


def apply_plan(root: Path, creates: list[Create]) -> None:
    """Write every planned file under ``root``, never over an existing one."""
    for create in creates:
        target = root / create.path
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(create.text)


def run(args: argparse.Namespace) -> dict[str, Any]:
    """Plan (and optionally apply); return the result dict."""
    root = Path(args.repo_dir).expanduser()
    result: dict[str, Any] = {
        "outcome": "",
        "path": str(root),
        "tier": "light" if args.light else "gated",
        "public": args.public,
        "created": [],
        "kept": [],
        "notes": [],
        "next_steps": [],
        "error": None,
    }
    if args.light and args.public:
        result.update(outcome="BLOCKED", error="A public repo is gated; drop --light or --public.")
        return result
    try:
        creates, kept, notes = collect(root, not args.light, args.public, args.owner)
    except Blocked as err:
        result.update(outcome="BLOCKED", error=str(err))
        return result
    except (OSError, ValueError) as err:
        result.update(outcome="FAILED", error=str(err))
        return result
    result.update(
        created=[{"path": c.path, "source": c.source} for c in creates],
        kept=kept,
        notes=notes,
        next_steps=next_steps({c.path for c in creates}, args.public),
    )
    if args.apply and creates:
        try:
            apply_plan(root, creates)
        except OSError as err:
            result.update(outcome="FAILED", error=str(err))
            return result
    result["outcome"] = outcome_for(creates, args.apply)
    return result


def render(result: dict[str, Any], apply: bool) -> str:
    """Human-readable report."""
    tier = result["tier"] + (", public" if result["public"] else "")
    lines = [f"{result['outcome']}: {result['path']} ({tier})"]
    if result["error"]:
        lines.append(result["error"])
    verb = "Created" if apply else "Would create"
    lines += [f"- {verb} {item['path']} ({item['source']})" for item in result["created"]]
    if result["kept"]:
        lines.append(f"Already there, left alone: {', '.join(result['kept'])}")
    lines += [f"Note: {note}" for note in result["notes"]]
    if result["next_steps"]:
        lines.append("Next steps (not run):")
        lines += [f"  {step}" for step in result["next_steps"]]
    return "\n".join(lines)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse the command line."""
    parser = argparse.ArgumentParser(
        description=(
            "Create the house standard files a repo lacks, from the skill's templates. "
            "Never overwrites a file. Dry run unless --apply is given."
        ),
        epilog="Exit codes: 0 for success or a dry run, 2 for BLOCKED, 1 for FAILED.",
    )
    parser.add_argument(
        "--repo-dir",
        default=".",
        metavar="PATH",
        help="The repo's work tree (default: the current directory).",
    )
    parser.add_argument(
        "--light",
        action="store_true",
        help="A private repo without workflows: skip the CI files (default: gated).",
    )
    parser.add_argument(
        "--public", action="store_true", help="A public repo: add LICENSE and SECURITY.md."
    )
    parser.add_argument(
        "--owner",
        default="ryanspletzer",
        help="GitHub owner whose repos are scaffolded (default: ryanspletzer).",
    )
    parser.add_argument(
        "--apply", action="store_true", help="Write the planned files (default: dry run)."
    )
    parser.add_argument("--json", action="store_true", help="Print the result as JSON.")
    return parser.parse_args(argv)


def main() -> None:
    """Entry point: print the report and exit with the outcome's code."""
    args = parse_args()
    result = run(args)
    print(json.dumps(result, indent=2) if args.json else render(result, args.apply))
    sys.exit(EXIT_CODES[result["outcome"]])


if __name__ == "__main__":
    main()
