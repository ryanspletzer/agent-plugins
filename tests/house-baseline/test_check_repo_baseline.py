"""Pure-logic tests for the repo-baseline checker's CI and code scanning checks.

Loads plugins/house-baseline/skills/repo-baseline/scripts/check_repo_baseline.py by path.
The functions that read GitHub are stubbed. No network.
"""

from __future__ import annotations

import datetime
import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "plugins/house-baseline/skills/repo-baseline/scripts/check_repo_baseline.py"
ASSETS = SCRIPT.parent.parent / "assets"
OWNER = "ryanspletzer"
ALL_TOOLS = "markdownlint-cli2 actionlint zizmor betterleaks typos"
CONFIGS = {".github/zizmor.yml", ".typos.toml"}
CI = ".github/workflows/ci.yml"
RELEASE = ".github/workflows/release.yml"
CHANGELOG_STEP = 'run: grep -qF "## [${GITHUB_REF_NAME#v}]" CHANGELOG.md'


@pytest.fixture(scope="module")
def cb() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_repo_baseline_under_test", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def stub_files(cb: ModuleType, monkeypatch: pytest.MonkeyPatch, files: dict[str, str]) -> None:
    """Serve raw file reads from `files`, keyed by repo path."""

    def fake_get(path: str, raw: bool = False) -> str:
        assert raw
        return files[path.split("/contents/", 1)[1]]

    monkeypatch.setattr(cb, "gh_get", fake_get)


def test_every_tool_named_is_none_missing(cb: ModuleType) -> None:
    assert cb.missing_ci_tools(f"run: {ALL_TOOLS}") == []


def test_missing_tools_keep_the_house_order(cb: ModuleType) -> None:
    assert cb.missing_ci_tools("npx markdownlint-cli2 . && actionlint") == [
        "zizmor",
        "betterleaks",
        "typos",
    ]


@pytest.mark.parametrize("text", ["typos-cli", "my_typos", "notypos", "zizmorcore/zizmor-action"])
def test_a_tool_name_inside_a_longer_word_does_not_count(cb: ModuleType, text: str) -> None:
    missing = cb.missing_ci_tools(text)
    assert "typos" in missing
    assert "zizmor" in missing


def test_a_versioned_uvx_command_counts(cb: ModuleType) -> None:
    text = 'uvx --exclude-newer "3 days" zizmor@1.33.1 .github/\nuvx typos@1.53.0'
    missing = cb.missing_ci_tools(text)
    assert "zizmor" not in missing
    assert "typos" not in missing


def test_config_under_another_name_the_tool_reads_is_present(cb: ModuleType) -> None:
    assert cb.missing_ci_configs({"zizmor.yml", "_typos.toml"}) == []
    assert cb.missing_ci_configs({"README.md"}) == [".github/zizmor.yml", ".typos.toml"]


def test_config_assets_exist_for_every_required_config(cb: ModuleType) -> None:
    for path in cb.CI_CONFIG_FILES:
        assert (ASSETS / path.rsplit("/", 1)[-1].lstrip(".")).is_file()


def test_repo_without_a_code_workflow_is_not_checked(cb: ModuleType) -> None:
    paths = {"README.md", ".github/workflows/close-outside-contributions.yml"}
    assert cb.check_ci_tools(OWNER, "demo", paths, "") == []


