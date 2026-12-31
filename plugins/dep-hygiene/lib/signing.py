"""Check that commit signing works before a script changes anything.

A signing key on a hardware token raises a prompt on each use. A script that
commits in several repos would otherwise find out that the prompt went
unanswered only after it had already rewritten files. Imported by the skill
scripts that commit.
"""

from __future__ import annotations

import os
import subprocess


def git_config(key: str) -> str | None:
    """Return a global git config value, or None when unset."""
    result = subprocess.run(
        ["git", "config", "--global", "--get", key],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip() if result.returncode == 0 else None


def _tail(text: str, n: int = 5) -> str:
    """Return the last n non-blank lines of text, joined for a compact note."""
    lines = [line for line in text.strip().splitlines() if line.strip()]
    return " | ".join(lines[-n:]) if lines else "(no output)"


def preflight_signing(timeout: int) -> str | None:
    """Make sure commit signing can succeed before anything is touched.

    When ``commit.gpgsign`` is on with the OpenPGP format, sign a throwaway
    message with the configured key. This raises the pinentry / hardware
    token prompt once, up front, so a cancelled or unavailable key fails
    fast instead of after files have been rewritten. Returns an error note,
    or None when signing works or is not configured.
    """
    if (git_config("commit.gpgsign") or "").lower() != "true":
        return None
    if (git_config("gpg.format") or "openpgp").lower() != "openpgp":
        return None
    gpg = git_config("gpg.program") or "gpg"
    key = git_config("user.signingkey")
    cmd = [gpg, "--detach-sign", "--output", os.devnull, "-"]
    if key:
        cmd[1:1] = ["--local-user", key]
    try:
        result = subprocess.run(
            cmd,
            input="",
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return f"signing prompt not answered within {timeout}s"
    except OSError as exc:
        return f"failed to run {gpg}: {exc}"
    if result.returncode != 0:
        return _tail(result.stderr)
    return None
