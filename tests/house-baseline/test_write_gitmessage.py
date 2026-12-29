"""Tests for the repo-baseline skill's write_gitmessage script.

Loads plugins/house-baseline/skills/repo-baseline/scripts/write_gitmessage.py
by path. The decisions are tested on plain data; the file flow runs in a temp
directory with the history read stubbed, so no git repo is needed.
"""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[2]
SKILL = REPO / "plugins/house-baseline/skills/repo-baseline"
SCRIPT = SKILL / "scripts/write_gitmessage.py"
TEMPLATE = (SKILL / "assets/gitmessage").read_text(encoding="utf-8")

HISTORY = [
    "feat(macOS): add a cask",
    "chore(macos): rename a cask",
    "fix(macOS): quote a path",
    "ci: pin actions",
    "chore(deps): bump a thing",
    "feat(ubuntu,fedora): add a package",
    "post: publish a post",
    "post: fix a typo",
    "post(draft): start a draft",
    "wip: not a convention",
    "Add something the old way",
    "Merge pull request #1 from x/y",
]


@pytest.fixture(scope="module")
def gm() -> ModuleType:
    spec = importlib.util.spec_from_file_location("write_gitmessage", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- Pure decisions -------------------------------------------------------


def test_survey_ranks_scopes_and_merges_spellings(gm: ModuleType) -> None:
    scopes, _ = gm.survey(HISTORY)
    assert scopes == ["macOS", "deps", "draft", "fedora", "ubuntu"]


def test_survey_keeps_only_repeated_extra_types(gm: ModuleType) -> None:
    _, extra = gm.survey(HISTORY)
    assert extra == ["post"]


def test_survey_of_unconventional_history_finds_nothing(gm: ModuleType) -> None:
    assert gm.survey(["Add a thing", "Fix it", "Update README.md: again"]) == ([], [])


def test_survey_caps_the_scopes(gm: ModuleType) -> None:
    subjects = [f"feat(s{n}): x" for n in range(9)]
    assert len(gm.survey(subjects)[0]) == gm.MAX_SCOPES


def test_a_repo_without_scopes_gets_the_template_unchanged(gm: ModuleType) -> None:
    assert gm.render(TEMPLATE, [], [], surveyed=True, more=None) == TEMPLATE


def test_render_names_the_surveyed_scopes(gm: ModuleType) -> None:
    text = gm.render(TEMPLATE, ["macOS", "ci"], [], surveyed=True, more=None)
    assert "# Scope: optional area; most used here: (macOS), (ci)\n" in text
    assert "for example" not in text
    assert "Types this repo adds" not in text


def test_render_with_given_scopes_types_and_pointer(gm: ModuleType) -> None:
    text = gm.render(TEMPLATE, ["draft"], ["post", "page"], surveyed=False, more="docs/git.md")
    lines = text.splitlines()
    types = lines.index("# Types: feat fix docs chore ci test refactor perf style build revert")
    assert lines[types + 1] == "# Types this repo adds: post page"
    assert lines[types + 2] == "# Scope: optional area, for example (draft)"
    assert lines[types + 3] == "# Which type and scope fits which change: docs/git.md"


def test_every_rendered_line_is_a_comment_or_blank(gm: ModuleType) -> None:
    text = gm.render(TEMPLATE, ["a"], ["post"], surveyed=True, more="x.md")
    assert text.startswith("\n")
    assert all(line == "" or line.startswith("#") for line in text.splitlines())


def test_the_template_lists_the_house_types(gm: ModuleType) -> None:
    assert f"{gm.TYPES_PREFIX} {' '.join(gm.HOUSE_TYPES)}\n" in TEMPLATE


@pytest.mark.parametrize(
    ("existing", "apply", "refresh", "outcome"),
    [
        (None, False, False, "WOULD_WRITE"),
        (None, True, False, "WROTE"),
        ("same", True, True, "UNCHANGED"),
        ("other", True, False, "KEPT"),
        ("other", False, True, "WOULD_WRITE"),
        ("other", True, True, "WROTE"),
    ],
)
def test_outcomes(
    gm: ModuleType, existing: str | None, apply: bool, refresh: bool, outcome: str
) -> None:
    assert gm.decide(existing, "same", apply, refresh) == outcome


# --- The file flow --------------------------------------------------------


def run(
    gm: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *argv: str,
    subjects: list[str] | None = HISTORY,
) -> tuple[str, str]:
    monkeypatch.setattr(gm, "read_subjects", lambda repo_dir: subjects)
    return gm.run(gm.parse_args(["--repo-dir", str(tmp_path), *argv]))


def test_a_dry_run_writes_nothing(
    gm: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outcome, text = run(gm, tmp_path, monkeypatch)
    assert outcome == "WOULD_WRITE"
    assert "(macOS)" in text
    assert not (tmp_path / ".gitmessage").exists()


def test_apply_writes_and_a_second_run_changes_nothing(
    gm: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outcome, text = run(gm, tmp_path, monkeypatch, "--apply")
    assert outcome == "WROTE"
    assert (tmp_path / ".gitmessage").read_text(encoding="utf-8") == text
    assert run(gm, tmp_path, monkeypatch, "--apply")[0] == "UNCHANGED"


def test_an_existing_file_is_kept_unless_refreshed(
    gm: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / ".gitmessage"
    target.write_text("# mine\n", encoding="utf-8")
    assert run(gm, tmp_path, monkeypatch, "--apply")[0] == "KEPT"
    assert target.read_text(encoding="utf-8") == "# mine\n"
    assert run(gm, tmp_path, monkeypatch, "--apply", "--refresh")[0] == "WROTE"
    assert "(macOS)" in target.read_text(encoding="utf-8")


def test_given_scopes_and_types_replace_the_survey(
    gm: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, text = run(gm, tmp_path, monkeypatch, "--scope", "draft", "--type", "page", "--more", "a.md")
    assert "(macOS)" not in text
    assert "# Types this repo adds: page\n" in text
    assert "# Scope: optional area, for example (draft)\n" in text


def test_outside_a_repo_fails(
    gm: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outcome, detail = run(gm, tmp_path, monkeypatch, subjects=None)
    assert outcome == "FAILED"
    assert "not inside a git work tree" in detail


def test_a_real_directory_that_is_no_repo_fails(gm: ModuleType, tmp_path: Path) -> None:
    assert gm.read_subjects(tmp_path) is None
