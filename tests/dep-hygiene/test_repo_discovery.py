"""Tests for the shared repo discovery module and its callers.

Loads plugins/dep-hygiene/lib/repo_discovery.py by path and exercises it against real
`git init` repos in temp dirs (no network). Also guards that the skill scripts
import the shared module rather than carrying their own copies, and tests the
home-first ordering in update_uv_pins.py.
"""

import importlib.util
import re
import subprocess
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[2]
PLUGIN = REPO / "plugins/dep-hygiene"
LIB = PLUGIN / "lib/repo_discovery.py"
SKILLS = PLUGIN / "skills"
SCRIPTS = [
    SKILLS / "check-cooldowns/scripts/check_cooldowns.py",
    SKILLS / "check-pinned-tools/scripts/check_pinned_tools.py",
    SKILLS / "check-stale-locks/scripts/check_stale_locks.py",
    SKILLS / "update-uv-pins/scripts/update_uv_pins.py",
]
OWNER = "ryanspletzer"


def load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def rd() -> ModuleType:
    return load("repo_discovery", LIB)


def make_repo(root: Path, name: str, origin: str | None) -> Path:
    path = root / name
    path.mkdir()
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    if origin is not None:
        subprocess.run(["git", "-C", str(path), "remote", "add", "origin", origin], check=True)
    return path


@pytest.fixture
def root(tmp_path: Path) -> Path:
    make_repo(tmp_path, "mine-ssh", f"git@github.com:{OWNER}/mine-ssh.git")
    make_repo(tmp_path, "mine-https", f"https://github.com/{OWNER}/mine-https.git")
    make_repo(tmp_path, "mine-case", "https://github.com/RyanSpletzer/mine-case.git")
    make_repo(tmp_path, "theirs", "https://github.com/microsoft/theirs.git")
    make_repo(tmp_path, "no-origin", None)
    make_repo(tmp_path, "not-github", "https://example.com/ryanspletzer/x.git")
    (tmp_path / "plain-dir").mkdir()
    (tmp_path / "file.txt").write_text("x")
    return tmp_path


@pytest.fixture(autouse=True)
def fake_home(monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory) -> Path:
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    return home


def labels(repos: list[tuple[str, Path]]) -> list[str]:
    return [label for label, _ in repos]


def test_origin_owner_ssh_and_https(rd: ModuleType, root: Path) -> None:
    assert rd.origin_owner(root / "mine-ssh") == OWNER
    assert rd.origin_owner(root / "mine-https") == OWNER
    assert rd.origin_owner(root / "theirs") == "microsoft"


def test_origin_owner_none_without_origin_or_github_url(rd: ModuleType, root: Path) -> None:
    assert rd.origin_owner(root / "no-origin") is None
    assert rd.origin_owner(root / "not-github") is None


def test_owner_filter_keeps_only_matching_owner(rd: ModuleType, root: Path) -> None:
    repos = rd.discover_repos(root, False, None, OWNER)
    assert labels(repos) == ["mine-case", "mine-https", "mine-ssh"]


def test_non_matching_no_origin_and_non_git_skipped(rd: ModuleType, root: Path) -> None:
    found = labels(rd.discover_repos(root, False, None, OWNER))
    for skipped in ("theirs", "no-origin", "not-github", "plain-dir", "file.txt"):
        assert skipped not in found


def test_linked_worktree_is_not_a_repo(rd: ModuleType, root: Path) -> None:
    clone = root / "mine-ssh"
    config = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid"]
    config += ["-c", "commit.gpgsign=false"]
    commit = ["commit", "-q", "--allow-empty", "-m", "chore: start"]
    subprocess.run(["git", "-C", str(clone), *config, *commit], check=True)
    subprocess.run(
        ["git", "-C", str(clone), "worktree", "add", "-q", "--detach", str(root / "mine-linked")],
        check=True,
    )
    assert (root / "mine-linked" / ".git").is_file()
    assert rd.origin_owner(root / "mine-linked") == OWNER

    assert "mine-linked" not in labels(rd.discover_repos(root, False, None, OWNER))
    assert rd.discover_repos(root, False, {"mine-linked"}, OWNER) == []
    linked = (root / "mine-linked").resolve()
    assert rd.current_repo(linked) == [("mine-linked", linked)]


