#!/usr/bin/env python3
"""Block git commands that skip commit signing or git hooks.

Covers `--no-verify` and `--no-gpg-sign` on any git command, `git commit -n`,
a `-c` override or `git config` change that turns signing off or points
`core.hooksPath` somewhere else, and `SKIP=` set for one commit.
"""

from __future__ import annotations

import itertools
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # noqa: PTH100, PTH120 - keep abspath
from _utils import command_tokens, git_command, has_short_flag, strip_quoted_content

HINT = (
    "Never bypass commit signing or git hooks ({what}). "
    "Fix what the hook reports and commit again; if signing fails, stop and tell the user"
)
OFF = {"false", "0", "no", "off"}
SIGNING_KEYS = {"commit.gpgsign", "tag.gpgsign"}
HOOKS_KEY = "core.hookspath"
# Environment variables that tell prek or pre-commit to skip hooks.
SKIP_VARS = ("SKIP=", "PREK_SKIP=")
# `git commit` short options whose value is the rest of the token.
COMMIT_VALUE_LETTERS = "mFCcSt"


def is_long_flag(arg: str, flag: str, shortest: str) -> bool:
    """Whether arg is the flag or one of the abbreviations git accepts for it."""
    name = arg.split("=", 1)[0]
    return name.startswith(shortest) and flag.startswith(name)


def config_override(options: list[str]) -> str | None:
    """Name a `-c key=value` among git's own options that disables signing or moves hooks."""
    for flag, value in itertools.pairwise(options):
        key, _, setting = value.partition("=")
        if flag != "-c":
            continue
        if key.lower() in SIGNING_KEYS and setting.lower() in OFF:
            return f"-c {key}={setting}"
        if key.lower() == HOOKS_KEY:
            return f"-c {key}"
    return None


def config_change(args: list[str]) -> str | None:
    """Name a `git config` write that turns signing off or sets `core.hooksPath`."""
    unset = any(arg in ("--unset", "--unset-all", "unset") for arg in args)
    words = [arg for arg in args if not arg.startswith("-") and arg not in ("set", "unset", "get")]
    if not words:
        return None
    key, values = words[0].lower(), words[1:]
    if key in SIGNING_KEYS and (unset or any(value.lower() in OFF for value in values)):
        return f"git config {words[0]} off"
    if key == HOOKS_KEY and values and not unset:
        return f"git config {words[0]}"
    return None


def bypass(segment: str) -> str | None:
    """Name the way one simple command skips signing or hooks, or None."""
    parsed = git_command(command_tokens(segment))
    if parsed is None:
        return None
    options, subcommand, args = parsed
    for arg in args:
        if arg == "--":
            break
        if is_long_flag(arg, "--no-verify", "--no-ver"):
            return "--no-verify"
        if is_long_flag(arg, "--no-gpg-sign", "--no-gpg"):
            return "--no-gpg-sign"
    if subcommand == "commit" and has_short_flag(args, "n", COMMIT_VALUE_LETTERS):
        return "git commit -n"
    if subcommand == "commit":
        for word in segment.split():
            if word.startswith(SKIP_VARS):
                return word.split("=", 1)[0] + "="
    if subcommand == "config":
        return config_change(args)
    return config_override(options)


data = json.load(sys.stdin)
if data.get("tool_name") != "Bash":
    sys.exit(0)

command = strip_quoted_content(data.get("tool_input", {}).get("command", ""))

for part in re.split(r"[;&|()\n]+", command):
    found = bypass(part)
    if found:
        print(HINT.format(what=found), file=sys.stderr)
        sys.exit(2)
