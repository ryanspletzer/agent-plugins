"""Tests for the repo-baseline skill's scaffold_repo script.

Loads plugins/house-baseline/skills/repo-baseline/scripts/scaffold_repo.py by
path and runs it against repos in tmp_path, with the real templates, so a
template or reference edit that breaks the scaffold fails here. No network.
"""

import importlib.util
import json
import re
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

REPO = Path(__file__).resolve().parents[2]
SKILL = REPO / "plugins/house-baseline/skills/repo-baseline"
SCRIPT = SKILL / "scripts/scaffold_repo.py"
ASSETS = SKILL / "assets"
CI = ".github/workflows/ci.yml"
EVERY_REPO = [
    "README.md",
    "AGENTS.md",
    ".gitignore",
    ".editorconfig",
    ".gitattributes",
    ".markdownlint.yaml",
    ".gitmessage",
    ".pre-commit-config.yaml",
    ".vscode/extensions.json",
]
GATED = [".github/dependabot.yml", CI, ".github/zizmor.yml", ".typos.toml", ".npmrc"]
PUBLIC = ["LICENSE", "SECURITY.md"]


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("scaffold_repo", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses resolves annotations through sys.modules
    spec.loader.exec_module(module)
    return module


SR = load()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "demo-repo"
    (root / ".git").mkdir(parents=True)
    return root


def go(path: Path, *flags: str) -> dict[str, Any]:
    return SR.run(SR.parse_args(["--repo-dir", str(path), *flags]))


def created(result: dict[str, Any]) -> list[str]:
    return [item["path"] for item in result["created"]]


def snapshot(path: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(path)): p.read_bytes()
        for p in path.rglob("*")
        if p.is_file() and ".git/" not in f"{p.relative_to(path)}/"
    }


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def hook_ids(text: str) -> list[str]:
    return re.findall(r"^ *- id: ([\w-]+)$", text, re.MULTILINE)


# --- What each tier gets ----------------------------------------------------


def test_a_gated_repo_gets_the_base_and_ci_files(repo: Path) -> None:
    result = go(repo)
    assert result["outcome"] == "WOULD_CHANGE"
    assert result["tier"] == "gated"
    assert created(result) == EVERY_REPO + GATED


def test_a_public_repo_adds_license_and_security_policy(repo: Path) -> None:
    assert created(go(repo, "--public")) == EVERY_REPO + GATED + PUBLIC


def test_a_light_repo_gets_no_ci_files(repo: Path) -> None:
    result = go(repo, "--light")
    assert result["tier"] == "light"
    assert created(result) == EVERY_REPO


def test_the_base_files_are_the_ones_the_checker_requires() -> None:
    assert set(SR.wanted_paths(gated=False, public=False)) == set(SR.checker.REQUIRED_ROOT_FILES)


def test_light_and_public_together_are_blocked(repo: Path) -> None:
    result = go(repo, "--light", "--public", "--apply")
    assert result["outcome"] == "BLOCKED"
    assert snapshot(repo) == {}