def test_all_repos_when_owner_is_none(rd: ModuleType, root: Path) -> None:
    found = labels(rd.discover_repos(root, False, None, None))
    assert found == ["mine-case", "mine-https", "mine-ssh", "no-origin", "not-github", "theirs"]


def test_explicit_repo_names_override_owner_filter(rd: ModuleType, root: Path) -> None:
    repos = rd.discover_repos(root, False, {"theirs", "no-origin"}, OWNER)
    assert labels(repos) == ["no-origin", "theirs"]


def test_home_included_and_excluded(rd: ModuleType, root: Path, fake_home: Path) -> None:
    with_home = rd.discover_repos(root, True, None, OWNER)
    assert ("home", fake_home) in with_home
    assert "home" not in labels(rd.discover_repos(root, False, None, OWNER))


def test_repo_filter_home_only(rd: ModuleType, root: Path, fake_home: Path) -> None:
    assert rd.discover_repos(root, True, {"home"}, OWNER) == [("home", fake_home)]
    assert rd.discover_repos(root, False, {"home"}, OWNER) == []


def test_results_sorted_by_label(rd: ModuleType, root: Path) -> None:
    found = labels(rd.discover_repos(root, True, None, None))
    assert found == sorted(found)


def test_missing_git_root_yields_only_home(rd: ModuleType, tmp_path: Path, fake_home: Path) -> None:
    assert rd.discover_repos(tmp_path / "nope", True, None, OWNER) == [("home", fake_home)]
    assert rd.discover_repos(tmp_path / "nope", False, None, OWNER) == []


def test_current_repo_from_root_and_subdirectory(rd: ModuleType, root: Path) -> None:
    repo = (root / "theirs").resolve()
    sub = repo / "a" / "b"
    sub.mkdir(parents=True)
    assert rd.current_repo(repo) == [("theirs", repo)]
    assert rd.current_repo(sub) == [("theirs", repo)]


def test_current_repo_empty_outside_a_repo(rd: ModuleType, tmp_path: Path) -> None:
    outside = tmp_path / "plain"
    outside.mkdir()
    assert rd.current_repo(outside) == []


def test_current_repo_labels_the_home_repo(rd: ModuleType, fake_home: Path) -> None:
    subprocess.run(["git", "init", "-q", str(fake_home)], check=True)
    assert rd.current_repo(fake_home) == [("home", fake_home.resolve())]


def test_select_repos_current_ignores_owner_and_filter(
    rd: ModuleType, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = (root / "theirs").resolve()
    monkeypatch.chdir(repo)
    assert rd.select_repos(True, root, True, {"mine-ssh"}, OWNER) == [("theirs", repo)]


def test_select_repos_current_stops_outside_a_repo(
    rd: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside = tmp_path / "plain"
    outside.mkdir()
    monkeypatch.chdir(outside)
    with pytest.raises(SystemExit, match="--current needs a git repository"):
        rd.select_repos(True, tmp_path, True, None, OWNER)


def test_select_repos_without_current_discovers(rd: ModuleType, root: Path) -> None:
    assert rd.select_repos(False, root, False, None, OWNER) == rd.discover_repos(
        root, False, None, OWNER
    )


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_scripts_do_not_redefine_discovery(script: Path) -> None:
    text = script.read_text()
    assert not re.search(
        r"^def (origin_owner|discover_repos|current_repo|select_repos)\b", text, re.MULTILINE
    )
    assert "GITHUB_REMOTE_OWNER_RE" not in text
    assert re.search(r"^from repo_discovery import .*select_repos", text, re.MULTILINE)


def test_update_uv_pins_home_first() -> None:
    mod = load("update_uv_pins", SCRIPTS[3])
    repos = [("a", Path("/a")), ("home", Path("/h")), ("z", Path("/z"))]
    assert mod.home_first(repos) == [("home", Path("/h")), ("a", Path("/a")), ("z", Path("/z"))]
    assert mod.home_first([]) == []
