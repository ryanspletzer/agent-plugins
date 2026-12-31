"""Shared utilities for agent-CLI PreToolUse enforcement hooks."""

import re

# A quoted string made only of these is one plain word, so it is kept:
# `"pip" install x` runs pip just as `pip install x` does.
_PLAIN_WORD = re.compile(r"[\w./+:=@%,-]*")

# `<<WORD`, `<<-WORD`, `<<'WORD'`, `<<"WORD"`, `<<\WORD`
_HEREDOC = re.compile(r"<<(-?)[ \t]*(?:'([^'\n]*)'|\"([^\"\n]*)\"|\\?([\w.-]+))")

# Characters after which a `#` starts a comment.
_WORD_BREAKS = frozenset(" \t\n;&|()<>")


def _literal(text: str) -> str:
    """What a quoted string leaves behind: itself when a plain word, else `_`."""
    return text if _PLAIN_WORD.fullmatch(text) else "_"


def _skip_heredocs(command: str, i: int, pending: list[tuple[str, bool]]) -> int:
    """Index of the line after the bodies of the heredocs opened on one line."""
    for delimiter, strip_tabs in pending:
        while i < len(command):
            newline = command.find("\n", i)
            line = command[i:] if newline == -1 else command[i:newline]
            i = len(command) if newline == -1 else newline + 1
            if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                break
    return i


def strip_quoted_content(command: str) -> str:
    """Reduce a shell command line to the text the shell reads as commands.

    One left-to-right pass, tracking the quoting state the way a shell does:

    1. Heredoc bodies are removed; the rest of the opening line is kept.
    2. A single- or double-quoted string becomes the word it holds when
       that is a plain word, and `_` otherwise.
    3. A command substitution, `$(...)` or backticks, is kept as `(...)`
       even inside double quotes, because the shell runs what it holds.
    4. A backslash-escaped character becomes that character when it is
       part of a word, and `_` otherwise; an escaped newline joins lines.
    5. Comments are removed, from a `#` that starts a word to end of line.

    Quoted text can therefore never supply a separator or a second word,
    so only real command tokens remain for keyword matching.
    """
    out: list[str] = []
    # Open constructs, innermost last. A double-quoted string is
    # ['"', literal characters, holds a substitution]; a substitution is
    # [')', open parentheses inside it] or ['`'].
    stack: list[list] = []
    pending: list[tuple[str, bool]] = []
    word_start = True
    i, n = 0, len(command)

    while i < n:
        c = command[i]
        top = stack[-1] if stack else None

        if top is not None and top[0] == '"':
            if c == "\\" and i + 1 < n:
                top[1].append(command[i + 1])
                i += 2
            elif c == '"':
                stack.pop()
                out.append("_" if top[2] else _literal("".join(top[1])))
                word_start = False
                i += 1
            elif c == "`" or command.startswith("$(", i):
                top[2] = True
                stack.append(["`"] if c == "`" else [")", 0])
                out.append("(")
                word_start = True
                i += 1 if c == "`" else 2
            else:
                top[1].append(c)
                i += 1
            continue

        if c == "\\":
            escaped = command[i + 1 : i + 2]
            if escaped != "\n":
                out.append(escaped if escaped.isalnum() or escaped in ("_", ".", "/", "-") else "_")
                word_start = False
            i += 2
        elif c == "'":
            ansi_c = command[i - 1 : i] == "$"
            j = i + 1
            while j < n and command[j] != "'":
                j += 2 if ansi_c and command[j] == "\\" else 1
            out.append(_literal(command[i + 1 : j]))
            word_start = False
            i = j + 1
        elif c == '"':
            stack.append(['"', [], False])
            i += 1
        elif c == "`":
            if top is not None and top[0] == "`":
                stack.pop()
                out.append(")")
            else:
                stack.append(["`"])
                out.append("(")
            word_start = True
            i += 1
        elif c == "(":
            if top is not None and top[0] == ")":
                top[1] += 1
            out.append(c)
            word_start = True
            i += 1
        elif c == ")":
            if top is not None and top[0] == ")":
                if top[1] == 0:
                    stack.pop()
                else:
                    top[1] -= 1
            out.append(c)
            word_start = True
            i += 1
        elif c == "#" and word_start:
            newline = command.find("\n", i)
            i = n if newline == -1 else newline
        elif c == "\n":
            out.append(c)
            i = _skip_heredocs(command, i + 1, pending)
            pending.clear()
            word_start = True
        elif command.startswith("<<<", i):
            out.append("<<<")
            word_start = True
            i += 3
        elif command.startswith("<<", i):
            m = _HEREDOC.match(command, i)
            if m:
                delimiter = next(g for g in m.groups()[1:] if g is not None)
                pending.append((delimiter, bool(m.group(1))))
            out.append("<<")
            word_start = True
            i += 2
        else:
            out.append(c)
            word_start = c in _WORD_BREAKS
            i += 1

    # A double-quoted string left open still stands for a word.
    out.extend("_" for frame in stack if frame[0] == '"')
    return "".join(out)


