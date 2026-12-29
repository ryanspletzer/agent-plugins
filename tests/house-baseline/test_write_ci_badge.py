"""Tests for the repo-baseline skill's write_ci_badge script and the checker's badge rule.

Loads plugins/house-baseline/skills/repo-baseline/scripts/write_ci_badge.py by
path. The decisions are tested on plain data; the file flow runs in a temp
directory with the origin and visibility reads stubbed, so it needs neither a
git repo nor the network.
"""

from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "plugins/house-baseline/skills/repo-baseline/scripts"
SCRIPT = SCRIPTS / "write_ci_badge.py"
OWNER = "ryanspletzer"
NAME = "some-repo"
BADGE = (
    f"[![CI](https://github.com/{OWNER}/{NAME}/actions/workflows/ci.yml/badge.svg)]"
    f"(https://github.com/{OWNER}/{NAME}/actions/workflows/ci.yml)"
)


@pytest.fixture(scope="module")
def cb() -> ModuleType:
    sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location("write_ci_badge", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- Pure decisions -------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        f"https://github.com/{OWNER}/{NAME}.git",
        f"https://github.com/{OWNER}/{NAME}",
        f"git@github.com:{OWNER}/{NAME}.git",
        f"ssh://git@github.com/{OWNER}/{NAME}.git\n",
    ],
)
def test_parse_origin_reads_github_urls(cb: ModuleType, url: str) -> None:
    assert cb.parse_origin(url) == (OWNER, NAME)


def test_parse_origin_keeps_a_dotted_name(cb: ModuleType) -> None:
    assert cb.parse_origin("https://github.com/o/o.github.io.git") == ("o", "o.github.io")


def test_parse_origin_rejects_other_hosts(cb: ModuleType) -> None:
    assert cb.parse_origin("https://gitlab.com/o/r.git") is None


def test_pick_workflow_prefers_ci(cb: ModuleType) -> None:
    assert cb.pick_workflow(["canary.yml", "ci.yml"], None) == "ci.yml"


def test_pick_workflow_takes_the_only_one(cb: ModuleType) -> None:
    assert cb.pick_workflow(["checks.yml"], None) == "checks.yml"


def test_pick_workflow_is_unclear_with_several(cb: ModuleType) -> None:
    assert cb.pick_workflow(["canary.yml", "test.yml"], None) is None


def test_pick_workflow_takes_the_requested_one_only_if_present(cb: ModuleType) -> None:
    assert cb.pick_workflow(["canary.yml", "test.yml"], "test.yml") == "test.yml"
    assert cb.pick_workflow(["canary.yml", "test.yml"], "ci.yml") is None


def test_workflow_label_reads_the_name(cb: ModuleType) -> None:
    assert cb.workflow_label('on: push\nname: "Deploy site"  # pages\n', "jekyll.yml") == (
        "Deploy site"
    )


def test_workflow_label_ignores_a_nested_name(cb: ModuleType) -> None:
    assert cb.workflow_label("jobs:\n  a:\n    name: Lint\n", "checks.yml") == "checks"


def test_badge_line_links_the_workflow(cb: ModuleType) -> None:
    assert cb.badge_line(OWNER, NAME, "ci.yml", "CI") == BADGE


def test_insert_badge_goes_under_the_title(cb: ModuleType) -> None:
    assert cb.insert_badge("# Title\n\nText.\n", BADGE) == f"# Title\n\n{BADGE}\n\nText.\n"


def test_insert_badge_adds_the_blank_lines_a_readme_lacks(cb: ModuleType) -> None:
    assert cb.insert_badge("# Title\nText.\n", BADGE) == f"# Title\n\n{BADGE}\n\nText.\n"


def test_insert_badge_joins_an_existing_badge_row(cb: ModuleType) -> None:
    other = "[![License](https://img.shields.io/x)](LICENSE)"
    assert cb.insert_badge(f"# Title\n\n{other}\n\nText.\n", BADGE) == (
        f"# Title\n\n{BADGE}\n{other}\n\nText.\n"
    )


