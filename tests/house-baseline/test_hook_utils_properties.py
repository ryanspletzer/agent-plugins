"""Property tests for the helpers the enforcement hooks share (hooks/_utils.py).

Each test builds shell command lines from a small grammar whose meaning is
known by construction: a sentinel program is either placed where the shell
would run it, or placed where it is only text. The hooks must see it in the
first case and must not in the second.
"""

import importlib.util
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

from hypothesis import given
from hypothesis import strategies as st

REPO = Path(__file__).resolve().parents[2]
UTILS = REPO / "plugins/house-baseline/hooks/_utils.py"

# A program name no wrapper, keyword, or filler text can produce by accident.
SENTINEL = "zzprog"
PAYLOAD = f"{SENTINEL} install x"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("house_baseline_hook_utils_props", UTILS)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


utils = load()


def programs(command: str) -> list[str]:
    """Program names the hooks would see in a command line."""
    stripped = utils.strip_quoted_content(command)
    return [utils.program(tokens) for tokens in utils.simple_commands(stripped)]


# --- Text that is only ever data ----------------------------------------------

# Filler may name the sentinel and hold separators and the other quote
# character: none of that makes it a command while it stays quoted.
WORDS = st.sampled_from(
    [SENTINEL, PAYLOAD, "it", "a b", ";", "&&", "|", "#", "(", ")", "{", "}", "<<EOF", "x=1", "-m"]
)
SINGLE_QUOTED = st.lists(st.one_of(WORDS, st.just('"')), max_size=6).map(
    lambda parts: "'" + " ".join(parts) + "'"
)
DOUBLE_QUOTED = st.lists(st.one_of(WORDS, st.just("'"), st.just('\\"')), max_size=6).map(
    lambda parts: '"' + " ".join(parts) + '"'
)
QUOTED = st.one_of(SINGLE_QUOTED, DOUBLE_QUOTED)
HEREDOC_BODY = st.lists(st.one_of(WORDS, st.just("'"), st.just('"')), max_size=6).map(" ".join)


INLINE = st.one_of(
    QUOTED.map(lambda quoted: f"echo {quoted}"),
    QUOTED.map(lambda quoted: f"echo {SENTINEL} {quoted}"),
    QUOTED.map(lambda quoted: f"git commit -m {quoted}"),
    QUOTED.map(lambda quoted: f"FOO={quoted} ls"),
    st.just(f"grep {SENTINEL} notes.txt"),
    st.just(f"cat docs/{SENTINEL}.md"),
    st.just(f"command -v {SENTINEL}"),
)
"""A complete command that mentions the sentinel without running it."""

TO_END_OF_LINE = st.one_of(
    HEREDOC_BODY.map(lambda body: f"ls # {body}"),
    HEREDOC_BODY.map(lambda body: f"cat <<EOF\n{body}\nEOF"),
    HEREDOC_BODY.map(lambda body: f"cat <<'END'\n{body}\nEND"),
    HEREDOC_BODY.map(lambda body: f'cat <<"END"\n{body}\nEND'),
    HEREDOC_BODY.map(lambda body: f"cat <<-EOF\n\t{body}\n\tEOF"),
)
"""The same, for commands only a newline can follow: comments and heredocs."""


# --- Places where the shell runs a command ------------------------------------

WRAPPER_PREFIXES = [
    "FOO=1",
    "FOO=1 BAR=2",
    "sudo",
    "sudo -H",
    "sudo -u bob",
    "sudo -u bob -g staff",
    "env",
    "env -i",
    "env -u FOO",
    "env FOO=1",
    "nice",
    "nice -n 5",
    "nohup",
    "command",
    "exec",
    "exec -a name",
    "time",
    "time -p",
    "timeout 30",
    "timeout -k 5 30",
    "xargs",
    "xargs -n 1",
    "!",
]


# Each wrapper takes a command the shell runs and returns a longer command
# line in which the shell still runs it.
def backticks(cmd: str) -> str:
    """Backtick substitution, where cmd can be written inside one unchanged."""
    return f"$({cmd})" if "`" in cmd or "\\" in cmd else f"`{cmd}`"


