"""Unit tests for the helpers the enforcement hooks share (hooks/_utils.py)."""

import importlib.util
import re
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[2]
UTILS = REPO / "plugins/house-baseline/hooks/_utils.py"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("house_baseline_hook_utils", UTILS)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


utils = load()


@pytest.mark.parametrize(
    "command",
    [
        "echo 'pip install x'",
        'echo "pip install x"',
        'echo "a \\" pip install b"',
        "cat <<EOF\npip install requests\nEOF",
        "ls  # pip install x",
    ],
    ids=["single-quoted", "double-quoted", "escaped-quote", "heredoc", "comment"],
)
def test_strip_removes_text_that_is_not_a_command(command: str) -> None:
    assert "pip install" not in utils.strip_quoted_content(command)


def test_strip_preserves_real_command_tokens() -> None:
    assert utils.strip_quoted_content("pip install requests") == "pip install requests"
    assert utils.strip_quoted_content("pip install 'requests'").startswith("pip install")


@pytest.mark.parametrize(
    ("segment", "tokens"),
    [
        ("pip install x", ["pip", "install", "x"]),
        ("FOO=1 BAR=2 pip install x", ["pip", "install", "x"]),
        ("sudo -H pip install x", ["pip", "install", "x"]),
        ("env -i pip install x", ["pip", "install", "x"]),
        ("timeout 30 pytest -x", ["pytest", "-x"]),
        ("timeout -k 5 30 pytest", ["pytest"]),
        ("do pip install $p", ["pip", "install", "$p"]),
        ("command pipx run black", ["pipx", "run", "black"]),
        ("command -v pipx", []),
        ("command -V pipx", []),
        ("", []),
    ],
)
def test_command_tokens(segment: str, tokens: list[str]) -> None:
    assert utils.command_tokens(segment) == tokens


def test_simple_commands_splits_on_every_separator() -> None:
    line = "cd x && FOO=1 uvx ruff; ls | head\n(pytest -q) || true & wait"
    assert utils.simple_commands(line) == [
        ["cd", "x"],
        ["uvx", "ruff"],
        ["ls"],
        ["head"],
        ["pytest", "-q"],
        ["true"],
        ["wait"],
    ]


def test_program_drops_the_directory() -> None:
    assert utils.program([".venv/bin/pip", "install"]) == "pip"
    assert utils.program(["pip"]) == "pip"


def test_program_is_empty_for_a_command_that_runs_nothing() -> None:
    assert utils.program([]) == ""
    assert utils.git_command(utils.command_tokens("FOO=1")) is None
    assert utils.git_command(utils.command_tokens("")) is None


def test_under_uv_run() -> None:
    python = re.compile(r"python3?")
    assert utils.under_uv_run(["python", "-m", "venv"], python) == ["python", "-m", "venv"]
    assert utils.under_uv_run(["uv", "run", "--with", "x", "python", "-m", "venv"], python) == [
        "python",
        "-m",
        "venv",
    ]
    assert utils.under_uv_run(["uv", "run", "ruff", "check"], python) == []
