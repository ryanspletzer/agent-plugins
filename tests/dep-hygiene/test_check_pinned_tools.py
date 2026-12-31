"""Pure tests for the registry pins the pinned-tools script reads.

Loads plugins/dep-hygiene/skills/check-pinned-tools/scripts/check_pinned_tools.py by path
and exercises the PyPI, npm, and Docker Hub checks against fake repos under
tmp_path and canned registry documents. No network.
"""

import datetime
import importlib.util
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "plugins/dep-hygiene/skills/check-pinned-tools/scripts/check_pinned_tools.py"

NOW = datetime.datetime(2026, 12, 31, 12, 0, tzinfo=datetime.UTC)


@pytest.fixture(scope="module")
def pt() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_pinned_tools", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def days_ago(days: float) -> datetime.datetime:
    return NOW - datetime.timedelta(days=days)


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


# --- command_pins -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ('RUFF = uvx --exclude-newer "3 days" ruff@0.17.6', [("pypi", "ruff", "0.17.6")]),
        (
            'B = uvx --exclude-newer "3 days" --from betterleaks-cli@2.0.3 betterleaks',
            [("pypi", "betterleaks-cli", "2.0.3")],
        ),
        ("\tuvx --from=zizmor==1.33.1 zizmor .github/", [("pypi", "zizmor", "1.33.1")]),
        ("run: uv tool run --python 3.13 typos@1.53.0", [("pypi", "typos", "1.53.0")]),
        ("uvx --with rich@13.0.0 ruff@0.17.6 check", [("pypi", "ruff", "0.17.6")]),
        (
            'npx --yes markdownlint-cli2@0.24.2 "**/*.md"',
            [("npm", "markdownlint-cli2", "0.24.2")],
        ),
        (
            "CLAUDE = npx --yes @anthropic-ai/claude-code@2.1.353",
            [("npm", "@anthropic-ai/claude-code", "2.1.353")],
        ),
        ("bunx --bun prettier@3.4.2 --check .", [("npm", "prettier", "3.4.2")]),
        ("pnpm dlx cspell@8.17.1 .", [("npm", "cspell", "8.17.1")]),
        ("npx -p typescript@5.7.2 tsc --noEmit", [("npm", "typescript", "5.7.2")]),
        (
            "cd docs && uvx ruff@0.17.6 check; npx --yes prettier@3.4.2 .",
            [("pypi", "ruff", "0.17.6"), ("npm", "prettier", "3.4.2")],
        ),
        (
            'run: docker run --rm -v "$PWD:/repo" rhysd/actionlint:1.7.7@sha256:' + "a" * 64,
            [("docker", "rhysd/actionlint", "1.7.7")],
        ),
        ("uses: docker://ghcr.io/org/tool:v2.1.0", [("docker", "ghcr.io/org/tool", "v2.1.0")]),
    ],
)
def test_command_pins_finds_each_exact_pin(
    pt: ModuleType, line: str, expected: list[tuple[str, str, str]]
) -> None:
    assert pt.command_pins(line) == expected


@pytest.mark.parametrize(
    "line",
    [
        "# RUFF = uvx ruff@0.17.6",
        "uvx ruff check .",
        "npx --yes prettier@latest .",
        "npx prettier@3 .",
        "uvx && ruff@0.17.6",
        "echo ruff@0.17.6",
        'docker run -v "$PWD:/repo" alpine sh',
        "cp a/b:1.2.3 dest",
        "it's uvx",
    ],
)
def test_command_pins_ignores_what_is_not_an_exact_pin(pt: ModuleType, line: str) -> None:
    assert pt.command_pins(line) == []


# --- hook_dependency_pins ---------------------------------------------------------

HOOKS = """\
repos:
  - repo: builtin
    hooks:
      - id: check-yaml
  - repo: local
    hooks:
      - id: typos
        language: python
        additional_dependencies: [typos==1.53.0]
      - id: markdownlint-cli2
        additional_dependencies: ["markdownlint-cli2@0.24.2"]  # the CI version
        language: node
      - id: mypy
        language: python
        additional_dependencies:
          - mypy[faster-cache]==1.14.0
          - types-requests
        entry: mypy
      - id: gofmt
        language: golang
        additional_dependencies: [mvdan.cc/gofumpt@v0.7.0]
      - id: loose
        language: python
        additional_dependencies: [ruff>=0.17]
"""


def test_hook_dependency_pins_reads_python_and_node_hooks(pt: ModuleType) -> None:
    assert pt.hook_dependency_pins(HOOKS.splitlines()) == [
        (9, "pypi", "typos", "1.53.0"),
        (11, "npm", "markdownlint-cli2", "0.24.2"),
        (16, "pypi", "mypy", "1.14.0"),
    ]


def test_hook_dependency_pins_reads_this_repos_template(pt: ModuleType) -> None:
    template = REPO / "plugins/house-baseline/skills/repo-baseline/assets/pre-commit-config.yaml"
    lines = template.read_text(encoding="utf-8").splitlines()
    names = {name for _, _, name, _ in pt.hook_dependency_pins(lines)}
    assert names == {"betterleaks-cli", "typos", "markdownlint-cli2", "zizmor"}


