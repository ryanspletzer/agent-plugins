"""Tests for the script that bumps outdated registry pins.

Loads plugins/dep-hygiene/skills/update-pinned-tools/scripts/update_pinned_tools.py by path.
The rewriting and planning are exercised against fake repos under tmp_path and
canned registry documents; opening the pull request runs against a real local
git remote with the `gh` call replaced. No network.
"""

import datetime
import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "plugins/dep-hygiene/skills/update-pinned-tools/scripts/update_pinned_tools.py"

NOW = datetime.datetime(2026, 12, 31, 12, 0, tzinfo=datetime.UTC)
OLD_DIGEST = "sha256:" + "a" * 64
NEW_DIGEST = "sha256:" + "b" * 64

WORKFLOW = f"""\
jobs:
  lint:
    steps:
      - run: uvx --exclude-newer "3 days" ruff@0.17.6 check .
      - run: uvx --exclude-newer "3 days" typos@1.53.0
      - run: npx --yes markdownlint-cli2@0.24.2 "**/*.md"
      - run: docker run --rm rhysd/actionlint:1.7.7@{OLD_DIGEST} -color
"""
HOOKS = """\
repos:
  - repo: local
    hooks:
      - id: markdownlint-cli2
        language: node
        additional_dependencies: [markdownlint-cli2@0.24.2]
      - id: ruff
        language: python
        additional_dependencies: [ruff==0.17.6]
"""
AGENTS = "Run `uvx ruff@0.17.6 check .` and `npx --yes markdownlint-cli2@0.24.2`.\n"
CHANGELOG = "- Pinned ruff@0.17.6.\n"


@pytest.fixture(scope="module")
def up() -> ModuleType:
    spec = importlib.util.spec_from_file_location("update_pinned_tools", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolves the script's string annotations through sys.modules.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def days_ago(days: float) -> str:
    return (NOW - datetime.timedelta(days=days)).isoformat()


def fake_fetch(url: str) -> Any | None:
    """Answer the registry lookups with one old and one new release each."""
    if url == "https://pypi.org/pypi/ruff/json":
        return {
            "releases": {
                "0.17.6": [{"upload_time_iso_8601": days_ago(40)}],
                "0.17.8": [{"upload_time_iso_8601": days_ago(10)}],
                "0.17.9": [{"upload_time_iso_8601": days_ago(1)}],
            }
        }
    if url == "https://pypi.org/pypi/typos/json":
        return {"releases": {"1.53.0": [{"upload_time_iso_8601": days_ago(40)}]}}
    if url == "https://registry.npmjs.org/markdownlint-cli2":
        return {
            "versions": {"0.24.2": {}, "0.25.0": {}},
            "time": {"0.24.2": days_ago(40), "0.25.0": days_ago(10)},
        }
    if url.startswith("https://hub.docker.com/v2/repositories/rhysd/actionlint/tags?"):
        return {
            "results": [
                {"name": "1.7.7", "tag_last_pushed": days_ago(300)},
                {"name": "1.7.12", "tag_last_pushed": days_ago(100)},
            ]
        }
    return None


def digest_found(_image: str, _tag: str) -> str | None:
    return NEW_DIGEST


def digest_missing(_image: str, _tag: str) -> str | None:
    return None


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout.strip()


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as handle:
        handle.write(text)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A committed repo on main with outdated pins, cloned from a local origin."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    (tmp_path / "gitconfig").write_text(
        "[user]\n\tname = Test\n\temail = test@example.invalid\n[init]\n\tdefaultBranch = main\n"
    )
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "--bare", str(origin))
    path = tmp_path / "demo"
    git(tmp_path, "clone", str(origin), str(path))
    write(path, ".github/workflows/ci.yml", WORKFLOW)
    write(path, ".pre-commit-config.yaml", HOOKS)
    write(path, "AGENTS.md", AGENTS)
    write(path, "CHANGELOG.md", CHANGELOG)
    git(path, "add", ".")
    git(path, "commit", "-m", "chore: start")
    git(path, "push", "-u", "origin", "main")
    return path


