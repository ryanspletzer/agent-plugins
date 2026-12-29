"""Property tests for the pin rewriter in update_uv_pins.py.

Workflow and Dockerfile text is built line by line together with the text
the rewrite should produce, so each property compares against an answer
known by construction rather than one computed with the same patterns.
"""

import importlib.util
from pathlib import Path
from types import ModuleType

from hypothesis import given
from hypothesis import strategies as st

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "plugins/dep-hygiene/skills/update-uv-pins/scripts/update_uv_pins.py"

NEW_UV = "9.8.7"
NEW_SHA = "f" * 40
NEW_TAG = "v99.0.0"
NEW_USES = f"astral-sh/setup-uv@{NEW_SHA} # {NEW_TAG}"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("update_uv_pins_props", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


uvp = load()

# One piece of a file: the lines as written, and as the rewrite should leave them.
Block = tuple[list[str], list[str]]

VERSIONS = st.sampled_from(["0.9.1", "0.14.0", "10.20.30", NEW_UV])
QUOTES = st.sampled_from(['"', "'", ""])
COMMENTS = st.sampled_from(["", " # pinned", "  # bump deliberately", " #"])
REFS = st.sampled_from(
    ["v5", "v10.4.2", "a" * 40, "36300bab3f61b84e19f32b6bd26b7897f3c7e951", NEW_SHA]
)
USES_COMMENTS = st.sampled_from(["", " # v10.4.2", "  # v5", " # " + NEW_TAG])
# Separators other than \n that str.splitlines would break a line on.
ODD_TEXT = st.sampled_from(
    ["plain", "form\x0cfeed", "line\u2028separator", "unit\x1fsep", "a\x0bb"]
)


def unchanged(*lines: str) -> Block:
    return list(lines), list(lines)


@st.composite
def version_input(draw: st.DrawFn, indent: str, rewritten: bool) -> Block:
    """A `version:` line under `with:`; only setup-uv's is the uv version."""
    quote, comment, old = draw(QUOTES), draw(COMMENTS), draw(VERSIONS)
    new = NEW_UV if rewritten else old
    return (
        [f"{indent}version: {quote}{old}{quote}{comment}"],
        [f"{indent}version: {quote}{new}{quote}{comment}"],
    )


@st.composite
def with_block(draw: st.DrawFn, indent: str, rewritten: bool) -> Block:
    before, after = [f"{indent}with:"], [f"{indent}with:"]
    inputs = [
        unchanged(f"{indent}  enable-cache: true"),
        unchanged(f"{indent}  # version: 0.0.1"),
        unchanged(""),
        unchanged(f"{indent}  python-version: 3.14.0"),
        draw(version_input(f"{indent}  ", rewritten)),
    ]
    for old, new in draw(st.permutations(inputs)):
        if draw(st.booleans()):
            before += old
            after += new
    return before, after


@st.composite
def setup_uv_step(draw: st.DrawFn) -> Block:
    ref, comment = draw(REFS), draw(USES_COMMENTS)
    if draw(st.booleans()):
        before = [f"      - uses: astral-sh/setup-uv@{ref}{comment}"]
        after = [f"      - uses: {NEW_USES}"]
    else:
        before = ["      - name: Install uv", f"        uses: astral-sh/setup-uv@{ref}{comment}"]
        after = ["      - name: Install uv", f"        uses: {NEW_USES}"]
    if draw(st.booleans()):
        before += ["        id: setup-uv"]
        after += ["        id: setup-uv"]
    if draw(st.booleans()):
        old, new = draw(with_block("        ", rewritten=True))
        before += old
        after += new
    return before, after


@st.composite
def other_step(draw: st.DrawFn) -> Block:
    """A step that is not setup-uv: nothing in it is a uv pin."""
    head = draw(
        st.sampled_from(
            [
                ["      - uses: actions/setup-node@" + "b" * 40 + " # v6.1.0"],
                ["      - name: Set up", "        uses: actions/setup-python@v6"],
                ["      - name: Not astral-sh/setup-uv@v1, only a name"],
                ["      # - uses: astral-sh/setup-uv@v1"],
                ["      - run: echo uses astral-sh/setup-uv@v1"],
            ]
        )
    )
    old, new = draw(with_block("        ", rewritten=False))
    return head + old, head + new


@st.composite
def env_block(draw: st.DrawFn) -> Block:
    quote, comment, old = draw(QUOTES), draw(COMMENTS), draw(VERSIONS)
    indent = draw(st.sampled_from(["  ", "      "]))
    return (
        ["env:", f"{indent}UV_VERSION: {quote}{old}{quote}{comment}"],
        ["env:", f"{indent}UV_VERSION: {quote}{NEW_UV}{quote}{comment}"],
    )


@st.composite
def image_line(draw: st.DrawFn) -> Block:
    old = draw(VERSIONS)
    variant = draw(st.sampled_from(["", "-alpine", "-python3.14-trixie-slim"]))
    lead = draw(st.sampled_from(["COPY --from=", "FROM ", "        image: ", "RUN echo "]))
    tail = draw(st.sampled_from(["", " /uv /bin/", " AS uv"]))
    kind = draw(st.sampled_from(["plain", "digest", "comment", "floating", "twice"]))
    image = f"ghcr.io/astral-sh/uv:{old}{variant}"
    if kind == "digest":
        return unchanged(f"{lead}{image}@sha256:{'0' * 64}{tail}")
    if kind == "comment":
        return unchanged(f"  # {lead}{image}{tail}")
    if kind == "floating":
        return unchanged(f"{lead}ghcr.io/astral-sh/uv:latest{tail}")
    rewritten = f"ghcr.io/astral-sh/uv:{NEW_UV}{variant}"
    if kind == "twice":
        return [f"{lead}{image} {image}{tail}"], [f"{lead}{rewritten} {rewritten}{tail}"]
    return [f"{lead}{image}{tail}"], [f"{lead}{rewritten}{tail}"]


FILLER = st.one_of(
    st.sampled_from(
        [
            unchanged(""),
            unchanged("jobs:", "  test:", "    steps:"),
            unchanged("      - run: |", "          uv --version", "          version: 1.2.3"),
            unchanged("name: CI", "on: [push]"),
            unchanged("version: 3.2.1"),
        ]
    ),
    ODD_TEXT.map(lambda text: unchanged(f"# {text}")),
)

BLOCKS = st.one_of(setup_uv_step(), other_step(), env_block(), image_line(), FILLER)


@st.composite
def documents(draw: st.DrawFn) -> tuple[str, str]:
    """A file's text and the text the rewrite should produce."""
    before: list[str] = []
    after: list[str] = []
    for old, new in draw(st.lists(BLOCKS, max_size=8)):
        before += old
        after += new
    newline = draw(st.sampled_from(["\n", "\r\n"]))
    end = draw(st.sampled_from(["", newline]))
    return newline.join(before) + end, newline.join(after) + end


def rewrite(text: str) -> tuple[str, list[str]]:
    new_text, changes = uvp.rewrite(text, NEW_UV, NEW_SHA, NEW_TAG)
    return new_text, changes


@given(documents())
def test_rewrite_changes_exactly_the_pins(document: tuple[str, str]) -> None:
    before, expected = document
    assert rewrite(before)[0] == expected


@given(documents())
def test_rewrite_reports_a_change_exactly_when_the_text_changes(document: tuple[str, str]) -> None:
    before, _ = document
    after, changes = rewrite(before)
    assert bool(changes) == (after != before)


@given(documents())
def test_rewrite_is_idempotent(document: tuple[str, str]) -> None:
    after, _ = rewrite(document[0])
    assert rewrite(after) == (after, [])


@given(st.text(max_size=200))
def test_rewrite_leaves_text_without_pins_alone(text: str) -> None:
    if "setup-uv" in text or "UV_VERSION" in text or "astral-sh/uv" in text:
        return
    assert rewrite(text) == (text, [])


def test_a_crlf_file_keeps_its_line_endings(tmp_path: Path) -> None:
    path = tmp_path / "ci.yml"
    path.write_bytes(b"env:\r\n  UV_VERSION: 0.9.1\r\nname: CI\r\n")
    new_text, changes = rewrite(uvp.read_exact(path))
    uvp.write_exact(path, new_text)
    assert changes == [f"uv 0.9.1 -> {NEW_UV}"]
    assert path.read_bytes() == f"env:\r\n  UV_VERSION: {NEW_UV}\r\nname: CI\r\n".encode()
