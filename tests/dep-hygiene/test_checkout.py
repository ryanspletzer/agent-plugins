"""Tests for the shared checkout module and its callers.

Loads plugins/dep-hygiene/lib/checkout.py by path and exercises it against
real git repos in temp dirs (no network), on a branch, on a detached HEAD, and
in a linked worktree. Also guards that the scripts that branch in a live
checkout use it rather than a branch name that a detached HEAD does not have.
"""

import importlib.util
import subprocess
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[2]
PLUGIN = REPO / "plugins/dep-hygiene"
LIB = PLUGIN / "lib/checkout.py"
SCRIPTS = [
    PLUGIN / "skills/refresh-uv-locks/scripts/refresh_uv_locks.py",
    PLUGIN / "skills/update-pinned-tools/scripts/update_pinned_tools.py",
    PLUGIN / "skills/update-uv-pins/scripts/update_uv_pins.py",
]


@pytest.fixture(scope="module")
def checkout() -> ModuleType:
    spec = importlib.util.spec_from_file_location("checkout", LIB)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A repo on main with two commits."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    (tmp_path / "gitconfig").write_text(
        "[user]\n\tname = Test\n\temail = test@example.invalid\n[init]\n\tdefaultBranch = main\n"
    )
    path = tmp_path / "demo"
    git(tmp_path, "init", str(path))
    git(path, "commit", "--allow-empty", "-m", "chore: start")
    git(path, "commit", "--allow-empty", "-m", "chore: second")
    return path


def test_a_branch_is_saved_by_name(checkout: ModuleType, repo: Path) -> None:
    assert checkout.saved_checkout(repo) == ["main"]


def test_a_detached_head_is_saved_as_its_commit(checkout: ModuleType, repo: Path) -> None:
    first = git(repo, "rev-parse", "HEAD~1")
    git(repo, "switch", "--detach", first)
    assert checkout.saved_checkout(repo) == ["--detach", first]


def test_a_detached_worktree_comes_back_to_its_commit(
    checkout: ModuleType, repo: Path, tmp_path: Path
) -> None:
    worktree = tmp_path / "linked"
    first = git(repo, "rev-parse", "HEAD~1")
    git(repo, "worktree", "add", "--detach", str(worktree), first)
    previous = checkout.saved_checkout(worktree)
    assert previous == ["--detach", first]

    git(worktree, "switch", "-c", "chore/scripted", "main")
    assert checkout.saved_checkout(worktree) == ["chore/scripted"]
    git(worktree, "switch", *previous)

    assert git(worktree, "rev-parse", "HEAD") == first
    assert checkout.saved_checkout(worktree) == previous
    # The main checkout was never moved.
    assert checkout.saved_checkout(repo) == ["main"]


def test_a_repo_without_a_commit_on_a_detached_head_raises(
    checkout: ModuleType, tmp_path: Path
) -> None:
    with pytest.raises(subprocess.CalledProcessError):
        checkout.saved_checkout(tmp_path)


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_scripts_save_the_checkout_with_the_shared_module(script: Path) -> None:
    text = script.read_text()
    assert "saved_checkout(" in text
    assert "--abbrev-ref" not in text
