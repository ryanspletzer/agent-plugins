"""Remember a repo's checkout so a script can return to it.

A script that branches off the default branch in a live checkout has to put
the checkout back afterwards. The checkout is not always on a branch: a linked
worktree is often on a detached HEAD, where ``git rev-parse --abbrev-ref HEAD``
answers ``HEAD`` and switching back to that name fails. Imported by the
skill scripts that branch.
"""

from __future__ import annotations

import subprocess
from pathlib import Path


def saved_checkout(repo: Path) -> list[str]:
    """Return the ``git switch`` arguments that come back to the current checkout.

    On a branch that is the branch name; on a detached HEAD it is
    ``--detach`` and the commit. Raises CalledProcessError when the repo has
    no commit to come back to.
    """
    branch = subprocess.run(
        ["git", "-C", str(repo), "symbolic-ref", "--quiet", "--short", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if branch.returncode == 0 and branch.stdout.strip():
        return [branch.stdout.strip()]
    commit = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "HEAD^{commit}"],
        capture_output=True,
        text=True,
        check=True,
    )
    return ["--detach", commit.stdout.strip()]