def test_insert_badge_skips_a_heading_inside_a_fence(cb: ModuleType) -> None:
    readme = "```sh\n# not a title\n```\n\n# Title\n\nText.\n"
    assert cb.insert_badge(readme, BADGE) == (
        f"```sh\n# not a title\n```\n\n# Title\n\n{BADGE}\n\nText.\n"
    )


def test_insert_badge_under_a_title_with_nothing_after(cb: ModuleType) -> None:
    assert cb.insert_badge("# Title\n", BADGE) == f"# Title\n\n{BADGE}\n"


def test_insert_badge_needs_a_title(cb: ModuleType) -> None:
    assert cb.insert_badge("### Hi there\n\nText.\n", BADGE) is None


# --- The checker's rule ---------------------------------------------------


def test_badge_workflows_leaves_out_the_close_workflow(cb: ModuleType) -> None:
    paths = {
        ".github/workflows/ci.yml",
        ".github/workflows/release.yaml",
        ".github/workflows/close-outside-contributions.yml",
        ".github/workflows/notes.md",
        ".github/dependabot.yml",
        "README.md",
    }
    assert cb.checker.badge_workflows(paths) == ["ci.yml", "release.yaml"]


def test_badge_exempt_names_the_profile_and_health_repos(cb: ModuleType) -> None:
    assert cb.checker.badge_exempt(OWNER, "RyanSpletzer")
    assert cb.checker.badge_exempt(OWNER, ".github")
    assert not cb.checker.badge_exempt(OWNER, NAME)


def test_has_workflow_badge_matches_the_repos_own_workflow(cb: ModuleType) -> None:
    has = cb.checker.has_workflow_badge
    assert has(f"# T\n\n{BADGE}\n", OWNER, NAME, ["ci.yml"])
    assert has(
        f"# T\n\n{BADGE}\n".replace("badge.svg", "badge.svg?branch=main"), OWNER, NAME, ["ci.yml"]
    )
    assert has(f"# T\n\n{BADGE}\n", "RyanSpletzer", NAME, ["ci.yml"])


def test_has_workflow_badge_rejects_other_badges(cb: ModuleType) -> None:
    has = cb.checker.has_workflow_badge
    assert not has(f"# T\n\n{BADGE}\n", OWNER, NAME, ["test.yml"])
    assert not has(f"# T\n\n{BADGE}\n", OWNER, "other-repo", ["ci.yml"])
    assert not has("# T\n\n![x](https://img.shields.io/badge/a-b-blue)\n", OWNER, NAME, ["ci.yml"])
    assert not has(f"# T\n\n{BADGE}\n", OWNER, NAME, [])


def test_check_ci_badge_reports_a_missing_badge(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cb.checker, "gh_get", lambda path, raw=False: "# T\n\nText.\n")
    paths = {"README.md", ".github/workflows/ci.yml"}
    assert cb.checker.check_ci_badge(OWNER, NAME, paths) == [
        "README.md has no workflow status badge"
    ]
    monkeypatch.setattr(cb.checker, "gh_get", lambda path, raw=False: f"# T\n\n{BADGE}\n")
    assert cb.checker.check_ci_badge(OWNER, NAME, paths) == []