# Words that can precede the program in a simple command: wrapper commands
# and the shell keywords that open a clause.
WRAPPERS = {
    "sudo", "command", "env", "exec", "nohup", "time", "nice", "xargs",
    "do", "then", "else", "elif", "if", "while", "until", "!", "{",
}  # fmt: skip

# Wrapper flags that take their value as the next token, so the value is
# not mistaken for the program: `sudo -u bob pip install x` runs pip.
VALUE_FLAGS = {
    "sudo": {
        "-u", "-g", "-h", "-p", "-C", "-D", "-R", "-T", "-U", "-r", "-t",
        "--user", "--group", "--host", "--prompt", "--chdir", "--chroot",
        "--close-from", "--command-timeout", "--other-user", "--role", "--type",
    },
    "env": {"-u", "-C", "--unset", "--chdir"},
    "exec": {"-a"},
    "nice": {"-n", "--adjustment"},
    "time": {"-o", "-f", "--output", "--format"},
    "xargs": {
        "-n", "-I", "-P", "-L", "-s", "-E", "-d", "-a", "-R", "-S", "-J",
        "--max-args", "--max-procs", "--max-lines", "--max-chars", "--delimiter",
        "--arg-file", "--replace", "--eof",
    },
}  # fmt: skip

# A redirection written as its own token: `>`, `2>>`, `<`, `&>`.
_REDIRECT = re.compile(r"(?:\d*|&)(?:>>?|<)&?")


def command_tokens(segment: str) -> list[str]:
    """Tokens of one simple command, starting at the program it runs.

    Drops leading VAR=value assignments, redirections, wrapper commands
    with their flags and flag values, and `timeout` with its duration, so
    `FOO=1 sudo -u bob pip install x` yields `["pip", "install", "x"]`.
    """
    tokens = segment.split()
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if re.match(r"[A-Za-z_]\w*=", tok):
            i += 1
        elif m := _REDIRECT.match(tok):
            # `> file cmd` spends a second token on the target; `>file cmd` does not
            i += 2 if m.end() == len(tok) else 1
        elif tok in WRAPPERS:
            # `command -v name` looks a program up; it runs nothing
            if tok == "command" and tokens[i + 1 : i + 2] in (["-v"], ["-V"]):
                return []
            value_flags = VALUE_FLAGS.get(tok, ())
            i += 1
            while i < len(tokens) and tokens[i].startswith("-"):
                i += 2 if tokens[i] in value_flags else 1
        elif tok == "timeout":
            i += 1
            while i < len(tokens) and (tokens[i].startswith("-") or re.match(r"\d", tokens[i])):
                i += 1
        else:
            break
    return tokens[i:]


def simple_commands(command: str) -> list[list[str]]:
    """Token lists for each simple command in a quote-stripped command line.

    Enforcement hooks match on the program a command runs, not on a word
    that merely appears among its arguments, so `grep pipx docs/` and
    `cat check-pipx.py` never look like running pipx.
    """
    segments = (command_tokens(s) for s in re.split(r"[;&|()\n]+", command))
    return [tokens for tokens in segments if tokens]


def program(tokens: list[str]) -> str:
    """The program name of a simple command, without its directory.

    Empty for a command that runs nothing, such as a lone `FOO=1`.
    """
    return tokens[0].rsplit("/", 1)[-1] if tokens else ""


def under_uv_run(tokens: list[str], name: re.Pattern[str]) -> list[str]:
    """The command `uv run` launches, when its program matches name.

    `uv run --with x python -m venv .venv` yields `["python", "-m", ...]`.
    Returns tokens unchanged when the command is not `uv run`, and an
    empty list when no later token names a matching program.
    """
    if tokens[:2] != ["uv", "run"]:
        return tokens
    for i in range(2, len(tokens)):
        if name.fullmatch(program(tokens[i:])):
            return tokens[i:]
    return []


# git's own options that take their value as the next token, so the value is
# not mistaken for the subcommand: `git -C repo add x` runs `add`.
GIT_VALUE_OPTIONS = {
    "-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path",
    "--config-env", "--super-prefix",
}  # fmt: skip


def git_command(tokens: list[str]) -> tuple[list[str], str, list[str]] | None:
    """Split a git command into its own options, its subcommand, and that one's arguments.

    `git -C repo commit -m x` yields `(["-C", "repo"], "commit", ["-m", "x"])`.
    Returns None for a command that is not git, or that names no subcommand.
    """
    if program(tokens) != "git":
        return None
    i = 1
    while i < len(tokens) and tokens[i].startswith("-"):
        i += 2 if tokens[i] in GIT_VALUE_OPTIONS else 1
    if i >= len(tokens):
        return None
    return tokens[1:i], tokens[i], tokens[i + 1 :]


def has_short_flag(args: list[str], letter: str, value_letters: str) -> bool:
    """Whether a short option is given, alone or in a cluster such as `-am`.

    A cluster is read up to the first letter that takes a value, since the
    rest of the token is that value: in `-mn` the `n` is a commit message.
    Arguments after `--` are paths.
    """
    for arg in args:
        if arg == "--":
            return False
        if re.fullmatch(r"-[A-Za-z]+", arg):
            for char in arg[1:]:
                if char == letter:
                    return True
                if char in value_letters:
                    break
    return False