# --- registry documents -----------------------------------------------------------


def test_pypi_releases_skips_yanked_and_empty_versions(pt: ModuleType) -> None:
    doc = {
        "releases": {
            "1.0.0": [
                {"upload_time_iso_8601": "2026-01-02T00:00:00.000000Z", "yanked": False},
                {"upload_time_iso_8601": "2026-01-01T00:00:00.000000Z", "yanked": False},
            ],
            "1.1.0": [{"upload_time_iso_8601": "2026-02-01T00:00:00Z", "yanked": True}],
            "1.2.0": [],
        }
    }
    assert pt.pypi_releases(doc) == {"1.0.0": datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC)}


def test_npm_releases_reads_only_published_versions(pt: ModuleType) -> None:
    doc = {
        "versions": {"1.0.0": {}, "1.1.0": {}},
        "time": {
            "created": "2025-01-01T00:00:00.000Z",
            "1.0.0": "2026-01-01T00:00:00.000Z",
            "1.1.0": "2026-02-01T00:00:00.000Z",
            "0.9.0": "2025-06-01T00:00:00.000Z",
        },
    }
    assert sorted(pt.npm_releases(doc)) == ["1.0.0", "1.1.0"]


def test_docker_releases_reads_tag_push_times(pt: ModuleType) -> None:
    doc = {
        "results": [
            {"name": "1.7.12", "tag_last_pushed": "2026-11-01T00:00:00.123456Z"},
            {"name": "latest", "last_updated": "2026-11-01T00:00:00Z"},
            {"name": "broken", "tag_last_pushed": "not a date"},
        ]
    }
    assert sorted(pt.docker_releases(doc)) == ["1.7.12", "latest"]


@pytest.mark.parametrize("doc", [None, [], "text", {}, {"releases": []}, {"results": {}}])
def test_release_parsers_survive_any_document(pt: ModuleType, doc: Any) -> None:
    for parse in pt.RELEASE_PARSERS.values():
        assert parse(doc) == {}


def test_registry_url_escapes_the_name(pt: ModuleType) -> None:
    assert pt.registry_url("pypi", "ruff") == "https://pypi.org/pypi/ruff/json"
    assert (
        pt.registry_url("npm", "@anthropic-ai/claude-code")
        == "https://registry.npmjs.org/@anthropic-ai%2Fclaude-code"
    )
    assert pt.registry_url("docker", "rhysd/actionlint").startswith(
        "https://hub.docker.com/v2/repositories/rhysd/actionlint/tags?"
    )


# --- evaluate_registry_pin --------------------------------------------------------


def test_a_pin_behind_the_newest_allowed_release_is_outdated(pt: ModuleType) -> None:
    releases = {"1.0.0": days_ago(40), "1.1.0": days_ago(10)}
    assert pt.evaluate_registry_pin("1.0.0", releases, NOW, 3) == ("OUTDATED", "1.1.0", "")


def test_a_release_inside_the_cool_down_is_not_yet_the_latest(pt: ModuleType) -> None:
    releases = {"1.0.0": days_ago(40), "1.1.0": days_ago(1)}
    verdict, latest, note = pt.evaluate_registry_pin("1.0.0", releases, NOW, 3)
    assert (verdict, latest) == ("CURRENT", "1.0.0")
    assert note == "1.1.0 is still inside the 3-day cool-down"


def test_an_outdated_pin_names_the_release_still_cooling(pt: ModuleType) -> None:
    releases = {"1.0.0": days_ago(40), "1.1.0": days_ago(10), "1.2.0": days_ago(2)}
    assert pt.evaluate_registry_pin("1.0.0", releases, NOW, 3) == (
        "OUTDATED",
        "1.1.0",
        "1.2.0 is still inside the 3-day cool-down",
    )


def test_a_pin_inside_the_cool_down_says_so(pt: ModuleType) -> None:
    releases = {"1.0.0": days_ago(40), "1.1.0": days_ago(1)}
    assert pt.evaluate_registry_pin("1.1.0", releases, NOW, 3) == (
        "CURRENT",
        "1.0.0",
        "pinned release is newer than the cool-down allows",
    )


def test_pre_releases_are_never_the_latest(pt: ModuleType) -> None:
    releases = {"1.0.0": days_ago(40), "2.0.0rc1": days_ago(20), "2.0.0-beta.1": days_ago(20)}
    assert pt.evaluate_registry_pin("1.0.0", releases, NOW, 3) == ("CURRENT", "1.0.0", "")


def test_versions_order_by_number_not_by_text(pt: ModuleType) -> None:
    releases = {"1.7.7": days_ago(400), "1.7.12": days_ago(30), "1.7.9": days_ago(90)}
    assert pt.evaluate_registry_pin("1.7.7", releases, NOW, 3)[:2] == ("OUTDATED", "1.7.12")


def test_a_short_pin_equals_its_zero_padded_release(pt: ModuleType) -> None:
    releases = {"1.2.0": days_ago(40)}
    assert pt.evaluate_registry_pin("1.2", releases, NOW, 3)[0] == "CURRENT"


