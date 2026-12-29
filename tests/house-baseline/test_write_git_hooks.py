"""Tests for the repo-baseline skill's write_git_hooks script.

Loads plugins/house-baseline/skills/repo-baseline/scripts/write_git_hooks.py
by path. Rendering is tested against the real template, so a template edit
that breaks an adaptation rule fails here; the file flow runs in a temp
directory.
"""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "plugins/house-baseline/skills/repo-baseline/scripts/write_git_hooks.py"
CI_TEXT = """
uvx --exclude-newer "3 days" zizmor@1.2.3 .github/
uvx --exclude-newer "3 days" typos@4.5.6
uvx --exclude-newer "3 days" --from betterleaks-cli@7.8.9 betterleaks git . --redact
npx --yes markdownlint-cli2@0.1.2 "**/*.md"
"""


@pytest.fixture(scope="module")
def wgh() -> ModuleType:
    spec = importlib.util.spec_from_file_location("write_git_hooks", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def template(wgh: ModuleType) -> str:
    return wgh.TEMPLATE.read_text(encoding="utf-8")


def hook_ids(text: str) -> list[str]:
    return [
        line.split("id: ")[1] for line in text.splitlines() if line.lstrip().startswith("- id:")
    ]


BUILTIN = [
    "check-merge-conflict",
    "check-case-conflict",
    "check-added-large-files",
    "check-yaml",
    "check-toml",
]


# --- Rendering ------------------------------------------------------------


def test_a_light_repo_keeps_the_builtin_hooks_and_the_secret_scan(
    wgh: ModuleType, template: str
) -> None:
    text = wgh.render(template, False, "", False)
    assert hook_ids(text) == [*BUILTIN, "betterleaks"]
    assert wgh.PLAIN_PIN_NOTE in text


def test_a_gated_repo_keeps_every_hook_its_ci_names(wgh: ModuleType, template: str) -> None:
    text = wgh.render(template, True, CI_TEXT, False)
    assert hook_ids(text) == [*BUILTIN, "betterleaks", "typos", "markdownlint-cli2", "zizmor"]
    assert wgh.CI_PIN_NOTE in text


def test_a_tool_ci_does_not_name_loses_its_hook(wgh: ModuleType, template: str) -> None:
    text = wgh.render(template, True, "uvx typos@1.0.0\nrun: zizmor .github/", False)
    assert hook_ids(text) == [*BUILTIN, "betterleaks", "typos", "zizmor"]


def test_workflow_text_does_not_gate_a_repo_without_a_workflow(
    wgh: ModuleType, template: str
) -> None:
    assert hook_ids(wgh.render(template, False, CI_TEXT, False))[-1] == "betterleaks"


def test_each_tool_takes_the_version_ci_pins(wgh: ModuleType, template: str) -> None:
    text = wgh.render(template, True, CI_TEXT, False)
    for pin in (
        "zizmor==1.2.3",
        "typos==4.5.6",
        "betterleaks-cli==7.8.9",
        "markdownlint-cli2@0.1.2",
    ):
        assert f"additional_dependencies: [{pin}]" in text


def test_a_tool_ci_names_without_a_pin_keeps_the_template_version(
    wgh: ModuleType, template: str
) -> None:
    text = wgh.render(template, True, "run: bunx markdownlint-cli2", False)
    assert wgh.HOOK_PIN_RE.search(template.split("id: markdownlint-cli2")[1]).group(0) in text


def test_a_pin_of_another_tool_with_the_same_ending_is_not_taken(wgh: ModuleType) -> None:
    assert wgh.ci_pin("typos", "uvx not-typos@9.9.9") is None
    assert wgh.ci_pin("typos", "uvx typos@1.53.0 --diff") == "1.53.0"


def test_an_ignore_file_is_passed_to_betterleaks(wgh: ModuleType, template: str) -> None:
    text = wgh.render(template, False, "", True)
    assert "--no-banner --ignore-file .betterleaksignore\n" in text
    assert "adds `--ignore-file" not in text
    assert "adds `--ignore-file" in wgh.render(template, False, "", False)


def test_the_notes_for_adapting_by_hand_are_gone(wgh: ModuleType, template: str) -> None:
    assert "Gated tier only" in template
    for gated in (True, False):
        text = wgh.render(template, gated, CI_TEXT, False)
        assert "Gated tier only" not in text
        assert "a glob" not in text
        assert text.endswith("\n")
        assert not text.endswith("\n\n")
        assert "\n\n\n" not in text


# --- Outcomes and the file flow -------------------------------------------


@pytest.mark.parametrize(
    ("current", "apply", "refresh", "outcome"),
    [
        ("same", True, False, "UNCHANGED"),
        (None, False, False, "WOULD_WRITE"),
        (None, True, False, "WROTE"),
        ("other", True, False, "KEPT"),
        ("other", False, True, "WOULD_WRITE"),
        ("other", True, True, "WROTE"),
    ],
)
def test_outcomes(
    wgh: ModuleType, current: str | None, apply: bool, refresh: bool, outcome: str
) -> None:
    assert wgh.decide(current, "same", apply, refresh) == outcome


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / ".git").mkdir()
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "ci.yml").write_text("run: make check\n", encoding="utf-8")
    (tmp_path / "Makefile").write_text(CI_TEXT, encoding="utf-8")
    return tmp_path


def run(wgh: ModuleType, repo: Path, *extra: str) -> tuple[str, str]:
    return wgh.run(wgh.parse_args(["--repo-dir", str(repo), *extra]))


def test_a_dry_run_prints_the_file_and_writes_nothing(wgh: ModuleType, repo: Path) -> None:
    outcome, detail = run(wgh, repo)
    assert outcome == "WOULD_WRITE"
    assert "typos==4.5.6" in detail
    assert not (repo / wgh.TARGET_NAME).exists()


def test_apply_writes_and_a_second_run_is_unchanged(wgh: ModuleType, repo: Path) -> None:
    assert run(wgh, repo, "--apply")[0] == "WROTE"
    assert "zizmor==1.2.3" in (repo / wgh.TARGET_NAME).read_text(encoding="utf-8")
    assert run(wgh, repo, "--apply")[0] == "UNCHANGED"


def test_a_file_with_hooks_of_its_own_is_kept_until_refresh(wgh: ModuleType, repo: Path) -> None:
    target = repo / wgh.TARGET_NAME
    target.write_text("repos: []\n", encoding="utf-8")
    assert run(wgh, repo, "--apply")[0] == "KEPT"
    assert target.read_text(encoding="utf-8") == "repos: []\n"
    assert run(wgh, repo, "--apply", "--refresh")[0] == "WROTE"


def test_only_the_auto_close_workflow_leaves_a_repo_light(wgh: ModuleType, repo: Path) -> None:
    workflows = repo / ".github" / "workflows"
    (workflows / "ci.yml").rename(workflows / "close-outside-contributions.yml")
    assert hook_ids(run(wgh, repo)[1])[-1] == "betterleaks"


def test_a_directory_that_is_not_a_work_tree_fails(wgh: ModuleType, tmp_path: Path) -> None:
    outcome, detail = run(wgh, tmp_path)
    assert outcome == "FAILED"
    assert "not a git work tree" in detail
