#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Write one repo's .pre-commit-config.yaml from the house template.

The template is ``assets/pre-commit-config.yaml``, adapted to the repo it
lands in, by rules only:

- The built-in hooks and the betterleaks scan of the staged files stay.
- A hook for a check every gated repo's CI runs (typos, markdownlint-cli2,
  zizmor) stays only where the repo has a workflow and its workflows, root
  ``Makefile``, or root ``package.json`` name that tool.
- A tool is pinned to the version the repo's CI pins (``tool@X.Y.Z`` in those
  files), and to the template's version where CI pins none.
- A repo with a ``.betterleaksignore`` passes it to betterleaks.

An existing file that differs is kept unless ``--refresh`` is passed, since a
repo adds hooks of its own. Without ``--apply`` it is a dry run that prints
the file. Exactly one outcome is reported: WROTE, WOULD_WRITE, UNCHANGED,
KEPT, or FAILED.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

# Imported after the path insert so the sibling module resolves.
import check_repo_baseline as checker

TARGET_NAME = ".pre-commit-config.yaml"
TEMPLATE = checker.ASSETS_DIR / "pre-commit-config.yaml"
IGNORE_FILE = ".betterleaksignore"
SECRETS_TOOL = "betterleaks-cli"
# The hooks only a gated repo keeps, by the name each is installed under.
GATED_TOOLS = ["typos", "markdownlint-cli2", "zizmor"]
# `name==1.2.3` (PyPI) or `name@1.2.3` (npm) in a hook's additional_dependencies.
HOOK_PIN_RE = re.compile(r"(additional_dependencies: \[)([\w.-]+)(==|@)([\w.]+)(\])")
# Template lines that tell a person how to adapt the file; the script has done it.
GATED_NOTE_RE = re.compile(r"^ *# Gated tier only;.*\n(?: *# .*\n)*?(?= *- id:)", re.MULTILINE)
IGNORE_NOTE = (
    " A repo with a .betterleaksignore\n"
    "      # adds `--ignore-file .betterleaksignore` to the entry."
)
SECRETS_ENTRY = "entry: betterleaks fs --redact --no-banner"
CI_PIN_NOTE = "# Each tool is pinned to the version CI runs; bump the two together."
PLAIN_PIN_NOTE = "# Each tool is pinned to an exact version."


# --- Pure decisions -------------------------------------------------------


def ci_pin(tool: str, ci_text: str) -> str | None:
    """Return the version `ci_text` pins `tool` to, or None when it pins none.

    Covers `uvx tool@X`, `uvx --from tool@X`, `npx tool@X`, and `bunx tool@X`.
    """
    match = re.search(rf"(?<![\w.-]){re.escape(tool)}@(\d[\w.]*)", ci_text)
    return match.group(1) if match else None


def kept_gated_tools(gated: bool, ci_text: str) -> list[str]:
    """Return the gated tools whose hook this repo keeps."""
    if not gated:
        return []
    missing = set(checker.missing_ci_tools(ci_text))
    return [tool for tool in GATED_TOOLS if tool not in missing]


def render(template: str, gated: bool, ci_text: str, has_ignore_file: bool) -> str:
    """Return the hook config for a repo.

    ``ci_text`` is the text of the repo's workflows and root command files.
    """
    kept = kept_gated_tools(gated, ci_text)
    blocks = []
    for raw in GATED_NOTE_RE.sub("", template).split("\n\n"):
        block = raw
        pin = HOOK_PIN_RE.search(block)
        if pin:
            tool = pin.group(2)
            if tool != SECRETS_TOOL and tool not in kept:
                continue
            version = ci_pin(tool, ci_text) or pin.group(4)
            block = HOOK_PIN_RE.sub(rf"\g<1>\g<2>\g<3>{version}\g<5>", block)
        blocks.append(block)
    text = "\n\n".join(blocks)
    if not text.endswith("\n"):
        text += "\n"
    if not kept and ci_pin(SECRETS_TOOL, ci_text) is None:
        text = text.replace(CI_PIN_NOTE, PLAIN_PIN_NOTE)
    if has_ignore_file:
        text = text.replace(IGNORE_NOTE, "")
        text = text.replace(SECRETS_ENTRY, f"{SECRETS_ENTRY} --ignore-file {IGNORE_FILE}")
    return text


def decide(current: str | None, wanted: str, apply: bool, refresh: bool) -> str:
    """Return the outcome for a repo whose file is `current`, or None when absent."""
    if current == wanted:
        return "UNCHANGED"
    if current is not None and not refresh:
        return "KEPT"
    return "WROTE" if apply else "WOULD_WRITE"


# --- I/O ------------------------------------------------------------------


def read_ci_text(repo_dir: Path) -> tuple[bool, str]:
    """Return (has a workflow that counts, text of the workflows and command files)."""
    workflows_dir = repo_dir / checker.WORKFLOWS_DIR
    files = sorted(p for p in workflows_dir.glob("*") if p.is_file())
    found = {f"{checker.WORKFLOWS_DIR}{p.name}" for p in files}
    files += [repo_dir / name for name in checker.CI_COMMAND_FILES if (repo_dir / name).is_file()]
    text = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in files)
    return bool(checker.badge_workflows(found)), text


def run(args: argparse.Namespace) -> tuple[str, str]:
    """Return (outcome, detail): the file's text, or why nothing was written."""
    repo_dir = Path(args.repo_dir).expanduser()
    if not (repo_dir / ".git").exists():
        return "FAILED", f"{repo_dir} is not a git work tree"
    try:
        template = TEMPLATE.read_text(encoding="utf-8")
    except OSError as err:
        return "FAILED", f"could not read the template ({err})"
    gated, ci_text = read_ci_text(repo_dir)
    wanted = render(template, gated, ci_text, (repo_dir / IGNORE_FILE).is_file())
    target = repo_dir / TARGET_NAME
    current = target.read_text(encoding="utf-8") if target.is_file() else None
    outcome = decide(current, wanted, args.apply, args.refresh)
    if outcome == "KEPT":
        return outcome, f"an existing {TARGET_NAME} differs; pass --refresh to replace it"
    if outcome == "WROTE":
        with target.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(wanted)
    return outcome, wanted if outcome == "WOULD_WRITE" else ""


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description="Write one repo's .pre-commit-config.yaml from the house template.",
        epilog="Exit codes: 0 for every outcome but FAILED, which is 1.",
    )
    parser.add_argument(
        "--apply", action="store_true", help="Write the file (default: dry run that prints it)."
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Replace an existing file that differs (default: keep it).",
    )
    parser.add_argument(
        "--repo-dir",
        default=".",
        metavar="PATH",
        help="The repo's work tree (default: the current directory).",
    )
    return parser.parse_args(argv)


def main() -> None:
    """Entry point: run once and report."""
    args = parse_args()
    outcome, detail = run(args)
    print(f"{outcome} {TARGET_NAME}")
    if outcome == "FAILED":
        print(f"  error: {detail}")
        sys.exit(1)
    if detail:
        print(detail if outcome == "WOULD_WRITE" else f"  {detail}")


if __name__ == "__main__":
    main()