def test_blocked_without_git_or_directory(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    assert go(plain, "--apply")["outcome"] == "BLOCKED"
    assert go(tmp_path / "nope")["outcome"] == "BLOCKED"
    assert list(plain.iterdir()) == []


@pytest.mark.parametrize(
    "origin",
    [
        "https://github.com/someone-else/project.git",
        "git@github.com:someone-else/project.git",
        "ssh://git@github.com/Someone-Else/project",
    ],
)
def test_a_clone_of_someone_elses_repo_is_blocked(
    repo: Path, monkeypatch: pytest.MonkeyPatch, origin: str
) -> None:
    monkeypatch.setattr(SR.install_git_hooks, "origin_url", lambda _path: origin)
    result = go(repo, "--apply")
    assert result["outcome"] == "BLOCKED"
    assert "someone-else" in result["error"].lower()
    assert snapshot(repo) == {}


@pytest.mark.parametrize(
    "origin",
    [
        None,
        "https://github.com/ryanspletzer/project.git",
        "git@github.com:RyanSpletzer/project.git",
        "https://gitlab.example/other/project.git",
    ],
)
def test_an_owned_or_originless_clone_is_scaffolded(
    repo: Path, monkeypatch: pytest.MonkeyPatch, origin: str | None
) -> None:
    monkeypatch.setattr(SR, "fork_state", lambda _slug: "owned")
    monkeypatch.setattr(SR.install_git_hooks, "origin_url", lambda _path: origin)
    assert go(repo)["outcome"] == "WOULD_CHANGE"


OWNED = "https://github.com/ryanspletzer/project.git"


def test_a_fork_under_the_owners_account_is_blocked(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = []
    monkeypatch.setattr(SR.install_git_hooks, "origin_url", lambda _path: OWNED)
    monkeypatch.setattr(SR, "fork_state", lambda slug: asked.append(slug) or "fork")
    result = go(repo, "--apply")
    assert asked == ["ryanspletzer/project"]
    assert result["outcome"] == "BLOCKED"
    assert "ryanspletzer/project is a fork" in result["error"]
    assert snapshot(repo) == {}


@pytest.mark.parametrize("state", ["owned", "absent"])
def test_an_owned_repo_or_one_not_on_github_yet_is_scaffolded(
    repo: Path, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    monkeypatch.setattr(SR.install_git_hooks, "origin_url", lambda _path: OWNED)
    monkeypatch.setattr(SR, "fork_state", lambda _slug: state)
    result = go(repo)
    assert result["outcome"] == "WOULD_CHANGE"
    assert result["notes"] == []


def test_a_fork_check_that_cannot_answer_is_a_note(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(SR.install_git_hooks, "origin_url", lambda _path: OWNED)
    monkeypatch.setattr(SR, "fork_state", lambda _slug: "unknown: gh is not installed")
    result = go(repo)
    assert result["outcome"] == "WOULD_CHANGE"
    assert result["notes"] == [
        "Could not check whether ryanspletzer/project is a fork (gh is not installed); "
        "the baseline does not apply to a fork, so confirm it is not one."
    ]


def test_no_fork_check_without_a_github_origin(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def never(_slug: str) -> str:
        raise AssertionError("fork_state was called")

    monkeypatch.setattr(SR, "fork_state", never)
    for origin in (None, "https://gitlab.example/other/project.git"):
        monkeypatch.setattr(SR.install_git_hooks, "origin_url", lambda _path, o=origin: o)
        assert go(repo)["outcome"] == "WOULD_CHANGE"
    monkeypatch.setattr(
        SR.install_git_hooks, "origin_url", lambda _path: "https://github.com/other/project"
    )
    assert go(repo)["outcome"] == "BLOCKED"


@pytest.mark.parametrize(
    ("returncode", "stdout", "stderr", "state"),
    [
        (0, "true\n", "", "fork"),
        (0, "false\n", "", "owned"),
        (1, "", "gh: Not Found (HTTP 404)\n", "absent"),
        (1, '{"message":"Not Found"}', "gh: Not Found (HTTP 404)", "absent"),
        (4, "", "To get started with GitHub CLI, please run:  gh auth login\n", "unknown: To get"),
        (1, "", "", "unknown: gh gave no answer"),
        (0, "null\n", "", "unknown: gh gave no answer"),
    ],
)
def test_reading_the_fork_answer(returncode: int, stdout: str, stderr: str, state: str) -> None:
    assert SR.read_fork_answer(returncode, stdout, stderr).startswith(state)


def test_fork_state_without_gh_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(*_args: object, **_kwargs: object) -> None:
        raise FileNotFoundError

    monkeypatch.setattr(SR.subprocess, "run", missing)
    assert SR.fork_state("a/b") == "unknown: gh is not installed"


@pytest.mark.parametrize(
    ("origin", "slug"),
    [
        ("https://github.com/a/b.git", "a/b"),
        ("git@github.com:a/b.git", "a/b"),
        ("ssh://git@github.com/a/b/", "a/b"),
        ("https://gitlab.example/a/b.git", None),
        (None, None),
    ],
)
def test_origin_slug(origin: str | None, slug: str | None) -> None:
    assert SR.origin_slug(origin) == slug


def test_owner_names_whose_repos_are_scaffolded(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        SR.install_git_hooks, "origin_url", lambda _path: "https://github.com/acme/project"
    )
    monkeypatch.setattr(SR, "fork_state", lambda _slug: "owned")
    assert go(repo)["outcome"] == "BLOCKED"
    assert go(repo, "--owner", "acme")["outcome"] == "WOULD_CHANGE"


def test_a_linked_worktree_is_scaffolded(tmp_path: Path) -> None:
    root = tmp_path / "tree"
    root.mkdir()
    (root / ".git").write_text("gitdir: /elsewhere/.git/worktrees/tree\n", encoding="utf-8")
    assert go(root, "--apply")["outcome"] == "CHANGED"
    assert (root / "AGENTS.md").is_file()


# --- What is written --------------------------------------------------------


def test_copied_files_match_their_templates(repo: Path) -> None:
    go(repo, "--public", "--apply")
    copies = {**SR.COPIED, **SR.GATED_COPIED, **SR.PUBLIC_COPIED}
    assert len(copies) == 10
    for path, asset in copies.items():
        assert (repo / path).read_bytes() == (ASSETS / asset).read_bytes(), path


def test_stubs_are_named_after_the_repo(repo: Path) -> None:
    go(repo, "--apply")
    assert read(repo / "README.md").startswith("# demo-repo\n")
    assert read(repo / "AGENTS.md").startswith("# demo-repo\n")
    assert "## Commands" in read(repo / "AGENTS.md")


def test_extensions_are_the_base_list_in_the_reference(repo: Path) -> None:
    go(repo, "--apply")
    listed = json.loads(read(repo / ".vscode/extensions.json"))["recommendations"]
    reference = read(SKILL / "references/standard-files.md")
    table = reference.split("Every repo lists these base extensions")[1].split("\n\n")[1]
    assert listed == re.findall(r"^\| `([\w.-]+)` \|", table, re.MULTILINE)


def test_gitmessage_is_the_template_and_starts_blank(repo: Path) -> None:
    go(repo, "--apply")
    text = read(repo / ".gitmessage")
    assert text == read(ASSETS / "gitmessage")
    assert text.startswith("\n#")


def test_a_gated_repo_keeps_the_ci_hooks_at_the_workflow_pins(repo: Path) -> None:
    go(repo, "--apply")
    hooks = read(repo / ".pre-commit-config.yaml")
    assert hook_ids(hooks)[-4:] == ["betterleaks", "typos", "markdownlint-cli2", "zizmor"]
    workflow = read(repo / CI)
    for name, sep, version in re.findall(
        r"additional_dependencies: \[([\w.-]+)(==|@)([\w.]+)\]", hooks
    ):
        assert sep
        assert f"{name}@{version}" in workflow


def test_a_light_repo_keeps_only_the_secret_scan_hook(repo: Path) -> None:
    go(repo, "--light", "--apply")
    hooks = read(repo / ".pre-commit-config.yaml")
    assert "betterleaks" in hook_ids(hooks)
    assert not {"typos", "markdownlint-cli2", "zizmor"} & set(hook_ids(hooks))


def test_an_ignore_file_is_passed_to_the_secret_scan(repo: Path) -> None:
    (repo / ".betterleaksignore").write_text("# none yet\n", encoding="utf-8")
    go(repo, "--apply")
    assert "--ignore-file .betterleaksignore" in read(repo / ".pre-commit-config.yaml")


def test_written_files_use_lf_and_end_with_a_newline(repo: Path) -> None:
    go(repo, "--public", "--apply")
    for path, data in snapshot(repo).items():
        assert b"\r" not in data, path
        assert data.endswith(b"\n"), path


# --- The CI template --------------------------------------------------------


def test_the_ci_template_follows_the_workflow_rules() -> None:
    text = read(ASSETS / "ci.yml")
    assert "\npermissions:\n  contents: read\n" in text
    uses = re.findall(r"uses: (\S+)", text)
    assert uses
    for action in uses:
        assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", action), action
    assert text.count("actions/checkout@") == text.count("persist-credentials: false")
    assert "name: CI Summary" in text
    assert "fetch-depth: 0" in text
    assert SR.checker.missing_ci_tools(text) == []


def test_the_summary_job_needs_every_other_job() -> None:
    text = read(ASSETS / "ci.yml")
    jobs = re.findall(r"^  ([\w-]+):$", text.split("\njobs:\n")[1], re.MULTILINE)
    needs = re.search(r"needs: \[([^\]]+)\]", text)
    assert needs is not None
    assert jobs[-1] == "summary"
    assert [name.strip() for name in needs.group(1).split(",")] == jobs[:-1]


def test_every_fresh_resolve_in_the_ci_template_carries_the_cool_down() -> None:
    text = read(ASSETS / "ci.yml")
    for line in text.splitlines():
        if "uvx " in line:
            assert '--exclude-newer "3 days"' in line, line
    assert 'test "$(npm config get min-release-age)" = "3"' in text
    assert "min-release-age=3" in read(ASSETS / "npmrc")


def test_the_ci_template_pins_what_the_hook_template_pins() -> None:
    ci = read(ASSETS / "ci.yml")
    pins = re.findall(
        r"additional_dependencies: \[([\w.-]+)(?:==|@)([\w.]+)\]",
        read(ASSETS / "pre-commit-config.yaml"),
    )
    assert len(pins) == 4
    for name, version in pins:
        assert f"{name}@{version}" in ci


def test_the_license_template_is_the_unlicense() -> None:
    assert (ASSETS / "LICENSE").read_bytes() == (REPO / "LICENSE").read_bytes()


# --- Existing files ---------------------------------------------------------


def test_dry_run_writes_nothing(repo: Path) -> None:
    result = go(repo, "--public")
    assert result["outcome"] == "WOULD_CHANGE"
    assert snapshot(repo) == {}


def test_apply_twice_changed_then_in_sync(repo: Path) -> None:
    assert go(repo, "--public", "--apply")["outcome"] == "CHANGED"
    before = snapshot(repo)
    again = go(repo, "--public", "--apply")
    assert again["outcome"] == "IN_SYNC"
    assert again["created"] == []
    assert again["next_steps"] == []
    assert snapshot(repo) == before


def test_existing_files_are_kept_byte_for_byte(repo: Path) -> None:
    (repo / "README.md").write_bytes(b"mine\r\n")
    (repo / ".editorconfig").write_bytes(b"root = false\n")
    (repo / ".vscode").mkdir()
    (repo / ".vscode/extensions.json").write_bytes(b'{"recommendations": ["a.b"]}')
    result = go(repo, "--apply")
    assert result["outcome"] == "CHANGED"
    assert result["kept"] == ["README.md", ".editorconfig", ".vscode/extensions.json"]
    assert (repo / "README.md").read_bytes() == b"mine\r\n"
    assert (repo / ".editorconfig").read_bytes() == b"root = false\n"
    assert (repo / ".vscode/extensions.json").read_bytes() == b'{"recommendations": ["a.b"]}'


@pytest.mark.parametrize("name", ["LICENSE.md", "LICENCE", "COPYING", "license.txt"])
def test_a_license_under_another_name_is_respected(repo: Path, name: str) -> None:
    (repo / name).write_text("MIT\n", encoding="utf-8")
    result = go(repo, "--public", "--apply")
    assert "LICENSE" not in created(result)
    assert "LICENSE" not in result["kept"]
    assert not (repo / "LICENSE").exists()
    assert "SECURITY.md" in created(result)


def test_a_repo_with_another_workflow_gets_no_second_ci(repo: Path) -> None:
    workflows = repo / ".github/workflows"
    workflows.mkdir(parents=True)
    (workflows / "test.yml").write_text(
        'run: uvx --exclude-newer "3 days" typos@9.9.9\n', encoding="utf-8"
    )
    result = go(repo, "--apply")
    assert CI not in created(result)
    assert CI not in result["kept"]
    assert not (repo / CI).exists()
    assert any("was not added" in note for note in result["notes"])
    hooks = read(repo / ".pre-commit-config.yaml")
    assert "typos==9.9.9" in hooks
    assert "zizmor" not in hook_ids(hooks)


def test_the_closing_workflow_alone_does_not_count_as_ci(repo: Path) -> None:
    workflows = repo / ".github/workflows"
    workflows.mkdir(parents=True)
    (workflows / "close-outside-contributions.yml").write_text("name: x\n", encoding="utf-8")
    assert CI in created(go(repo))


def test_light_on_a_repo_with_a_workflow_says_it_is_gated(repo: Path) -> None:
    go(repo, "--apply")
    result = go(repo, "--light")
    assert result["outcome"] == "IN_SYNC"
    assert any("makes it gated" in note for note in result["notes"])


def test_a_claude_md_is_noted_and_left(repo: Path) -> None:
    (repo / "CLAUDE.md").write_text("x\n", encoding="utf-8")
    result = go(repo, "--apply")
    assert any("CLAUDE.md" in note for note in result["notes"])
    assert read(repo / "CLAUDE.md") == "x\n"


def test_a_file_that_appears_mid_run_is_not_overwritten(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = SR.collect

    def racing(root: Path, gated: bool, public: bool, owner: str) -> Any:
        plan = real(root, gated, public, owner)
        (root / "AGENTS.md").write_text("late\n", encoding="utf-8")
        return plan

    monkeypatch.setattr(SR, "collect", racing)
    result = go(repo, "--apply")
    assert result["outcome"] == "FAILED"
    assert read(repo / "AGENTS.md") == "late\n"


# --- Reporting --------------------------------------------------------------


def test_next_steps_follow_what_was_created(repo: Path) -> None:
    steps = "\n".join(go(repo, "--public")["next_steps"])
    assert "write_ci_badge.py" in steps
    assert "apply_repo_baseline.py" in steps
    private = "\n".join(go(repo)["next_steps"])
    assert "write_ci_badge.py" not in private
    light = "\n".join(go(repo, "--light")["next_steps"])
    assert "Add a job per language" not in light


def test_report_lists_created_and_kept(repo: Path) -> None:
    (repo / "README.md").write_text("# mine\n", encoding="utf-8")
    text = SR.render(go(repo), apply=False)
    assert text.splitlines()[0].startswith("WOULD_CHANGE: ")
    assert "- Would create AGENTS.md (a stub to fill in)" in text
    assert "Already there, left alone: README.md" in text
    assert "~/" not in text


def test_json_output_shape(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "argv", ["scaffold_repo.py", "--repo-dir", str(repo), "--json"])
    with pytest.raises(SystemExit) as exit_info:
        SR.main()
    assert exit_info.value.code == 0
    data = json.loads(capsys.readouterr().out)
    assert set(data) == {
        "outcome",
        "path",
        "tier",
        "public",
        "created",
        "kept",
        "notes",
        "next_steps",
        "error",
    }
    assert set(data["created"][0]) == {"path", "source"}


def test_exit_codes() -> None:
    assert SR.EXIT_CODES == {
        "IN_SYNC": 0,
        "WOULD_CHANGE": 0,
        "CHANGED": 0,
        "BLOCKED": 2,
        "FAILED": 1,
    }


# --- Properties -------------------------------------------------------------

ALL_PATHS = EVERY_REPO + GATED + PUBLIC


@given(
    present=st.sets(st.sampled_from(ALL_PATHS)),
    gated=st.booleans(),
    public=st.booleans(),
    has_workflow=st.booleans(),
)
def test_a_plan_never_touches_what_exists_and_covers_the_rest(
    present: set[str], gated: bool, public: bool, has_workflow: bool
) -> None:
    assets = SR.read_assets()
    if CI in present:
        has_workflow = True
    creates, kept, _notes = SR.plan_repo(
        "demo", set(present), assets, gated, public, "", has_workflow
    )
    made = [c.path for c in creates]
    wanted = SR.wanted_paths(gated, public)
    assert not set(made) & present
    assert len(made) == len(set(made))
    assert set(kept) == present & set(wanted)
    skipped = set(wanted) - set(made) - set(kept)
    assert skipped <= {CI}
    if skipped:
        assert has_workflow
    assert all(c.text.endswith("\n") for c in creates)
