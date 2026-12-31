#!/usr/bin/env python3
"""Enforce the PSResourceGet cmdlets instead of the legacy PowerShellGet ones.

Looks at commands that run `pwsh` or `powershell`. The cmdlet is inside the
quoted script the shell hands over, so the whole command text is searched
once such a command is found.
"""

from __future__ import annotations

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # noqa: PTH100, PTH120 - keep abspath
from _utils import program, simple_commands, strip_quoted_content

POWERSHELL = re.compile(r"(?:pwsh|powershell)(?:\.exe)?", re.IGNORECASE)
MODERN = {
    "get-installedmodule": "Get-PSResource",
    "find-module": "Find-PSResource",
    "install-module": "Install-PSResource",
    "update-module": "Update-PSResource",
    "uninstall-module": "Uninstall-PSResource",
    "publish-module": "Publish-PSResource",
}
LEGACY = re.compile(rf"(?<![\w-])(?:{'|'.join(MODERN)})(?![\w-])", re.IGNORECASE)

data = json.load(sys.stdin)
if data.get("tool_name") != "Bash":
    sys.exit(0)

raw = data.get("tool_input", {}).get("command", "")

if any(
    POWERSHELL.fullmatch(program(tokens)) for tokens in simple_commands(strip_quoted_content(raw))
):
    match = LEGACY.search(raw)
    if match:
        print(
            f"Use '{MODERN[match.group(0).lower()]}' instead of '{match.group(0)}'", file=sys.stderr
        )
        sys.exit(2)
