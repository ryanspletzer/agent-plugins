"""Property tests for the two line-based readers of dependabot.yml.

check-cooldowns reads each entry's cooldown; check-stale-locks reads which
directories a uv or pip entry covers. Neither uses a YAML parser, so each
generated file is also loaded with one, to prove it says what the test expects.
"""

import importlib.util
import tempfile
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

import yaml
from hypothesis import given, settings
from hypothesis import strategies as st

REPO = Path(__file__).resolve().parents[2]
SKILLS = REPO / "plugins/dep-hygiene/skills"


def load(skill: str, script: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        f"{script}_yaml_props", SKILLS / skill / "scripts" / f"{script}.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cooldowns = load("check-cooldowns", "check_cooldowns")
locks = load("check-stale-locks", "check_stale_locks")

ECOSYSTEMS = st.sampled_from(["github-actions", "pip", "uv", "npm", "docker", "cargo", "bun"])
DIRECTORIES = st.sampled_from(["/", "/api", "/src/mcp-server", "/tools/", "api", "/docs/site"])
QUOTES = st.sampled_from(["", '"', "'"])
COMMENTS = st.sampled_from(["", "", " # note", "  # uv and pip", " #"])
OTHER_COOLDOWN_KEYS = st.sampled_from(
    ["semver-major-days: 30", "semver-minor-days: 7", "semver-patch-days: 3", "# days to wait"]
)


@dataclass(frozen=True)
class Entry:
    """One update entry as it was written, with the lines its parts landed on (1-based)."""

    ecosystem: str
    directories: tuple[str, ...]
    as_list: bool
    line: int
    cooldown_line: int | None
    days: int | None
    days_line: int | None


@dataclass(frozen=True)
class Document:
    text: str
    entries: tuple[Entry, ...]


@st.composite
def documents(draw: st.DrawFn) -> Document:
    """A dependabot.yml in the styles people write: quoting, comments, key order, indent."""
    indent = " " * draw(st.sampled_from([0, 2, 4]))
    key = indent + "  "
    lines = ["version: 2", "updates:" + draw(COMMENTS)]
    entries = []
    for _ in range(draw(st.integers(min_value=0, max_value=4))):
        ecosystem = draw(ECOSYSTEMS)
        quote = draw(QUOTES)
        lines.append(f"{indent}- package-ecosystem: {quote}{ecosystem}{quote}{draw(COMMENTS)}")
        start = len(lines)
        as_list = draw(st.booleans())
        directories = tuple(
            draw(st.lists(DIRECTORIES, min_size=1, max_size=3, unique=True))
            if as_list
            else [draw(DIRECTORIES)]
        )
        has_cooldown = draw(st.booleans())
        days = draw(st.one_of(st.none(), st.integers(min_value=0, max_value=14)))
        cooldown_line = days_line = None
        for block in draw(st.permutations(["directory", "schedule", "cooldown", "blank"])):
            if block == "directory" and as_list:
                lines.append(f"{key}directories:{draw(COMMENTS)}")
                item_indent = key + draw(st.sampled_from(["", "  "]))
                for directory in directories:
                    if draw(st.booleans()):
                        lines.append(draw(st.sampled_from(["", f"{item_indent}# one of several"])))
                    quote = draw(QUOTES)
                    lines.append(f"{item_indent}- {quote}{directory}{quote}{draw(COMMENTS)}")
            elif block == "directory":
                quote = draw(QUOTES)
                lines.append(f"{key}directory: {quote}{directories[0]}{quote}{draw(COMMENTS)}")
            elif block == "schedule":
                lines += [f"{key}schedule:", f"{key}  interval: weekly"]
            elif block == "cooldown" and has_cooldown:
                lines.append(f"{key}cooldown:{draw(COMMENTS)}")
                cooldown_line = len(lines)
                others = draw(st.lists(OTHER_COOLDOWN_KEYS, max_size=2, unique=True))
                if days is None and not any(":" in other for other in others):
                    others.append("semver-major-days: 30")
                position = draw(st.integers(min_value=0, max_value=len(others)))
                for other in [*others[:position], None, *others[position:]]:
                    if other is not None:
                        lines.append(f"{key}  {other}")
                    elif days is not None:
                        lines.append(f"{key}  default-days: {days}{draw(COMMENTS)}")
                        days_line = len(lines)
            elif block == "blank" and draw(st.booleans()):
                lines.append(draw(st.sampled_from(["", f"{key}# a comment"])))
        entries.append(
            Entry(
                ecosystem,
                directories,
                as_list,
                start,
                cooldown_line,
                days if has_cooldown else None,
                days_line,
            )
        )
    return Document("\n".join(lines) + "\n", tuple(entries))


def assert_yaml_agrees(document: Document) -> None:
    """The generated text, read by a real YAML parser, holds what the entries record."""
    updates = yaml.safe_load(document.text)["updates"] or []
    assert len(updates) == len(document.entries)
    for update, entry in zip(updates, document.entries, strict=True):
        assert update["package-ecosystem"] == entry.ecosystem
        if entry.as_list:
            assert tuple(update["directories"]) == entry.directories
        else:
            assert update["directory"] == entry.directories[0]
        assert ("cooldown" in update) == (entry.cooldown_line is not None)
        assert (update.get("cooldown") or {}).get("default-days") == entry.days


def write(root: Path, name: str, text: str) -> None:
    (root / ".github").mkdir()
    (root / ".github" / name).write_text(text)


FILE_NAMES = st.sampled_from(["dependabot.yml", "dependabot.yaml"])


@settings(max_examples=300, deadline=None)
@given(documents(), st.integers(min_value=1, max_value=10), FILE_NAMES)
def test_each_entry_gets_the_verdict_its_cooldown_earns(
    document: Document, needed: int, name: str
) -> None:
    assert_yaml_agrees(document)
    with tempfile.TemporaryDirectory() as tmp:
        write(Path(tmp), name, document.text)
        findings = cooldowns.check_dependabot(Path(tmp), [f".github/{name}"], needed, "r")
    assert len(findings) == len(document.entries)
    for finding, entry in zip(findings, document.entries, strict=True):
        if entry.cooldown_line is None:
            expected = ("MISSING", entry.line)
        elif entry.days is None:
            expected = ("UNKNOWN", entry.cooldown_line)
        else:
            expected = ("OK" if entry.days >= needed else "WEAK", entry.days_line)
        assert (finding["verdict"], finding["line"]) == expected, document.text
        assert finding["detail"].startswith(entry.ecosystem), document.text
        if not entry.as_list:
            assert f"(directory {entry.directories[0]})" in finding["detail"], document.text


@settings(max_examples=300, deadline=None)
@given(documents(), FILE_NAMES)
def test_the_directories_of_uv_and_pip_entries_are_the_covered_ones(
    document: Document, name: str
) -> None:
    assert_yaml_agrees(document)
    expected = {
        directory.strip("/") or "."
        for entry in document.entries
        if entry.ecosystem in {"uv", "pip"}
        for directory in entry.directories
    }
    with tempfile.TemporaryDirectory() as tmp:
        write(Path(tmp), name, document.text)
        assert locks.dependabot_covered_dirs(Path(tmp)) == expected, document.text