WRAPPERS: list[Callable[[str, str], str]] = [
    lambda cmd, other: f"{other} && {cmd}",
    lambda cmd, other: f"{other}; {cmd}",
    lambda cmd, other: f"{other} || {cmd}",
    lambda cmd, other: f"{other} | {cmd}",
    lambda cmd, other: f"{other}\n{cmd}",
    lambda cmd, other: f"{cmd} && {other}",
    lambda cmd, other: f"{cmd}; {other}",
    lambda cmd, other: f"{cmd} & {other}",
    lambda cmd, other: f"{{ {cmd}; }}",
    lambda cmd, other: f"( {cmd} )",
    lambda cmd, other: f"({cmd})",
    lambda cmd, other: f"x=$({cmd})",
    lambda cmd, other: f'echo "$({cmd})"',
    lambda cmd, other: f'echo "it\'s $({cmd}) done"',
    lambda cmd, other: f"echo {backticks(cmd)}",
    lambda cmd, other: f'echo "{backticks(cmd)}"',
    lambda cmd, other: f"if {other}; then {cmd}; fi",
    lambda cmd, other: f"if {cmd}; then {other}; fi",
    lambda cmd, other: f"for p in a b; do {cmd}; done",
    lambda cmd, other: f"while {other}; do {cmd}; done",
    lambda cmd, other: f"f() {{ {cmd}; }}",
    lambda cmd, other: f"{cmd} # {SENTINEL}",
    lambda cmd, other: f"> out.txt {cmd}",
    lambda cmd, other: f"2>/dev/null {cmd}",
]

# The same, where the command follows text that runs to end of line.
LINE_WRAPPERS: list[Callable[[str, str], str]] = [
    lambda cmd, line: f"{line}\n{cmd}",
    lambda cmd, line: f"x=$({line}\n{cmd})",
    lambda cmd, line: f"{{\n{line}\n{cmd}\n}}",
]


@st.composite
def running(draw: st.DrawFn) -> str:
    """A command line in which the shell runs the sentinel program."""
    prefix = draw(st.one_of(st.just(""), st.sampled_from(WRAPPER_PREFIXES)))
    name = draw(st.sampled_from([SENTINEL, f".venv/bin/{SENTINEL}", f"/usr/bin/{SENTINEL}"]))
    cmd = f"{prefix} {name} install x".strip()
    for inline in draw(st.lists(st.booleans(), max_size=4)):
        if inline:
            cmd = draw(st.sampled_from(WRAPPERS))(cmd, draw(INLINE))
        else:
            cmd = draw(st.sampled_from(LINE_WRAPPERS))(cmd, draw(TO_END_OF_LINE))
    return cmd


@st.composite
def inert(draw: st.DrawFn) -> str:
    """A command line that mentions the sentinel in several places and runs it in none."""
    command = ""
    for _ in range(draw(st.integers(min_value=1, max_value=4))):
        if draw(st.booleans()):
            command += draw(INLINE) + draw(st.sampled_from([" && ", "; ", " | ", " || ", "\n"]))
        else:
            command += draw(TO_END_OF_LINE) + "\n"
    return command + draw(INLINE)


# --- Properties ----------------------------------------------------------------


@given(running())
def test_a_command_the_shell_runs_is_seen(command: str) -> None:
    assert SENTINEL in programs(command), command


@given(inert())
def test_a_command_that_is_only_text_is_not_seen(command: str) -> None:
    assert SENTINEL not in programs(command), command


@given(st.sampled_from(["'", '"', "\\'", '\\"']), st.sampled_from(["pip", "install"]))
def test_quoting_a_word_does_not_hide_the_command(quote: str, word: str) -> None:
    # `"pip" install x`, `pip 'install' x`, and `\pip install x` all run pip install.
    quoted = quote + word + quote if "\\" not in quote else "\\" + word
    command = "pip install x".replace(word, quoted, 1)
    tokens = utils.simple_commands(utils.strip_quoted_content(command))
    assert tokens == [["pip", "install", "x"]], command


# Shell metacharacters weighted heavily, so quotes, substitutions, and
# heredocs open and close in every order.
SHELL_TEXT = st.lists(
    st.one_of(
        st.sampled_from(
            [
                "'",
                '"',
                "\\",
                "`",
                "$(",
                "(",
                ")",
                "#",
                "\n",
                " ",
                ";",
                "&",
                "|",
                "<<",
                "<<-",
                "EOF",
                "$'",
                "{",
                "}",
                "<",
                ">",
                "=",
                "pip",
                "install",
            ]
        ),
        st.text(max_size=3),
    ),
    max_size=40,
).map("".join)


@given(SHELL_TEXT)
def test_any_text_yields_well_formed_tokens(command: str) -> None:
    stripped = utils.strip_quoted_content(command)
    assert isinstance(stripped, str)
    for tokens in utils.simple_commands(stripped):
        assert tokens
        assert all(tokens)
        assert isinstance(utils.program(tokens), str)


def test_deep_nesting_does_not_exhaust_the_stack() -> None:
    depth = 5000
    command = '"$(' * depth + PAYLOAD + ')"' * depth
    assert SENTINEL in programs(command)
