"""Property tests for how check-stale-locks reads dependency names out of a pyproject.toml."""

import importlib.util
from pathlib import Path
from types import ModuleType
from typing import Any

from hypothesis import given
from hypothesis import strategies as st

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "plugins/dep-hygiene/skills/check-stale-locks/scripts/check_stale_locks.py"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_stale_locks_reqs", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


locks = load()

WORDS = st.from_regex(r"[A-Za-z0-9]{1,6}", fullmatch=True)
SEPARATORS = st.from_regex(r"[-_.]{1,3}", fullmatch=True)


@st.composite
def spelled_names(draw: st.DrawFn) -> tuple[str, str]:
    """One spelling of a distribution name, and its PEP 503 normal form."""
    words = draw(st.lists(WORDS, min_size=1, max_size=4))
    spelling = words[0]
    for word in words[1:]:
        spelling += draw(SEPARATORS) + word
    return spelling, "-".join(word.lower() for word in words)


# What follows the name in a real requirement string.
TAILS = st.sampled_from(
    [
        "",
        ">=1.0",
        "==2.*",
        "~=1.4.2",
        "<2,>=1",
        " >= 1.0",
        "[crypto]>=2.14.0",
        "[standard,extra]",
        "; python_version < '3.12'",
        " ; sys_platform == 'darwin'",
        " @ https://example.org/pkg-1.0-py3-none-any.whl",
        "!=1.5",
    ]
)
PADDING = st.sampled_from(["", " ", "  "])


@st.composite
def requirements(draw: st.DrawFn) -> tuple[str, str]:
    """A requirement string and the normal form of the name it asks for."""
    spelling, normal = draw(spelled_names())
    return draw(PADDING) + spelling + draw(TAILS) + draw(PADDING), normal


@given(spelled_names())
def test_normalize_name_gives_every_spelling_one_form(name: tuple[str, str]) -> None:
    spelling, normal = name
    assert locks.normalize_name(spelling) == normal
    assert locks.normalize_name(normal) == normal


@given(st.text(max_size=30))
def test_normalize_name_is_idempotent(text: str) -> None:
    once = locks.normalize_name(text)
    assert locks.normalize_name(once) == once


@given(requirements())
def test_a_requirement_gives_up_its_name(requirement: tuple[str, str]) -> None:
    text, normal = requirement
    assert locks.normalize_name(locks.extract_requirement_name(text)) == normal


@given(st.text(max_size=40))
def test_extract_requirement_name_returns_the_start_of_the_text(text: str) -> None:
    assert text.strip().startswith(locks.extract_requirement_name(text))


REQUIREMENT_LISTS = st.lists(requirements(), max_size=4)
GROUPS = st.dictionaries(st.sampled_from(["dev", "test", "docs", "lint"]), REQUIREMENT_LISTS)
TOML_VALUES = st.recursive(
    st.one_of(st.booleans(), st.integers(-5, 5), st.floats(allow_nan=False), st.text(max_size=8)),
    lambda children: st.one_of(
        st.lists(children, max_size=3), st.dictionaries(st.text(max_size=8), children, max_size=3)
    ),
    max_leaves=6,
)
NOT_A_LIST = TOML_VALUES.filter(lambda value: not isinstance(value, list))

Pyproject = dict[str, Any]


def texts(pairs: list[tuple[str, str]]) -> list[str]:
    return [text for text, _ in pairs]


def normals(pairs: list[tuple[str, str]]) -> set[str]:
    return {normal for _, normal in pairs}


@st.composite
def pyprojects(draw: st.DrawFn) -> tuple[Pyproject, set[str]]:
    """A parsed pyproject.toml and the names it depends on directly, in all four places."""
    dependencies = draw(REQUIREMENT_LISTS)
    optional = draw(GROUPS)
    groups = draw(GROUPS)
    legacy = draw(REQUIREMENT_LISTS)
    data: Pyproject = {
        "project": {
            "name": "example",
            "dependencies": texts(dependencies),
            "optional-dependencies": {name: texts(group) for name, group in optional.items()},
        },
        "dependency-groups": {
            # an include-group entry names another group, not a dependency
            name: [*texts(group), {"include-group": "other"}]
            for name, group in groups.items()
        },
        "tool": {"uv": {"dev-dependencies": texts(legacy)}, "ruff": {"line-length": 100}},
    }
    expected = normals(dependencies) | normals(legacy)
    for group in (*optional.values(), *groups.values()):
        expected |= normals(group)
    return data, expected


@given(pyprojects())
def test_direct_names_are_read_from_every_place_they_can_be(
    pyproject: tuple[Pyproject, set[str]],
) -> None:
    data, expected = pyproject
    assert locks.direct_dep_names_from_pyproject(data) == expected


SLOTS = [
    ("project", "dependencies"),
    ("project", "optional-dependencies", "dev"),
    ("dependency-groups", "dev"),
    ("tool", "uv", "dev-dependencies"),
]


@given(pyprojects(), st.sampled_from(SLOTS), requirements(), NOT_A_LIST)
def test_a_value_that_is_no_list_adds_no_names(
    pyproject: tuple[Pyproject, set[str]],
    slot: tuple[str, ...],
    only: tuple[str, str],
    value: object,
) -> None:
    """A mistyped table must not crash a run over many repos, nor invent names."""
    data, _ = pyproject
    table = data
    for key in slot[:-1]:
        table = table[key]
    table[slot[-1]] = [only[0]]
    with_name = locks.direct_dep_names_from_pyproject(data)
    table[slot[-1]] = value
    without = locks.direct_dep_names_from_pyproject(data)
    table[slot[-1]] = []
    assert without == locks.direct_dep_names_from_pyproject(data)
    assert without <= with_name


@given(st.dictionaries(st.sampled_from(["project", "dependency-groups", "tool"]), TOML_VALUES))
def test_direct_names_never_raise_on_a_misshapen_file(data: Pyproject) -> None:
    names = locks.direct_dep_names_from_pyproject(data)
    assert all(isinstance(name, str) for name in names)


@given(st.sampled_from(["", "/", "//", " / "]))
def test_the_repo_root_normalizes_to_a_dot(path: str) -> None:
    assert locks.normalize_project_path(path) == "."


@given(
    st.lists(WORDS, min_size=1, max_size=3).map("/".join),
    st.sampled_from(["", "/"]),
    st.sampled_from(["", "/"]),
    PADDING,
)
def test_a_directory_normalizes_to_one_form(path: str, lead: str, trail: str, pad: str) -> None:
    assert locks.normalize_project_path(f"{pad}{lead}{path}{trail}{pad}") == path
    assert locks.normalize_project_path(path) == path