def plan(
    up: ModuleType, repo: Path, tools: set[str] | None = None, digest: Any = digest_found
) -> Any:
    registries = up.check.RegistryResolver(fake_fetch)
    return up.scan("demo", repo, registries, NOW, 3, tools, digest)


# --- rewrite_spec -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("registry", "name", "current", "latest", "text", "expected"),
    [
        ("pypi", "ruff", "0.17.6", "0.17.8", "uvx ruff@0.17.6 check", "uvx ruff@0.17.8 check"),
        ("pypi", "ruff", "0.17.6", "0.17.8", "[ruff==0.17.6]", "[ruff==0.17.8]"),
        ("pypi", "zizmor", "1.0.0", "1.1.0", "--from=zizmor==1.0.0", "--from=zizmor==1.1.0"),
        ("pypi", "mypy", "1.0.0", "1.1.0", "mypy[reports]==1.0.0", "mypy[reports]==1.1.0"),
        ("pypi", "ruff", "0.17.6", "0.17.8", "Use ruff@0.17.6.", "Use ruff@0.17.8."),
        ("npm", "bats", "1.11.0", "1.13.0", "npx --yes bats@1.11.0 t", "npx --yes bats@1.13.0 t"),
        (
            "npm",
            "@anthropic-ai/claude-code",
            "2.1.353",
            "2.1.358",
            "npx --yes @anthropic-ai/claude-code@2.1.353",
            "npx --yes @anthropic-ai/claude-code@2.1.358",
        ),
        (
            "docker",
            "rhysd/actionlint",
            "1.7.7",
            "1.7.12",
            "rhysd/actionlint:1.7.7 -color",
            "rhysd/actionlint:1.7.12 -color",
        ),
        (
            "docker",
            "rhysd/actionlint",
            "1.7.7",
            "1.7.12",
            f"uses: docker://rhysd/actionlint:1.7.7@{OLD_DIGEST}",
            f"uses: docker://rhysd/actionlint:1.7.12@{NEW_DIGEST}",
        ),
        (
            "docker",
            "org/tool",
            "v1.2.0",
            "v1.3.0",
            "docker run org/tool:v1.2.0",
            "docker run org/tool:v1.3.0",
        ),
    ],
)
def test_a_pin_moves_to_the_latest_version(
    up: ModuleType, registry: str, name: str, current: str, latest: str, text: str, expected: str
) -> None:
    bump = up.Bump(registry, name, current, latest)
    assert up.rewrite_spec(text, bump, digest_found) == (expected, 1, 0)


@pytest.mark.parametrize(
    ("registry", "name", "current", "text"),
    [
        ("pypi", "ruff", "0.17.6", "uvx my-ruff@0.17.6"),
        ("pypi", "ruff", "0.17.6", "uvx ruff@0.17.61"),
        ("pypi", "ruff", "0.17.6", "uvx ruff@0.17.6.1"),
        ("pypi", "ruff", "0.17.6", "uvx ruff@0.17.6-rc1"),
        ("pypi", "ruff", "0.17.6", "uvx ruff@0.17.5"),
        ("npm", "claude-code", "2.1.353", "npx @anthropic-ai/claude-code@2.1.353"),
        ("docker", "rhysd/actionlint", "1.7.1", "docker run rhysd/actionlint:1.7.12"),
        ("docker", "rhysd/actionlint", "1.7.7", "docker run ghcr.io/rhysd/actionlint:1.7.7"),
    ],
)
def test_a_different_pin_is_left_alone(
    up: ModuleType, registry: str, name: str, current: str, text: str
) -> None:
    bump = up.Bump(registry, name, current, "9.9.9")
    assert up.rewrite_spec(text, bump, digest_found) == (text, 0, 0)


def test_every_occurrence_moves(up: ModuleType) -> None:
    bump = up.Bump("pypi", "ruff", "0.17.6", "0.17.8")
    text = "ruff@0.17.6 check\nruff@0.17.6 format\n"
    assert up.rewrite_spec(text, bump, digest_found) == (text.replace("0.17.6", "0.17.8"), 2, 0)


