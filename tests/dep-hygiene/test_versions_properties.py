"""Property tests for the version and uv-output parsers in the dep-hygiene scripts."""

import importlib.util
from pathlib import Path
from types import ModuleType

from hypothesis import given
from hypothesis import strategies as st

REPO = Path(__file__).resolve().parents[2]
SKILLS = REPO / "plugins/dep-hygiene/skills"


def load(skill: str, script: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        f"{script}_props", SKILLS / skill / "scripts" / f"{script}.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


locks = load("check-stale-locks", "check_stale_locks")
pins = load("check-pinned-tools", "check_pinned_tools")

NUMBERS = st.integers(min_value=0, max_value=10**6)
RELEASES = st.lists(NUMBERS, min_size=1, max_size=5).map(tuple)
PREFIXES = st.sampled_from(["", "v", "V"])
# What follows the numbers in real tags and versions: rc1, .post1, +local, -alpine.
SUFFIXES = st.sampled_from(
    ["", "rc1", "a2", ".post1", ".dev0", "+local.1", "-alpine", "-rc.1", "-beta.2.3", ".x"]
)


def spell(release: tuple[int, ...], prefix: str = "", suffix: str = "") -> str:
    return prefix + ".".join(map(str, release)) + suffix


@given(st.text(max_size=30))
def test_both_scripts_parse_versions_alike_and_never_raise(text: str) -> None:
    parsed = locks.parse_version(text)
    assert parsed == pins.parse_version(text)
    assert parsed is None or (len(parsed) >= 1 and all(part >= 0 for part in parsed))


@given(RELEASES, PREFIXES, SUFFIXES)
def test_parse_version_reads_back_the_numbers(
    release: tuple[int, ...], prefix: str, suffix: str
) -> None:
    assert locks.parse_version(spell(release, prefix, suffix)) == release


@given(RELEASES, RELEASES, PREFIXES, PREFIXES)
def test_classify_bump_names_the_first_part_that_differs(
    old: tuple[int, ...], new: tuple[int, ...], old_prefix: str, new_prefix: str
) -> None:
    old3, new3 = (*old, 0, 0, 0)[:3], (*new, 0, 0, 0)[:3]
    parts = zip(("major", "minor", "patch"), old3, new3, strict=True)
    differing = [name for name, a, b in parts if a != b]
    expected = differing[0] if differing else "other"
    bump = locks.classify_bump(spell(old, old_prefix), spell(new, new_prefix))
    assert bump == expected
    # the size of a bump does not depend on its direction
    assert bump == locks.classify_bump(spell(new, new_prefix), spell(old, old_prefix))


@given(RELEASES, RELEASES)
def test_compare_versions_orders_like_tuples(
    pinned: tuple[int, ...], latest: tuple[int, ...]
) -> None:
    verdict, note = pins.compare_versions(pinned, latest)
    assert (verdict == "OUTDATED") == (pinned < latest)
    assert (note == "ahead of latest release") == (pinned > latest)
    major_verdict, major_note = pins.compare_versions(pinned, latest, major_only=True)
    assert (major_verdict == "OUTDATED") == (pinned[0] < latest[0])
    assert (major_note == "ahead of latest release") == (pinned[0] > latest[0])


NAMES = st.from_regex(r"[A-Za-z0-9][A-Za-z0-9._-]{0,20}", fullmatch=True)
VERSIONS = st.builds(spell, RELEASES, st.just(""), SUFFIXES)
MOVES = st.one_of(
    st.builds(
        lambda name, old, new: (
            f"Update {name} v{old} -> v{new}",
            {"name": name, "verdict": "OUTDATED", "old": old, "new": new},
        ),
        NAMES,
        VERSIONS,
        VERSIONS,
    ),
    st.builds(
        lambda name, new: (
            f"Add {name} v{new}",
            {"name": name, "verdict": "ADDED", "old": None, "new": new},
        ),
        NAMES,
        VERSIONS,
    ),
    st.builds(
        lambda name, old: (
            f"Remove {name} v{old}",
            {"name": name, "verdict": "REMOVED", "old": old, "new": None},
        ),
        NAMES,
        VERSIONS,
    ),
)
NOISE = st.sampled_from(
    ["", "   ", "Resolved 12 packages in 3ms", "Resolved 1 package in 1.2s", "warning: something"]
)


@given(st.lists(st.one_of(MOVES, NOISE), max_size=12), st.sampled_from(["", "  ", "\t"]))
def test_parse_uv_output_recovers_every_movement_in_order(
    lines: list[tuple[str, dict[str, str | None]] | str], padding: str
) -> None:
    text = [padding + (line if isinstance(line, str) else line[0]) + padding for line in lines]
    packages, notes = locks.parse_uv_output(text)
    assert packages == [line[1] for line in lines if not isinstance(line, str)]
    assert notes == [line for line in lines if isinstance(line, str) and line.startswith("warn")]


@given(st.lists(st.text(max_size=40), max_size=8))
def test_parse_uv_output_accounts_for_every_line(lines: list[str]) -> None:
    packages, notes = locks.parse_uv_output(lines)
    kept = [line for line in lines if line.strip() and not locks.RESOLVED_RE.match(line.strip())]
    assert len(packages) + len(notes) == len(kept)
