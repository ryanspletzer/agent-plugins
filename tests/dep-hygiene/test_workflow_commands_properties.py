"""Property tests for how check-cooldowns finds package-resolving commands in a workflow line."""

import importlib.util
from pathlib import Path
from types import ModuleType

from hypothesis import given
from hypothesis import strategies as st

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "plugins/dep-hygiene/skills/check-cooldowns/scripts/check_cooldowns.py"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_cooldowns_props", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cc = load()

# Commands that resolve packages fresh, with the (family, kind) each belongs to.
FRESH = {
    "uvx ruff check .": ("uv", "tool"),
    "uvx --from betterleaks-cli betterleaks git .": ("uv", "tool"),
    "uv tool install ruff": ("uv", "tool"),
    "uv tool run ruff check": ("uv", "tool"),
    "uv tool upgrade ruff": ("uv", "tool"),
    "uv pip install -e .": ("uv", "project"),
    "uv run --with pytest pytest": ("uv", "project"),
    "uv run -w pytest pytest": ("uv", "project"),
    "uv run --with=pytest pytest -q": ("uv", "project"),
    "npx --yes markdownlint-cli2 .": ("npm", "exec"),
    "npm install": ("npm", "install"),
    "npm i left-pad": ("npm", "install"),
    "npm exec -- tsc": ("npm", "install"),
    "npm update": ("npm", "install"),
    "bunx tsc --noEmit": ("bun", "exec"),
    "bun x tsc": ("bun", "exec"),
    "bun add zod": ("bun", "install"),
    "bun update": ("bun", "install"),
    "bun install": ("bun", "install"),
    "pnpm dlx tsc": ("pnpm", "install"),
    "pnpm add zod": ("pnpm", "install"),
    "pnpm up": ("pnpm", "install"),
    "pnpm update": ("pnpm", "install"),
    "pnpm upgrade": ("pnpm", "install"),
    "pnpm install": ("pnpm", "install"),
    "pnpm i": ("pnpm", "install"),
}
# Commands that install only what a lockfile pins, or install nothing.
INERT = [
    "uv sync --locked",
    "uv run pytest -x",
    "uv run pytest --with-coverage",
    "uv lock --check",
    "uv tool list",
    "npm ci",
    "npm run build",
    "npm test",
    "bun install --frozen-lockfile",
    "bun run build",
    "pnpm install --frozen-lockfile",
    "pnpm run build",
    "make check",
    "cd src/app",
    "echo done",
]
COMMANDS = st.sampled_from([*FRESH, *INERT])
ENV = st.lists(st.sampled_from(["CI=1", "UV_NO_PROGRESS=1", "FOO=", "npm_config_x=y"]), max_size=2)
SEPARATORS = st.sampled_from([" && ", " || ", "; ", " | ", "&&", ";"])
# How a command sits on a workflow line: a run key, a list item, or a block scalar line.
LINE_SHAPES = st.sampled_from(
    ["{}", "  {}", "run: {}", "- run: {}", "      - run: {}", "        run: '{}'", 'run: "{}"']
)


@st.composite
def with_env(draw: st.DrawFn, command: str) -> str:
    return " ".join([*draw(ENV), command])


@st.composite
def chains(draw: st.DrawFn) -> tuple[str, list[tuple[str, str]]]:
    """A line that chains commands, and the fresh resolutions it makes, in order."""
    commands = draw(st.lists(COMMANDS, min_size=1, max_size=4))
    text = draw(with_env(commands[0]))
    for command in commands[1:]:
        text += draw(SEPARATORS) + draw(with_env(command))
    return draw(LINE_SHAPES).format(text), [FRESH[c] for c in commands if c in FRESH]


def classes(line: str) -> list[tuple[str, str]]:
    text = cc._command_text(line)
    found = [cc._classify(segment) for segment in cc._segments(text)] if text else []
    return [each for each in found if each is not None]


@given(chains())
def test_every_fresh_resolution_on_a_line_is_found_and_nothing_else(
    chain: tuple[str, list[tuple[str, str]]],
) -> None:
    line, expected = chain
    assert classes(line) == expected


@given(
    st.sampled_from(sorted(FRESH)),
    ENV,
    st.sampled_from(["echo $({})", "echo `{}`", "x=$({})", "({})", "(cd app && {})", "( {} )"]),
)
def test_a_command_inside_a_substitution_or_subshell_is_found(
    command: str, env: list[str], shape: str
) -> None:
    line = "run: " + shape.format(" ".join([*env, command]))
    assert classes(line) == [FRESH[command]]


@given(
    st.sampled_from(sorted(FRESH)),
    st.sampled_from(["# ", "  # ", "#", "name: ", "- name: ", "    - name: Run ", "uses: x/y@"]),
)
def test_a_comment_or_a_step_name_is_not_a_command(command: str, prefix: str) -> None:
    assert cc._command_text(prefix + command) is None


@given(
    st.sampled_from(sorted(FRESH)),
    st.sampled_from(["echo ", "echo run ", "cat docs/", "curl https://example.org/", "grep -r "]),
    LINE_SHAPES,
)
def test_a_tool_named_in_the_middle_of_a_command_is_not_run(
    command: str, prefix: str, shape: str
) -> None:
    assert classes(shape.format(prefix + command)) == []


@given(st.text(max_size=60))
def test_segments_are_whole_commands(text: str) -> None:
    for segment in cc._segments(text):
        assert segment
        assert segment == segment.strip()
        assert not cc.SEGMENT_SPLIT_RE.search(segment)


@given(st.text(max_size=60))
def test_reading_a_line_never_raises(line: str) -> None:
    for family, kind in classes(line):
        assert family in {"uv", "npm", "bun", "pnpm"}
        assert kind in {"tool", "project", "exec", "install"}


PACKAGES = st.one_of(
    st.from_regex(r"[a-z][a-z0-9._-]{0,10}", fullmatch=True),
    st.from_regex(r"@[a-z][a-z0-9-]{0,6}/[a-z][a-z0-9._-]{0,8}", fullmatch=True),
)
PINS = st.sampled_from(["", "@1.2.3", "@latest", "@^2", "@0.24.2"])
QUOTES = st.sampled_from(["", '"', "'"])
# The runners check-cooldowns asks for a package name: those that may run a local install.
RUNNERS = st.sampled_from(["npx", "bunx", "bun x"])
FLAGS = st.lists(st.sampled_from(["--yes", "-y", "--bun", "--silent"]), max_size=2)
ARGUMENTS = st.lists(st.sampled_from(["--fix", ".", "src/**/*.ts", "other@2"]), max_size=3)


@given(RUNNERS, FLAGS, PACKAGES, PINS, QUOTES, ARGUMENTS)
def test_the_package_a_runner_fetches_is_named_without_its_version(
    runner: str, flags: list[str], package: str, pin: str, quote: str, arguments: list[str]
) -> None:
    segment = " ".join([runner, *flags, f"{quote}{package}{pin}{quote}", *arguments])
    assert cc._package_name(segment) == package


@given(RUNNERS, FLAGS)
def test_a_runner_with_no_package_names_none(runner: str, flags: list[str]) -> None:
    assert cc._package_name(" ".join([runner, *flags])) is None
