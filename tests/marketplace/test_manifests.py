"""Consistency checks for the marketplace catalogs and every plugin's manifests.

Each tool reads its own catalog and manifest, so the same facts are written down
several times. These tests fail when the copies drift apart, when a portable
manifest breaks the Agent Plugins schema, when a plugin lacks its icon or its
license, or when a skill breaks the Agent Skills limits.
"""

import json
import re
import struct
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
PLUGINS = REPO / "plugins"
CLAUDE_CATALOG = REPO / ".claude-plugin/marketplace.json"
CURSOR_CATALOG = REPO / ".cursor-plugin/marketplace.json"
CODEX_CATALOG = REPO / ".agents/plugins/marketplace.json"
CATALOGS = [CLAUDE_CATALOG, CURSOR_CATALOG, CODEX_CATALOG]

MARKETPLACE = "ryanspletzer"
NAMES = sorted(p.name for p in PLUGINS.iterdir() if p.is_dir())
TOOL_DIRS = [".claude-plugin", ".cursor-plugin", ".antigravity-plugin"]

# Agent Plugins 1.0.0: the schema is closed, so these are the only fields allowed.
PORTABLE_SCHEMA = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
PORTABLE_FIELDS = {
    "$schema",
    "name",
    "version",
    "description",
    "author",
    "homepage",
    "repository",
    "license",
    "keywords",
    "extensions",
}
PORTABLE_NAME = re.compile(r"^(?!.*(?:--|\.\.))[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?$")
# Antigravity is stricter about names than the portable schema.
KEBAB_NAME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
SHARED_FIELDS = ["name", "description", "author", "homepage", "repository", "license", "keywords"]
SEMVER = re.compile(r"^\d+\.\d+\.\d+$")
ICON = "assets/icon.png"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_SKILL_LINES = 500
# After a compaction Claude Code re-attaches an invoked skill cut to 20,000
# characters. Bytes are the stricter measure for text that is not all ASCII.
MAX_SKILL_BYTES = 20_000
# Agent Skills (https://agentskills.io/specification).
SKILL_NAME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
MAX_SKILL_NAME = 64
MAX_SKILL_DESCRIPTION = 1024
# Everything in a skill directory is installed beside SKILL.md, where an agent
# can read it as instructions, so only what the skill uses belongs there.
SKILL_ENTRIES = {"SKILL.md", "scripts", "references", "assets"}


def read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text())


def entries(catalog: Path) -> dict[str, dict[str, Any]]:
    return {entry["name"]: entry for entry in read(catalog)["plugins"]}


def manifest(name: str, tool_dir: str = "") -> dict[str, Any]:
    return read(PLUGINS / name / tool_dir / "plugin.json")


@pytest.mark.parametrize("catalog", CATALOGS, ids=lambda p: p.parent.name)
def test_catalog_lists_every_plugin_directory(catalog: Path) -> None:
    assert read(catalog)["name"] == MARKETPLACE
    assert sorted(entries(catalog)) == NAMES


@pytest.mark.parametrize("name", NAMES)
def test_catalog_entries_agree(name: str) -> None:
    claude = entries(CLAUDE_CATALOG)[name]
    cursor = entries(CURSOR_CATALOG)[name]
    codex = entries(CODEX_CATALOG)[name]
    portable = manifest(name)

    assert claude["source"] == f"./plugins/{name}"
    assert cursor["source"] == f"plugins/{name}"
    assert codex["source"] == {"source": "local", "path": f"./plugins/{name}"}

    for entry in (claude, cursor):
        assert entry["description"] == portable["description"]
        assert entry["tags"] == portable["keywords"]
        # The version lives in the plugin's manifests, never in the catalog.
        assert "version" not in entry
    assert claude["category"] == cursor["category"]

    # Codex asks for these three on every entry.
    assert codex["category"]
    assert set(codex["policy"]) == {"installation", "authentication"}