def test_a_digest_pinned_image_stays_when_the_new_digest_is_unknown(up: ModuleType) -> None:
    bump = up.Bump("docker", "rhysd/actionlint", "1.7.7", "1.7.12")
    text = f"docker run rhysd/actionlint:1.7.7@{OLD_DIGEST} -color"
    assert up.rewrite_spec(text, bump, digest_missing) == (text, 0, 1)


# --- docker_digest ----------------------------------------------------------------


def test_the_digest_comes_from_the_tag_document(up: ModuleType) -> None:
    seen: list[str] = []

    def fetch(url: str) -> Any:
        seen.append(url)
        return {"name": "1.7.12", "digest": NEW_DIGEST}

    assert up.docker_digest("rhysd/actionlint", "1.7.12", fetch) == NEW_DIGEST
    assert seen == ["https://hub.docker.com/v2/repositories/rhysd/actionlint/tags/1.7.12"]


@pytest.mark.parametrize("doc", [None, {}, {"digest": None}, {"digest": "sha256:short"}, []])
def test_a_missing_or_malformed_digest_is_none(up: ModuleType, doc: Any) -> None:
    assert up.docker_digest("rhysd/actionlint", "1.7.12", lambda _url: doc) is None


def test_a_digest_is_looked_up_once(up: ModuleType) -> None:
    calls: list[str] = []

    def fetch(url: str) -> Any:
        calls.append(url)
        return {"digest": NEW_DIGEST}

    resolver = up.DigestResolver(fetch)
    assert resolver("rhysd/actionlint", "1.7.12") == NEW_DIGEST
    assert resolver("rhysd/actionlint", "1.7.12") == NEW_DIGEST
    assert len(calls) == 1


# --- plan_repo --------------------------------------------------------------------


def test_outdated_pins_move_and_current_ones_stay(up: ModuleType, repo: Path) -> None:
    found = plan(up, repo)
    workflow = found.edits[".github/workflows/ci.yml"]
    assert "ruff@0.17.8 check" in workflow
    assert "typos@1.53.0" in workflow
    assert "markdownlint-cli2@0.25.0" in workflow
    assert f"rhysd/actionlint:1.7.12@{NEW_DIGEST} -color" in workflow
    hooks = found.edits[".pre-commit-config.yaml"]
    assert "[markdownlint-cli2@0.25.0]" in hooks
    assert "[ruff==0.17.8]" in hooks
    assert found.notes == []


def test_a_release_inside_the_cool_down_is_not_pinned(up: ModuleType, repo: Path) -> None:
    assert "0.17.9" not in "".join(plan(up, repo).edits.values())


def test_markdown_follows_a_bumped_pin_but_a_changelog_does_not(up: ModuleType, repo: Path) -> None:
    found = plan(up, repo)
    assert found.edits["AGENTS.md"] == AGENTS.replace("0.17.6", "0.17.8").replace(
        "0.24.2", "0.25.0"
    )
    assert "CHANGELOG.md" not in found.edits
    ruff = up.Bump("pypi", "ruff", "0.17.6", "0.17.8")
    assert found.bumps[ruff] == [".github/workflows/ci.yml", ".pre-commit-config.yaml", "AGENTS.md"]


def test_untracked_markdown_is_not_touched(up: ModuleType, repo: Path) -> None:
    write(repo, "notes.md", "ruff@0.17.6\n")
    assert "notes.md" not in plan(up, repo).edits


def test_markdown_alone_is_not_a_pin(up: ModuleType, repo: Path) -> None:
    write(repo, ".github/workflows/ci.yml", "jobs: {}\n")
    write(repo, ".pre-commit-config.yaml", "repos: []\n")
    found = plan(up, repo)
    assert found.edits == {}
    assert found.bumps == {}


def test_tool_limits_the_bumps(up: ModuleType, repo: Path) -> None:
    found = plan(up, repo, tools={"ruff"})
    assert [bump.name for bump in found.bumps] == ["ruff"]
    assert "markdownlint-cli2@0.24.2" in found.edits[".github/workflows/ci.yml"]
    assert "markdownlint-cli2@0.24.2" in found.edits["AGENTS.md"]