def test_tools_named_only_in_the_makefile_count(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub_files(cb, monkeypatch, {"Makefile": f"check:\n\t{ALL_TOOLS}\n"})
    paths = {CI, "Makefile", *CONFIGS}
    assert cb.check_ci_tools(OWNER, "demo", paths, "run: make check") == []


def test_missing_tools_and_configs_are_each_a_finding(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub_files(cb, monkeypatch, {"package.json": '{"scripts": {"lint": "eslint ."}}'})
    text = "run: actionlint\nrun: npx markdownlint-cli2\nrun: zizmor .github/"
    assert cb.check_ci_tools(OWNER, "demo", {CI, "package.json"}, text) == [
        "CI does not run betterleaks",
        "CI does not run typos",
        "missing .github/zizmor.yml",
        "missing .typos.toml",
    ]


def test_unreadable_command_file_is_reported_not_guessed(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(path: str, raw: bool = False) -> str:
        raise cb.GhError(500, "HTTP 500")

    monkeypatch.setattr(cb, "gh_get", fail)
    assert cb.check_ci_tools(OWNER, "demo", {CI, "Makefile"}, ALL_TOOLS) == [
        "could not read Makefile (HTTP 500)"
    ]


def test_codeql_not_configured_names_the_languages(cb: ModuleType) -> None:
    setup = {"state": "not-configured", "languages": ["python", "actions", "javascript"]}
    assert cb.code_scanning_finding(setup, "") == (
        "CodeQL default setup is not configured (languages: javascript, python)"
    )


@pytest.mark.parametrize(
    ("setup", "workflow_text"),
    [
        (None, ""),
        ({"state": "configured", "languages": ["python"]}, ""),
        ({"state": "not-configured", "languages": []}, ""),
        ({"state": "not-configured", "languages": ["actions"]}, ""),
        (
            {"state": "not-configured", "languages": ["python"]},
            "uses: github/codeql-action/analyze@abc # v4",
        ),
    ],
)
def test_codeql_on_or_not_applicable_is_no_finding(
    cb: ModuleType, setup: dict[str, object] | None, workflow_text: str
) -> None:
    assert cb.code_scanning_finding(setup, workflow_text) is None


@pytest.mark.parametrize("status", [403, 404])
def test_code_scanning_unavailable_reads_as_none(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    def fail(path: str) -> object:
        raise cb.GhError(status, f"HTTP {status}")

    monkeypatch.setattr(cb, "gh_json", fail)
    assert cb.read_code_scanning(OWNER, "demo") is None


AI_SCAN_OFF = {
    "pr_scan": "disabled",
    "repository_scan": "disabled",
    "scheduled_repository_scan": "disabled",
}


def test_ai_scan_asset_turns_every_switch_off() -> None:
    assert json.loads((ASSETS / "repo-ai-scan.json").read_text()) == AI_SCAN_OFF


def test_ai_scan_switch_that_is_on_is_a_finding(cb: ModuleType) -> None:
    have = {**AI_SCAN_OFF, "pr_scan": "enabled"}
    assert cb.ai_scan_findings(have, AI_SCAN_OFF) == {
        "pr_scan": "AI Scan pr_scan is 'enabled', expected 'disabled'"
    }


@pytest.mark.parametrize("have", [None, AI_SCAN_OFF])
def test_ai_scan_off_or_unavailable_is_no_finding(
    cb: ModuleType, have: dict[str, str] | None
) -> None:
    assert cb.ai_scan_findings(have, AI_SCAN_OFF) == {}


@pytest.mark.parametrize("status", [403, 404])
def test_ai_scan_unavailable_reads_as_none(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    def fail(path: str) -> object:
        raise cb.GhError(status, f"HTTP {status}")

    monkeypatch.setattr(cb, "gh_json", fail)
    assert cb.read_ai_scan(OWNER, "demo") is None


def test_workflow_text_skips_the_auto_close_workflow(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    listing = [
        {"type": "file", "name": "ci.yml"},
        {"type": "file", "name": "close-outside-contributions.yml"},
        {"type": "file", "name": "notes.txt"},
        {"type": "dir", "name": "scripts"},
    ]
    monkeypatch.setattr(cb, "gh_json", lambda path: listing)
    stub_files(cb, monkeypatch, {CI: "name: CI"})
    assert cb.read_workflow_text(OWNER, "demo") == "name: CI"


def test_workflow_text_is_empty_without_a_workflows_directory(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(path: str) -> object:
        raise cb.GhError(404, "HTTP 404")

    monkeypatch.setattr(cb, "gh_json", fail)
    assert cb.read_workflow_text(OWNER, "demo") == ""


@pytest.mark.parametrize(
    ("term", "finding"),
    [
        (".editorconfig", "missing .editorconfig"),
        (".pre-commit-config.yaml", "missing .pre-commit-config.yaml"),
        (".vscode/extensions.json", "missing .vscode/extensions.json"),
        ("protect-main", "no ruleset named protect-main"),
        ("allow_squash_merge", "allow_squash_merge is True, expected False"),
        ("CodeQL", "CodeQL default setup is not configured (languages: python)"),
        ("secret_scanning", "secret_scanning is 'disabled', expected 'enabled'"),
        ("LICENSE", "missing LICENSE"),
        ("zizmor", "CI does not run zizmor"),
    ],
)
def test_an_excepted_term_matches_the_finding_that_names_it(
    cb: ModuleType, term: str, finding: str
) -> None:
    assert cb.is_excepted(finding, [term])


@pytest.mark.parametrize(
    ("term", "finding"),
    [
        (".github", "missing .github/zizmor.yml"),
        (".github", "missing .github/dependabot.yml"),
        ("main", "no ruleset named protect-main"),
        ("secret_scanning", "secret_scanning_push_protection is 'disabled', expected 'enabled'"),
        ("typos", "missing .typos.toml"),
        ("extensions.json", "missing .vscode/extensions.json"),
    ],
)
def test_a_term_that_is_part_of_a_longer_name_does_not_match(
    cb: ModuleType, term: str, finding: str
) -> None:
    assert not cb.is_excepted(finding, [term])


def test_excepted_findings_become_notes_and_the_rest_stay(cb: ModuleType) -> None:
    findings = ["missing .github/zizmor.yml", "missing .editorconfig", "note: empty repo"]
    assert cb.apply_exceptions(findings, [".github", ".editorconfig"]) == [
        "missing .github/zizmor.yml",
        "note: excepted in AGENTS.md: missing .editorconfig",
        "note: empty repo",
    ]


def test_repo_without_a_release_workflow_needs_no_changelog(cb: ModuleType) -> None:
    assert cb.check_changelog(OWNER, "demo", {CI, "README.md"}) == []


@pytest.mark.parametrize("workflow", [RELEASE, ".github/workflows/release.yaml"])
def test_release_workflow_without_a_changelog_is_a_finding(cb: ModuleType, workflow: str) -> None:
    assert cb.check_changelog(OWNER, "demo", {CI, workflow}) == ["missing CHANGELOG.md"]


def test_release_workflow_that_reads_the_changelog_is_clean(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub_files(cb, monkeypatch, {RELEASE: f"steps:\n  - {CHANGELOG_STEP}\n"})
    assert cb.check_changelog(OWNER, "demo", {RELEASE, "CHANGELOG.md"}) == []


@pytest.mark.parametrize(
    "text",
    ["steps:\n  - run: make publish\n", "steps:\n  # CHANGELOG.md is checked by hand\n"],
)
def test_release_workflow_that_never_reads_the_changelog_is_a_finding(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    stub_files(cb, monkeypatch, {RELEASE: text})
    assert cb.check_changelog(OWNER, "demo", {RELEASE, "CHANGELOG.md"}) == [
        f"{RELEASE} does not check CHANGELOG.md for the released version"
    ]


def test_unreadable_release_workflow_is_reported_not_guessed(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(path: str, raw: bool = False) -> str:
        raise cb.GhError(500, "HTTP 500")

    monkeypatch.setattr(cb, "gh_get", fail)
    assert cb.check_changelog(OWNER, "demo", {RELEASE, "CHANGELOG.md"}) == [
        f"could not read {RELEASE} (HTTP 500)"
    ]


def stub_dependabot(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch, alerts: int, fixes: object
) -> None:
    """Answer the alerts GET with a status and the security-updates GET with a body."""

    def fake_get(path: str, raw: bool = False) -> str:
        if alerts != 204:
            raise cb.GhError(alerts, "HTTP error")
        return ""

    def fake_json(path: str) -> object:
        if isinstance(fixes, int):
            raise cb.GhError(fixes, "HTTP error")
        return fixes

    monkeypatch.setattr(cb, "gh_get", fake_get)
    monkeypatch.setattr(cb, "gh_json", fake_json)


def test_private_repo_with_dependabot_on_is_clean(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub_dependabot(cb, monkeypatch, 204, {"enabled": True, "paused": False})
    assert cb.check_private_dependabot("o", "r") == []


def test_private_repo_with_dependabot_off_has_two_findings(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub_dependabot(cb, monkeypatch, 404, {"enabled": False, "paused": False})
    assert cb.check_private_dependabot("o", "r") == [
        "Dependabot alerts disabled",
        "Dependabot security updates disabled",
    ]


def test_unreadable_dependabot_state_is_reported_not_guessed(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub_dependabot(cb, monkeypatch, 500, 500)
    findings = cb.check_private_dependabot("o", "r")
    assert len(findings) == 2
    assert all(f.startswith("could not read Dependabot") for f in findings)


CUTOFF = datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC)
LONG_AGO = "2019-01-01T00:00:00Z"


def listed(name: str, pushed: str | None = "2026-06-01T00:00:00Z", **fields: object) -> dict:
    return {"name": name, "pushed_at": pushed, **fields}


def test_a_repo_pushed_before_the_cutoff_is_named_as_dormant(cb: ModuleType) -> None:
    repos = [listed("live"), listed("Old", LONG_AGO), listed("ancient", LONG_AGO)]
    selected, dormant = cb.select_repos(repos, None, CUTOFF)
    assert [r["name"] for r in selected] == ["live"]
    assert dormant == ["ancient", "Old"]


def test_forks_and_archived_repos_are_neither_checked_nor_dormant(cb: ModuleType) -> None:
    repos = [
        listed("fork", LONG_AGO, fork=True),
        listed("archived", LONG_AGO, archived=True),
        listed("live"),
    ]
    selected, dormant = cb.select_repos(repos, None, CUTOFF)
    assert [r["name"] for r in selected] == ["live"]
    assert dormant == []


def test_a_repo_never_pushed_is_checked(cb: ModuleType) -> None:
    selected, dormant = cb.select_repos([listed("empty", None)], None, CUTOFF)
    assert [r["name"] for r in selected] == ["empty"]
    assert dormant == []


def test_repo_filter_limits_both_lists(cb: ModuleType) -> None:
    repos = [listed("a"), listed("b"), listed("c", LONG_AGO), listed("d", LONG_AGO)]
    selected, dormant = cb.select_repos(repos, {"a", "c"}, CUTOFF)
    assert [r["name"] for r in selected] == ["a"]
    assert dormant == ["c"]


def tag_template(cb: ModuleType) -> dict:
    return cb.load_asset(cb.TAG_RULESET_ASSET)


def test_the_tag_ruleset_asset_is_clean_against_itself(cb: ModuleType) -> None:
    template = tag_template(cb)
    assert cb.tag_ruleset_findings([{**template, "id": 7}], template) == []


def test_a_repo_without_the_tag_ruleset_has_one_finding(cb: ModuleType) -> None:
    other = {"name": "protect-main", "target": "branch", "rules": []}
    assert cb.tag_ruleset_findings([other], tag_template(cb)) == [
        "no ruleset named protect-release-tags"
    ]


def test_a_weakened_tag_ruleset_names_each_gap(cb: ModuleType) -> None:
    template = tag_template(cb)
    weak = {
        **template,
        "enforcement": "disabled",
        "conditions": {"ref_name": {"include": ["refs/tags/v1*"], "exclude": ["refs/tags/v0*"]}},
        "bypass_actors": [{"actor_id": 5, "actor_type": "RepositoryRole"}],
        "rules": [{"type": "deletion"}],
    }
    assert cb.tag_ruleset_findings([weak], template) == [
        "ruleset protect-release-tags enforcement is 'disabled', expected 'active'",
        "ruleset protect-release-tags does not target refs/tags/v*",
        "ruleset protect-release-tags excludes some tags",
        "ruleset protect-release-tags has bypass actors",
        "ruleset protect-release-tags does not enforce non_fast_forward",
        "ruleset protect-release-tags does not enforce update",
    ]


@pytest.mark.parametrize(
    ("answer", "want"),
    [
        ({"enabled": True, "enforced_by_owner": False}, []),
        ({"enabled": False, "enforced_by_owner": False}, ["immutable releases disabled"]),
        (None, ["immutable releases disabled"]),
    ],
)
def test_immutable_releases_are_read_from_their_endpoint(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch, answer: object, want: list[str]
) -> None:
    monkeypatch.setattr(cb, "gh_json", lambda path: answer)
    assert cb.check_immutable_releases(OWNER, "demo") == want


def test_unreadable_immutable_releases_is_reported_not_guessed(
    cb: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(path: str) -> object:
        raise cb.GhError(500, "HTTP 500")

    monkeypatch.setattr(cb, "gh_json", fail)
    assert cb.check_immutable_releases(OWNER, "demo") == [
        "could not read immutable releases (HTTP 500)"
    ]