def test_check_ci_badge_asks_nothing_of_a_repo_without_a_workflow(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(path: str, raw: bool = False) -> str:
        raise AssertionError(path)

    monkeypatch.setattr(cb.checker, "gh_get", refuse)
    close = ".github/workflows/close-outside-contributions.yml"
    assert cb.checker.check_ci_badge(OWNER, NAME, {"README.md", close}) == []
    assert (
        cb.checker.check_ci_badge(OWNER, ".github", {"README.md", ".github/workflows/ci.yml"}) == []
    )


# --- File flow ------------------------------------------------------------


def make_repo(
    root: Path, workflows: dict[str, str], readme: str | None = "# Title\n\nText.\n"
) -> Path:
    for file_name, text in workflows.items():
        path = root / ".github/workflows" / file_name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    if readme is not None:
        (root / "README.md").write_text(readme, encoding="utf-8")
    return root


def stub(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch, name: str = NAME, visibility: str = "public"
) -> None:
    monkeypatch.setattr(
        cb, "read_origin", lambda repo_dir: f"https://github.com/{OWNER}/{name}.git"
    )
    monkeypatch.setattr(cb, "read_visibility", lambda owner, repo: visibility)


def args(root: Path, apply: bool = False, workflow: str | None = None) -> argparse.Namespace:
    return argparse.Namespace(repo_dir=str(root), apply=apply, workflow=workflow)


def test_dry_run_reports_and_writes_nothing(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    stub(cb, monkeypatch)
    root = make_repo(tmp_path, {"ci.yml": "name: CI\n"})
    assert cb.run(args(root)) == ("WOULD_WRITE", BADGE)
    assert (root / "README.md").read_text(encoding="utf-8") == "# Title\n\nText.\n"


def test_apply_writes_then_is_unchanged(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    stub(cb, monkeypatch)
    root = make_repo(
        tmp_path, {"ci.yml": "name: CI\n", "close-outside-contributions.yml": "name: x\n"}
    )
    assert cb.run(args(root, apply=True)) == ("WROTE", BADGE)
    assert (root / "README.md").read_text(encoding="utf-8") == f"# Title\n\n{BADGE}\n\nText.\n"
    assert cb.run(args(root, apply=True)) == ("UNCHANGED", "")


def test_private_repo_is_skipped(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    stub(cb, monkeypatch, visibility="private")
    root = make_repo(tmp_path, {"ci.yml": "name: CI\n"})
    outcome, detail = cb.run(args(root, apply=True))
    assert outcome == "SKIPPED"
    assert "private" in detail
    assert BADGE not in (root / "README.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("name", [OWNER, ".github"])
def test_exempt_repos_are_skipped(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str
) -> None:
    stub(cb, monkeypatch, name=name)
    root = make_repo(tmp_path, {"ci.yml": "name: CI\n"})
    assert cb.run(args(root, apply=True))[0] == "SKIPPED"


def test_repo_with_only_the_close_workflow_is_skipped(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    stub(cb, monkeypatch)
    root = make_repo(tmp_path, {"close-outside-contributions.yml": "name: x\n"})
    assert cb.run(args(root, apply=True)) == ("SKIPPED", "no workflow to show the status of")


def test_several_workflows_need_a_choice(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    stub(cb, monkeypatch)
    root = make_repo(tmp_path, {"test.yml": "name: Test\n", "canary.yml": "name: Canary\n"})
    outcome, detail = cb.run(args(root, apply=True))
    assert outcome == "SKIPPED"
    assert "--workflow" in detail
    outcome, detail = cb.run(args(root, apply=True, workflow="test.yml"))
    assert outcome == "WROTE"
    assert "[![Test]" in detail


def test_unknown_requested_workflow_fails(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    stub(cb, monkeypatch)
    root = make_repo(tmp_path, {"test.yml": "name: Test\n"})
    outcome, detail = cb.run(args(root, workflow="nope.yml"))
    assert outcome == "FAILED"
    assert "nope.yml" in detail


def test_readme_without_a_title_is_skipped(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    stub(cb, monkeypatch)
    root = make_repo(tmp_path, {"ci.yml": "name: CI\n"}, readme="### Hi\n")
    assert cb.run(args(root, apply=True))[0] == "SKIPPED"


def test_missing_readme_is_skipped(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    stub(cb, monkeypatch)
    root = make_repo(tmp_path, {"ci.yml": "name: CI\n"}, readme=None)
    assert cb.run(args(root, apply=True)) == ("SKIPPED", "no README.md")


def test_directory_without_origin_fails(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(cb, "read_origin", lambda repo_dir: None)
    assert cb.run(args(tmp_path))[0] == "FAILED"