def test_an_unknown_digest_leaves_the_image_and_says_so(up: ModuleType, repo: Path) -> None:
    found = plan(up, repo, digest=digest_missing)
    assert f"rhysd/actionlint:1.7.7@{OLD_DIGEST}" in found.edits[".github/workflows/ci.yml"]
    assert found.notes == [
        ".github/workflows/ci.yml: rhysd/actionlint 1.7.7 left as it is, no digest found for 1.7.12"
    ]
    assert all(bump.registry != "docker" for bump in found.bumps)


def test_line_endings_are_kept(up: ModuleType, repo: Path) -> None:
    write(repo, ".github/workflows/ci.yml", WORKFLOW.replace("\n", "\r\n"))
    workflow = plan(up, repo).edits[".github/workflows/ci.yml"]
    assert workflow.count("\r\n") == WORKFLOW.count("\n")
    assert "\n" not in workflow.replace("\r\n", "")


def test_planning_changes_nothing(up: ModuleType, repo: Path) -> None:
    plan(up, repo)
    assert git(repo, "status", "--porcelain") == ""


# --- update_repo ------------------------------------------------------------------


def test_the_pull_request_carries_the_bumps_and_the_checkout_comes_back(
    up: ModuleType, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[tuple[str, str, str, str]] = []

    def create_pr(_repo: Path, head: str, base: str, title: str, body: str) -> str:
        opened.append((head, base, title, body))
        return "https://example.invalid/pull/1"

    monkeypatch.setattr(up, "create_pr", create_pr)
    git(repo, "switch", "-c", "feat/other")

    result = up.update_repo("demo", repo, plan(up, repo), lambda: plan(up, repo))

    assert result["outcome"] == "UPDATED"
    assert result["pr_url"] == "https://example.invalid/pull/1"
    (head, base, title, body) = opened[0]
    assert head.startswith("chore/update-pinned-tools-")
    assert base == "main"
    assert title == "chore(deps): bump pinned tools"
    assert "- `ruff` 0.17.6 -> 0.17.8: `.github/workflows/ci.yml`" in body
    # The checkout is back where it was, with the old pins.
    assert git(repo, "branch", "--show-current") == "feat/other"
    assert git(repo, "status", "--porcelain") == ""
    assert "ruff@0.17.6" in (repo / ".github/workflows/ci.yml").read_text()
    # The pushed branch holds one commit, with only the planned files in it.
    assert git(repo, "rev-list", "--count", f"origin/main..origin/{head}") == "1"
    changed = git(repo, "diff", "--name-only", "origin/main", f"origin/{head}").splitlines()
    assert changed == [".github/workflows/ci.yml", ".pre-commit-config.yaml", "AGENTS.md"]


def test_the_pins_are_read_from_the_default_branch(
    up: ModuleType, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(up, "create_pr", lambda *_args: "https://example.invalid/pull/1")
    planned = plan(up, repo)
    # origin/main moves ahead of the local checkout and already has the new pins.
    for rel, text in planned.edits.items():
        write(repo, rel, text)
    git(repo, "commit", "-am", "chore: bump")
    git(repo, "push", "origin", "main")
    git(repo, "reset", "--hard", "HEAD~1")
    before = git(repo, "branch", "--list")

    result = up.update_repo("demo", repo, planned, lambda: plan(up, repo))

    assert result["outcome"] == "SKIPPED"
    assert result["reason"] == "no outdated pin on origin/main"
    assert git(repo, "branch", "--list") == before


def test_uncommitted_changes_in_a_pinned_file_skip_the_repo(up: ModuleType, repo: Path) -> None:
    write(repo, "AGENTS.md", AGENTS + "More.\n")
    result = up.update_repo("demo", repo, plan(up, repo), lambda: plan(up, repo))
    assert result["outcome"] == "SKIPPED"
    assert result["reason"].startswith("uncommitted changes in ")
    assert git(repo, "branch", "--show-current") == "main"


def test_a_failed_push_leaves_no_rewritten_file_behind(
    up: ModuleType, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_args: Any) -> str:
        raise subprocess.CalledProcessError(1, ["gh"], "", "gh: refused")

    monkeypatch.setattr(up, "create_pr", refuse)
    result = up.update_repo("demo", repo, plan(up, repo), lambda: plan(up, repo))
    assert result["outcome"] == "FAILED"
    assert "gh: refused" in result["reason"]
    assert git(repo, "branch", "--show-current") == "main"
    assert git(repo, "status", "--porcelain") == ""
    assert "ruff@0.17.6" in (repo / ".github/workflows/ci.yml").read_text()


def test_a_refused_push_leaves_no_local_branch(up: ModuleType, repo: Path) -> None:
    hook = repo.parent / "origin.git" / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho 'remote: read-only' >&2\nexit 1\n")
    hook.chmod(0o755)
    before = git(repo, "branch", "--list")

    result = up.update_repo("demo", repo, plan(up, repo), lambda: plan(up, repo))

    assert result["outcome"] == "FAILED"
    assert "read-only" in result["reason"]
    assert git(repo, "branch", "--list") == before
    assert git(repo, "status", "--porcelain") == ""
    assert "ruff@0.17.6" in (repo / ".github/workflows/ci.yml").read_text()


def test_a_failed_pull_request_keeps_the_pushed_branch(
    up: ModuleType, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_args: Any) -> str:
        raise subprocess.CalledProcessError(1, ["gh"], "", "gh: refused")

    monkeypatch.setattr(up, "create_pr", refuse)
    result = up.update_repo("demo", repo, plan(up, repo), lambda: plan(up, repo))
    assert result["reason"].startswith("branch chore/update-pinned-tools-")
    assert " is pushed, no PR: gh: refused" in result["reason"]
    assert "chore/update-pinned-tools-" in git(repo, "branch", "--list")


# --- skip_reason ------------------------------------------------------------------

ORIGIN = "https://github.com/ryanspletzer/demo.git"


def fake_api(archived: str, pulls: str) -> Any:
    def api(args: list[str]) -> str:
        if args[0] == "repos/ryanspletzer/demo":
            return archived
        assert args[0] == "repos/ryanspletzer/demo/pulls?state=open&per_page=100"
        return pulls

    return api


def test_an_open_repo_without_a_bump_pull_request_is_not_skipped(up: ModuleType) -> None:
    pulls = '[{"head": {"ref": "feat/other"}, "html_url": "https://example.invalid/pull/1"}]'
    assert up.skip_reason(ORIGIN, fake_api("false", pulls)) is None
    assert up.skip_reason(ORIGIN, fake_api("false", "[]")) is None


def test_an_archived_repo_is_skipped(up: ModuleType) -> None:
    assert up.skip_reason(ORIGIN, fake_api("true", "[]")) == "the repo is archived on GitHub"


def test_a_repo_with_an_open_bump_pull_request_is_skipped(up: ModuleType) -> None:
    pulls = (
        '[{"head": {"ref": "chore/update-pinned-tools-20261231-195211"},'
        ' "html_url": "https://example.invalid/pull/13"}]'
    )
    assert up.skip_reason(ORIGIN, fake_api("false", pulls)) == (
        "an earlier pinned-tools pull request is still open: https://example.invalid/pull/13"
    )


def test_a_repo_that_cannot_be_read_is_skipped(up: ModuleType) -> None:
    def api(_args: list[str]) -> str:
        raise subprocess.CalledProcessError(1, ["gh"], "", "HTTP 404: Not Found")

    assert up.skip_reason(ORIGIN, api) == ("could not read the repo on GitHub: HTTP 404: Not Found")
    assert up.skip_reason(ORIGIN, fake_api("false", "not json")).startswith(
        "could not read the repo on GitHub: "
    )


def test_a_remote_without_an_owner_is_skipped(up: ModuleType) -> None:
    assert up.skip_reason("demo", fake_api("false", "[]")) == (
        "cannot derive OWNER/NAME from the origin remote"
    )


@pytest.mark.parametrize("pulls", [None, {}, [None], [{"head": None}], [{"head": {"ref": 3}}]])
def test_malformed_pull_lists_hold_no_bump_pull_request(up: ModuleType, pulls: Any) -> None:
    assert up.open_bump_prs(pulls) == []


# --- UV_EXCLUDE_NEWER -------------------------------------------------------------

CUTOFF = datetime.date(2026, 12, 28)
DATED = 'env:\n  UV_EXCLUDE_NEWER: "2026-12-02"\n  UV_VERSION: "0.14.0"\n'


@pytest.mark.parametrize(
    ("text", "expected", "old"),
    [
        (DATED, DATED.replace("2026-12-02", "2026-12-28"), "2026-12-02"),
        (
            "  UV_EXCLUDE_NEWER: 2026-12-27 # cool-down\n",
            "  UV_EXCLUDE_NEWER: 2026-12-28 # cool-down\n",
            "2026-12-27",
        ),
        ("UV_EXCLUDE_NEWER: '2026-11-01'\r\n", "UV_EXCLUDE_NEWER: '2026-12-28'\r\n", "2026-11-01"),
        (
            'a:\n  UV_EXCLUDE_NEWER: "2026-12-10"\nb:\n  UV_EXCLUDE_NEWER: "2026-12-02"\n',
            'a:\n  UV_EXCLUDE_NEWER: "2026-12-28"\nb:\n  UV_EXCLUDE_NEWER: "2026-12-28"\n',
            "2026-12-02",
        ),
    ],
)
def test_an_old_exclude_newer_date_moves_to_the_cutoff(
    up: ModuleType, text: str, expected: str, old: str
) -> None:
    assert up.rewrite_exclude_newer(text, CUTOFF) == (expected, old)


@pytest.mark.parametrize(
    "text",
    [
        '  UV_EXCLUDE_NEWER: "2026-12-28"\n',
        '  UV_EXCLUDE_NEWER: "2026-12-30"\n',
        '  UV_EXCLUDE_NEWER: "2026-13-45"\n',
        '  UV_EXCLUDE_NEWER: "3 days"\n',
        '  # UV_EXCLUDE_NEWER: "2026-12-02"\n',
        '  MY_UV_EXCLUDE_NEWER: "2026-12-02"\n',
        "  UV_EXCLUDE_NEWER: ${{ vars.DATE }}\n",
    ],
)
def test_other_exclude_newer_values_stay(up: ModuleType, text: str) -> None:
    assert up.rewrite_exclude_newer(text, CUTOFF) == (text, None)


def test_a_pypi_bump_moves_the_workflow_date(up: ModuleType, repo: Path) -> None:
    write(repo, ".github/workflows/ci.yml", DATED + WORKFLOW)
    write(repo, ".github/workflows/other.yml", DATED)
    found = plan(up, repo)
    assert 'UV_EXCLUDE_NEWER: "2026-12-28"' in found.edits[".github/workflows/ci.yml"]
    assert "ruff@0.17.8 check" in found.edits[".github/workflows/ci.yml"]
    assert found.edits[".github/workflows/other.yml"] == DATED.replace("2026-12-02", "2026-12-28")
    assert found.dates == {
        ".github/workflows/ci.yml": ("2026-12-02", "2026-12-28"),
        ".github/workflows/other.yml": ("2026-12-02", "2026-12-28"),
    }
    body = up.format_pr_body(up.bump_records(found), up.date_records(found))
    assert "- `UV_EXCLUDE_NEWER` 2026-12-02 -> 2026-12-28: `.github/workflows/ci.yml`," in body


def test_a_bump_of_another_registry_leaves_the_date(up: ModuleType, repo: Path) -> None:
    write(repo, ".github/workflows/ci.yml", DATED + WORKFLOW)
    found = plan(up, repo, tools={"markdownlint-cli2", "rhysd/actionlint"})
    assert 'UV_EXCLUDE_NEWER: "2026-12-02"' in found.edits[".github/workflows/ci.yml"]
    assert found.dates == {}


def test_no_bump_leaves_the_date(up: ModuleType, repo: Path) -> None:
    write(repo, ".github/workflows/ci.yml", DATED)
    write(repo, ".pre-commit-config.yaml", "repos: []\n")
    found = plan(up, repo)
    assert found.edits == {}
    assert found.dates == {}
