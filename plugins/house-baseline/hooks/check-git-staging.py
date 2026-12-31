#!/usr/bin/env python3
"""Block git commands that stage everything instead of the files named.

Covers `git add -A`, `--all`, `-u`, and `--update`, `git add .` and the other
spellings of "the whole tree", and `git commit -a`.
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # noqa: PTH100, PTH120 - keep abspath
from _utils import git_command, has_short_flag, simple_commands, strip_quoted_content

HINT = (
    "Stage only the files the task changed, each by name, instead of '{what}': "
    "git add -- <file> ..., then git commit"
)
EVERYTHING = {".", "./", ":/", "*", ":/*"}
ADD_FLAGS = {"-A": "--all", "-u": "--update"}
# `git commit` short options whose value is the rest of the token.
COMMIT_VALUE_LETTERS = "mFCcSt"


def stages_everything(tokens: list[str]) -> str | None:
    """Name the way a simple command stages more than named files, or None."""
    parsed = git_command(tokens)
    if parsed is None:
        return None
    _, subcommand, args = parsed
    options = args[: args.index("--")] if "--" in args else args
    if subcommand in ("add", "stage"):
        for short, long in ADD_FLAGS.items():
            if long in options or has_short_flag(args, short[1], ""):
                return f"git add {short}"
        for arg in args:
            if arg in EVERYTHING:
                return f"git add {arg}"
    if subcommand == "commit" and (
        "--all" in options or has_short_flag(args, "a", COMMIT_VALUE_LETTERS)
    ):
        return "git commit -a"
    return None


data = json.load(sys.stdin)
if data.get("tool_name") != "Bash":
    sys.exit(0)

command = strip_quoted_content(data.get("tool_input", {}).get("command", ""))

for tokens in simple_commands(command):
    found = stages_everything(tokens)
    if found:
        print(HINT.format(what=found), file=sys.stderr)
        sys.exit(2)