def test_unresolved_releases_are_unknown(pt: ModuleType) -> None:
    assert pt.evaluate_registry_pin("1.0.0", None, NOW, 3)[0] == "UNKNOWN"
    assert pt.evaluate_registry_pin("1.0.0", {}, NOW, 3)[0] == "UNKNOWN"
    assert pt.evaluate_registry_pin("1.0.0", {"1.0.0": days_ago(1)}, NOW, 3)[0] == "UNKNOWN"


# --- check_registry_pins ----------------------------------------------------------


class FakeRegistries:
    """Stands in for RegistryResolver with fixed release lists."""

    def __init__(self, known: dict[tuple[str, str], dict[str, datetime.datetime]]) -> None:
        self.known = known
        self.asked: list[tuple[str, str]] = []

    def releases(self, registry: str, name: str) -> dict[str, datetime.datetime] | None:
        self.asked.append((registry, name))
        return self.known.get((registry, name))


def test_check_registry_pins_covers_makefile_workflow_and_hooks(
    pt: ModuleType, tmp_path: Path
) -> None:
    write(tmp_path, "Makefile", 'RUFF = uvx --exclude-newer "3 days" ruff@0.17.6\n')
    write(
        tmp_path,
        ".github/workflows/ci.yml",
        "jobs:\n  lint:\n    steps:\n"
        "      - run: docker run --rm rhysd/actionlint:1.7.7 -color\n"
        "      - run: docker run --rm ghcr.io/org/tool:1.0.0\n"
        "      - run: npx --yes markdownlint-cli2@0.24.2 .\n",
    )
    write(
        tmp_path,
        ".pre-commit-config.yaml",
        "repos:\n  - repo: local\n    hooks:\n      - id: ruff\n        language: python\n"
        "        additional_dependencies: [ruff==0.17.6]\n",
    )
    registries = FakeRegistries(
        {
            ("pypi", "ruff"): {"0.17.6": days_ago(30), "0.17.8": days_ago(5)},
            ("docker", "rhysd/actionlint"): {
                "1.7.7": days_ago(300),
                "1.7.12": days_ago(20),
                "v1.8.0": days_ago(20),
                "1.9.0-alpine": days_ago(20),
                "latest": days_ago(20),
            },
            ("npm", "markdownlint-cli2"): {"0.24.2": days_ago(30)},
        }
    )

    findings = pt.check_registry_pins("demo", tmp_path, registries, NOW, 3)

    assert [
        (f["file"], f["line"], f["kind"], f["name"], f["current"], f["latest"], f["verdict"])
        for f in findings
    ] == [
        (
            ".github/workflows/ci.yml",
            4,
            "docker-pin",
            "rhysd/actionlint",
            "1.7.7",
            "1.7.12",
            "OUTDATED",
        ),
        (
            ".github/workflows/ci.yml",
            5,
            "docker-pin",
            "ghcr.io/org/tool",
            "1.0.0",
            "unknown",
            "UNKNOWN",
        ),
        (
            ".github/workflows/ci.yml",
            6,
            "npm-pin",
            "markdownlint-cli2",
            "0.24.2",
            "0.24.2",
            "CURRENT",
        ),
        ("Makefile", 1, "pypi-pin", "ruff", "0.17.6", "0.17.8", "OUTDATED"),
        (".pre-commit-config.yaml", 6, "pypi-pin", "ruff", "0.17.6", "0.17.8", "OUTDATED"),
    ]
    assert findings[1]["note"] == "only Docker Hub images are resolved"
    assert ("docker", "ghcr.io/org/tool") not in registries.asked


def test_a_v_prefixed_image_tag_is_compared_with_v_prefixed_tags(pt: ModuleType) -> None:
    registries = FakeRegistries(
        {
            ("docker", "org/tool"): {
                "v1.0.0": days_ago(90),
                "v1.2.0": days_ago(9),
                "3.0.0": days_ago(9),
            }
        }
    )
    assert pt._evaluate_docker_pin("org/tool", "v1.0.0", registries, NOW, 3) == (
        "OUTDATED",
        "v1.2.0",
        "",
    )


def test_registry_resolver_fetches_each_package_once(pt: ModuleType) -> None:
    calls: list[str] = []

    def fetch(url: str) -> Any | None:
        calls.append(url)
        return (
            None
            if "missing" in url
            else {"versions": {"1.0.0": {}}, "time": {"1.0.0": "2026-01-01T00:00:00Z"}}
        )

    resolver = pt.RegistryResolver(fetch)
    assert resolver.releases("npm", "pkg") == resolver.releases("npm", "pkg")
    assert list(resolver.releases("npm", "pkg") or {}) == ["1.0.0"]
    assert resolver.releases("npm", "missing") is None
    assert resolver.releases("npm", "missing") is None
    assert len(calls) == 2


def test_a_repo_without_any_of_the_files_has_no_findings(pt: ModuleType, tmp_path: Path) -> None:
    assert pt.check_registry_pins("demo", tmp_path, FakeRegistries({}), NOW, 3) == []