@pytest.mark.parametrize("name", NAMES)
def test_portable_manifest_follows_agent_plugins(name: str) -> None:
    portable = manifest(name)
    assert portable["$schema"] == PORTABLE_SCHEMA
    assert set(portable) <= PORTABLE_FIELDS
    assert portable["name"] == name
    assert PORTABLE_NAME.fullmatch(name)
    assert KEBAB_NAME.fullmatch(name)
    assert len(name) <= 64
    assert set(portable["author"]) <= {"name", "email", "url"}


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("tool_dir", TOOL_DIRS)
def test_tool_manifest_matches_portable_manifest(name: str, tool_dir: str) -> None:
    portable = manifest(name)
    tool = manifest(name, tool_dir)
    for field in SHARED_FIELDS:
        assert tool[field] == portable[field], field


@pytest.mark.parametrize("name", NAMES)
def test_versions(name: str) -> None:
    # No version where the tool then tracks the commit; one where the validator wants it.
    assert "version" not in manifest(name)
    assert "version" not in manifest(name, ".claude-plugin")
    cursor = manifest(name, ".cursor-plugin")["version"]
    antigravity = manifest(name, ".antigravity-plugin")["version"]
    assert SEMVER.fullmatch(cursor)
    assert cursor == antigravity


@pytest.mark.parametrize("name", NAMES)
def test_icon(name: str) -> None:
    assets = PLUGINS / name / "assets"
    # Agent Plugins reserves assets/ for the paths it defines.
    assert [p.name for p in assets.iterdir()] == ["icon.png"]

    data = (PLUGINS / name / ICON).read_bytes()
    assert data[:8] == PNG_SIGNATURE
    width, height = struct.unpack(">II", data[16:24])
    # Claude's directory wants a square PNG of 512 to 2048 px under 2 MB.
    assert width == height
    assert 512 <= width <= 2048
    assert len(data) < 2 * 1024 * 1024

    assert manifest(name, ".cursor-plugin")["logo"] == ICON
    assert manifest(name, ".antigravity-plugin")["logo"] == ICON


@pytest.mark.parametrize("name", NAMES)
def test_readme_has_the_install_line(name: str) -> None:
    readme = (PLUGINS / name / "README.md").read_text()
    assert f"/plugin install {name}@{MARKETPLACE}" in readme


@pytest.mark.parametrize("name", NAMES)
def test_license(name: str) -> None:
    # Each tool installs a plugin as a copy of its own directory, so the root
    # LICENSE never reaches the user.
    text = (PLUGINS / name / "LICENSE").read_text()
    assert text.strip()
    if manifest(name)["license"] == "Unlicense":
        assert text == (REPO / "LICENSE").read_text()


def test_renames_point_at_listed_plugins() -> None:
    # A published name is what installs are keyed on. A rename is recorded
    # here so Claude Code moves them, and an old name is never reused.
    renames = read(CLAUDE_CATALOG).get("renames", {})
    assert not set(renames) & set(NAMES)
    assert set(renames.values()) <= set(NAMES)


SKILLS = sorted(PLUGINS.glob("*/skills/*/SKILL.md"))


@pytest.mark.parametrize("skill", SKILLS, ids=lambda p: f"{p.parents[2].name}:{p.parent.name}")
def test_skill(skill: Path) -> None:
    text = skill.read_text()
    match = re.match(r"---\n(.*?)\n---\n", text, re.DOTALL)
    assert match, "no frontmatter"
    frontmatter = yaml.safe_load(match.group(1))
    assert isinstance(frontmatter, dict), "frontmatter is not a mapping"

    name = frontmatter.get("name")
    assert isinstance(name, str), "no name"
    assert name == skill.parent.name
    assert SKILL_NAME.fullmatch(name)
    assert len(name) <= MAX_SKILL_NAME

    description = frontmatter.get("description")
    assert isinstance(description, str), "no description"
    assert description.strip()
    assert len(description) <= MAX_SKILL_DESCRIPTION

    assert len(text.splitlines()) < MAX_SKILL_LINES
    assert len(text.encode()) < MAX_SKILL_BYTES
    assert {p.name for p in skill.parent.iterdir()} <= SKILL_ENTRIES
