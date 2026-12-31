#!/usr/bin/env python3
"""Enforce 'uv run' instead of running a script file with bare python.

`python script.py` uses the system interpreter, without the project's
dependencies or pinned version. Left alone: `-c` and code on stdin, which
install nothing; `-m`, which the other hooks cover module by module; a
virtual environment's own interpreter; and the enforcement hooks, which stay
on python3 by design.
"""

from __future__ import annotations

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # noqa: PTH100, PTH120 - keep abspath
from _utils import program, simple_commands, strip_quoted_content

PYTHON = re.compile(r"python3?(?:\.\d+)?")
# Interpreter options that take their value as the next token.
VALUE_OPTIONS = {"-X", "-W", "--check-hash-based-pycs"}
# An option cluster that ends in -c or -m: what follows is code or a module.
CODE_OR_MODULE = re.compile(r"-[A-Za-z]*[cm].*")


def script_run(tokens: list[str]) -> str | None:
    """The script file a simple command hands to bare python, or None."""
    if not PYTHON.fullmatch(program(tokens)):
        return None
    if "/" in tokens[0] and "venv" in tokens[0]:
        return None
    i = 1
    while i < len(tokens):
        word = tokens[i]
        if word in VALUE_OPTIONS:
            i += 2
        elif word == "-" or word[0] in "<>" or CODE_OR_MODULE.fullmatch(word):
            return None
        elif word.startswith("-"):
            i += 1
        else:
            return word
    return None


def is_enforcement_hook(script: str) -> bool:
    """Whether the script sits in a `hooks` directory, where python3 is the rule."""
    return "hooks" in script.split("/")[:-1]


data = json.load(sys.stdin)
if data.get("tool_name") != "Bash":
    sys.exit(0)

command = strip_quoted_content(data.get("tool_input", {}).get("command", ""))

for tokens in simple_commands(command):
    script = script_run(tokens)
    if script is not None and not is_enforcement_hook(script):
        print(
            "Use 'uv run --script <file>' for a standalone script, or 'uv run <file>' "
            "in a project, instead of bare python",
            file=sys.stderr,
        )
        sys.exit(2)
