"""Tests for the cut-release skill's script.

Loads plugins/pr-flow/skills/cut-release/scripts/cut_release.py by path. The
pure decisions are tested on plain data. The two steps run with the repo read
and every git command stubbed, so nothing here touches a real clone, a
signing key, or the network.
"""

import importlib.util
import subprocess
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "plugins/pr-flow/skills/cut-release/scripts/cut_release.py"
SHA = "a" * 40
BASE = "https://github.com/o/r"

CHANGELOG = f"""\
# Changelog

Notable changes are recorded here.

## [Unreleased]

### Added

- A new flag.

### Fixed

- A crash on empty input.

## [0.2.0] - 2026-12-13

### Added

- Bun.

[Unreleased]: {BASE}/compare/v0.2.0...HEAD
[0.2.0]: {BASE}/compare/v0.1.0...v0.2.0
[0.1.0]: {BASE}/releases/tag/v0.1.0
"""


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("cut_release", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MODULE = load()


@pytest.fixture(scope="module")
def cut() -> ModuleType:
    return MODULE


# --- Versions and commits -----------------------------------------------------


def test_latest_version_reads_only_release_tags(cut: ModuleType) -> None:
    tags = ["v0.9.0", "v0.10.0", "v1.0.0-rc.1", "0.99.0", "nightly", "v0.10.0^{}"]
    assert cut.latest_version(tags) == (0, 10, 0)
    assert cut.latest_version([]) is None


@pytest.mark.parametrize(
    ("message", "level"),
    [
        ("feat: add a flag", "minor"),
        ("feat(cli): add a flag", "minor"),
        ("fix(parser): keep the suffix", "patch"),
        ("feat!: drop the old flag", "major"),
        ("refactor(api)!: rename it", "major"),
        ("fix: x\n\nBREAKING CHANGE: the output moved", "major"),
        ("chore: x\n\nBREAKING-CHANGE: the output moved", "major"),
        ("docs: mention a BREAKING CHANGE: in prose", None),
        ("chore(deps): bump x", None),
        ("Merge pull request #7 from o/feat/x", None),
        ("feature: not a type", None),
        ("", None),
    ],
)
def test_commit_level(cut: ModuleType, message: str, level: str | None) -> None:
    assert cut.commit_level(message) == level


def test_bump_level_takes_the_highest(cut: ModuleType) -> None:
    level, counts = cut.bump_level(["fix: a", "feat: b", "fix: c", "docs: d"])
    assert level == "minor"
    assert counts == {"major": 0, "minor": 1, "patch": 2}
    assert cut.bump_level(["docs: d"])[0] is None


@pytest.mark.parametrize(
    ("level", "expected"),
    [("major", (2, 0, 0)), ("minor", (1, 3, 0)), ("patch", (1, 2, 4))],
)
def test_bump(cut: ModuleType, level: str, expected: tuple[int, int, int]) -> None:
    assert cut.bump((1, 2, 3), level) == expected


def test_choose_version_from_commits(cut: ModuleType) -> None:
    version, how = cut.choose_version(None, None, (0, 2, 0), ["feat: a", "fix: b"])
    assert version == (0, 3, 0)
    assert how == "minor: 1 feat, 1 fix since v0.2.0"


def test_choose_version_takes_a_given_level_or_version(cut: ModuleType) -> None:
    assert cut.choose_version(None, "patch", (0, 2, 0), ["feat: a"])[0] == (0, 2, 1)
    assert cut.choose_version("1.0.0", None, (0, 2, 0), [])[0] == (1, 0, 0)
    assert cut.choose_version("0.1.0", None, None, [])[0] == (0, 1, 0)


@pytest.mark.parametrize(
    ("requested", "level", "latest", "messages", "fragment"),
    [
        ("1.0", None, (0, 2, 0), [], "not X.Y.Z"),
        ("0.2.0", None, (0, 2, 0), [], "not above the latest tag"),
        ("0.1.9", None, (0, 2, 0), [], "not above the latest tag"),
        (None, None, None, ["feat: a"], "no vX.Y.Z tag yet"),
        (None, "minor", None, [], "no vX.Y.Z tag yet"),
        (None, None, (0, 2, 0), ["docs: a", "chore: b"], "nothing to release"),
    ],
)
def test_choose_version_blocks(
    cut: ModuleType,
    requested: str | None,
    level: str | None,
    latest: tuple[int, int, int] | None,
    messages: list[str],
    fragment: str,
) -> None:
    with pytest.raises(cut.Blocked, match=fragment):
        cut.choose_version(requested, level, latest, messages)


# --- The changelog ----------------------------------------------------------------


def test_cut_changelog_moves_the_entries_and_repoints_the_links(cut: ModuleType) -> None:
    new, section = cut.cut_changelog(CHANGELOG, "0.3.0", "2026-12-31", "v0.2.0")
    assert section == (
        "## [0.3.0] - 2026-12-31\n\n### Added\n\n- A new flag.\n\n"
        "### Fixed\n\n- A crash on empty input.\n"
    )
    assert new == CHANGELOG.replace(
        "## [Unreleased]\n\n### Added", "## [Unreleased]\n\n## [0.3.0] - 2026-12-31\n\n### Added"
    ).replace(
        f"[Unreleased]: {BASE}/compare/v0.2.0...HEAD\n",
        f"[Unreleased]: {BASE}/compare/v0.3.0...HEAD\n[0.3.0]: {BASE}/compare/v0.2.0...v0.3.0\n",
    )
    assert cut.released_versions(new) == ["0.3.0", "0.2.0"]
    assert cut.unreleased_entries(new) == ""


def test_cut_changelog_without_links_or_older_sections(cut: ModuleType) -> None:
    new, _ = cut.cut_changelog(
        "# Changelog\n\n## [Unreleased]\n\n- First.\n", "0.1.0", "2026-12-31", None
    )
    assert new == "# Changelog\n\n## [Unreleased]\n\n## [0.1.0] - 2026-12-31\n\n- First.\n"


def test_a_first_release_links_to_its_tag(cut: ModuleType) -> None:
    text = f"## [Unreleased]\n\n- First.\n\n[Unreleased]: {BASE}/compare/main...HEAD\n"
    new, _ = cut.cut_changelog(text, "0.1.0", "2026-12-31", None)
    assert new.endswith(
        f"- First.\n\n[Unreleased]: {BASE}/compare/v0.1.0...HEAD\n"
        f"[0.1.0]: {BASE}/releases/tag/v0.1.0\n"
    )


@pytest.mark.parametrize(
    ("text", "version", "fragment"),
    [
        (CHANGELOG, "0.2.0", "already has a section for 0.2.0"),
        (
            "# Changelog\n\n## [0.1.0] - 2026-01-01\n\n- x\n",
            "0.2.0",
            "no '## \\[Unreleased\\]' section",
        ),
        (
            CHANGELOG.replace(
                "### Added\n\n- A new flag.\n\n### Fixed\n\n- A crash on empty input.\n\n", "", 1
            ),
            "0.3.0",
            "nothing is listed",
        ),
        ("## [Unreleased]\n", "0.3.0", "nothing is listed"),
        ("## [Unreleased]", "0.3.0", "nothing is listed"),
    ],
)
def test_cut_changelog_blocks(cut: ModuleType, text: str, version: str, fragment: str) -> None:
    with pytest.raises(cut.Blocked, match=fragment):
        cut.cut_changelog(text, version, "2026-12-31", "v0.2.0")


def test_release_branch_is_a_house_branch_name(cut: ModuleType) -> None:
    assert cut.release_branch("0.10.2") == "chore/release-v0-10-2"


# One changelog line: no surrounding space, which cutting a section may trim.
ENTRY = (
    st.text(alphabet=st.characters(categories=["L", "N", "Zs"]), min_size=1, max_size=30)
    .map(str.strip)
    .filter(bool)
)


@given(st.lists(ENTRY, min_size=1, max_size=5), st.lists(ENTRY, max_size=3))
def test_cutting_keeps_every_line_and_empties_unreleased(new: list[str], old: list[str]) -> None:
    older = "\n## [0.1.0] - 2026-01-01\n\n" + "".join(f"- {e}\n" for e in old) if old else ""
    text = "# Changelog\n\n## [Unreleased]\n\n" + "".join(f"- {e}\n" for e in new) + older
    cut_text, section = MODULE.cut_changelog(text, "0.2.0", "2026-12-31", "v0.1.0")
    assert MODULE.unreleased_entries(cut_text) == ""
    assert MODULE.released_versions(cut_text)[0] == "0.2.0"
    assert [line for line in section.splitlines() if line.startswith("- ")] == [
        f"- {e}" for e in new
    ]
    added = "## [0.2.0] - 2026-12-31\n\n"
    assert cut_text.replace(added, "", 1) == text


# --- tag_reasons ------------------------------------------------------------------

RELEASED = CHANGELOG.replace(
    "### Added\n\n- A new flag.\n\n### Fixed\n\n- A crash on empty input.\n\n",
    "## [0.3.0] - 2026-12-31\n\n- A new flag.\n\n",
    1,
)


def test_a_released_untagged_version_can_be_tagged(cut: ModuleType) -> None:
    assert cut.tag_reasons("0.3.0", RELEASED, (0, 2, 0), ["v0.2.0"], ["v0.2.0"]) == []


@pytest.mark.parametrize(
    ("version", "changelog", "local", "remote", "fragment"),
    [
        ("0.3", RELEASED, [], [], "not X.Y.Z"),
        ("0.3.0", None, [], [], "has no CHANGELOG.md"),
        ("0.4.0", RELEASED, [], [], "no section for 0.4.0"),
        ("0.2.0", CHANGELOG, ["v0.2.0"], ["v0.2.0"], "lists entries under"),
        ("0.2.0", RELEASED, ["v0.2.0"], ["v0.2.0"], "already exists on origin"),
        ("0.3.0", RELEASED, ["v0.3.0"], ["v0.2.0"], "exists in this clone but not on origin"),
        ("0.2.0", RELEASED, [], ["v0.5.0"], "not above the latest tag"),
    ],
)
def test_tag_reasons(
    cut: ModuleType,
    version: str,
    changelog: str | None,
    local: list[str],
    remote: list[str],
    fragment: str,
) -> None:
    latest = cut.latest_version([*local, *remote])
    reasons = cut.tag_reasons(version, changelog, latest, local, remote)
    assert any(fragment in reason for reason in reasons), reasons


# --- The steps, with git stubbed --------------------------------------------------


def done(
    stdout: str = "", returncode: int = 0, stderr: str = ""
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(["git"], returncode, stdout, stderr)


class FakeGit:
    """Answers git by the first words of the command; records what was run."""

    def __init__(self, answers: dict[str, subprocess.CompletedProcess[str]]) -> None:
        self.answers = answers
        self.calls: list[list[str]] = []

    def __call__(
        self, args: list[str], cwd: str | None = None, **_: Any
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        for prefix, answer in self.answers.items():
            if " ".join(args).startswith(prefix):
                return answer
        return done()

    def ran(self, prefix: str) -> bool:
        return any(" ".join(call).startswith(prefix) for call in self.calls)


def stub_repo(
    cut: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    root: Path,
    local_tags: list[str],
    answers: dict[str, subprocess.CompletedProcess[str]],
) -> FakeGit:
    facts = {"root": str(root), "default": "origin/main", "target": SHA, "local_tags": local_tags}
    monkeypatch.setattr(cut, "gather", lambda need_work_tree: dict(facts))
    git = FakeGit(answers)
    monkeypatch.setattr(cut, "run_git", git)
    return git


def test_prepare_is_a_dry_run_until_apply(
    cut: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "CHANGELOG.md").write_text(CHANGELOG, encoding="utf-8")
    log = done("feat: add a flag\n\0fix: stop a crash\n\0")
    stub_repo(cut, monkeypatch, tmp_path, ["v0.1.0", "v0.2.0"], {"log": log})

    assert cut.main(["prepare", "--date", "2026-12-31"]) == 0

    out = capsys.readouterr().out
    assert out.startswith("WOULD_PREPARE\n  version: 0.3.0 (minor: 1 feat, 1 fix since v0.2.0)\n")
    assert "  branch: chore/release-v0-3-0\n  subject: chore(release): v0.3.0\n" in out
    assert "    ## [0.3.0] - 2026-12-31\n" in out
    assert (tmp_path / "CHANGELOG.md").read_text(encoding="utf-8") == CHANGELOG

    assert cut.main(["prepare", "--date", "2026-12-31", "--apply"]) == 0

    assert capsys.readouterr().out.startswith("PREPARED\n")
    written = (tmp_path / "CHANGELOG.md").read_text(encoding="utf-8")
    assert written == cut.cut_changelog(CHANGELOG, "0.3.0", "2026-12-31", "v0.2.0")[0]


def test_prepare_blocks_without_a_changelog(
    cut: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    stub_repo(cut, monkeypatch, tmp_path, ["v0.2.0"], {})

    assert cut.main(["prepare", "--bump", "patch", "--apply"]) == 2
    assert "blocked: cannot read CHANGELOG.md" in capsys.readouterr().out


def tag_answers(
    **extra: subprocess.CompletedProcess[str],
) -> dict[str, subprocess.CompletedProcess[str]]:
    answers = {
        "show": done(RELEASED),
        "ls-remote": done(f"{SHA}\trefs/tags/v0.2.0\n{SHA}\trefs/tags/v0.2.0^{{}}\n"),
    }
    return {**answers, **extra}


def test_tag_is_a_dry_run_until_apply(
    cut: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    git = stub_repo(cut, monkeypatch, tmp_path, ["v0.2.0"], tag_answers())

    assert cut.main(["tag"]) == 0

    out = capsys.readouterr().out
    assert out.startswith(f"WOULD_TAG\n  tag: v0.3.0\n  commit: {SHA[:12]} (head of origin/main)\n")
    assert f"would run: git tag --sign --message v0.3.0 v0.3.0 {SHA}" in out
    assert "would run: git push origin refs/tags/v0.3.0" in out
    assert not git.ran("tag")
    assert not git.ran("push")


def test_tag_signs_then_pushes_the_one_tag(
    cut: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    git = stub_repo(cut, monkeypatch, tmp_path, ["v0.2.0"], tag_answers())

    assert cut.main(["tag", "--apply"]) == 0

    assert capsys.readouterr().out.startswith("TAGGED\n  tag: v0.3.0\n")
    changing = [c for c in git.calls if c[0] in ("tag", "push")]
    assert changing == [
        ["tag", "--sign", "--message", "v0.3.0", "v0.3.0", SHA],
        ["push", "origin", "refs/tags/v0.3.0"],
    ]


def test_tag_notes_a_repo_without_a_release_workflow(
    cut: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    stub_repo(cut, monkeypatch, tmp_path, [], tag_answers(**{"cat-file": done(returncode=1)}))

    assert cut.main(["tag"]) == 0
    assert "note: the repo has no .github/workflows/release.yml" in capsys.readouterr().out


def test_tag_blocks_and_runs_nothing_when_the_version_is_tagged(
    cut: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    git = stub_repo(cut, monkeypatch, tmp_path, ["v0.2.0"], tag_answers())

    assert cut.main(["tag", "--version", "0.2.0", "--apply"]) == 2

    assert "blocked: tag v0.2.0 already exists on origin" in capsys.readouterr().out
    assert not git.ran("tag")
    assert not git.ran("push")


def test_a_failed_signing_pushes_nothing(
    cut: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    failed = done(returncode=128, stderr="error: gpg failed to sign the data")
    git = stub_repo(cut, monkeypatch, tmp_path, [], tag_answers(**{"tag --sign": failed}))

    assert cut.main(["tag", "--apply"]) == 1

    out = capsys.readouterr().out
    assert "error: error: gpg failed to sign the data" in out
    assert "nothing was pushed" in out
    assert not git.ran("push")


def test_a_failed_push_removes_the_local_tag(
    cut: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    refused = done(returncode=1, stderr="remote: refused")
    git = stub_repo(cut, monkeypatch, tmp_path, [], tag_answers(push=refused))

    assert cut.main(["tag", "--apply"]) == 1

    out = capsys.readouterr().out
    assert "error: remote: refused" in out
    assert "nothing was pushed; the local tag was removed" in out
    assert git.ran("tag --delete v0.3.0")
