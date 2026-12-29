"""Tests for the code-baseline skill's scaffold script.

Loads plugins/house-baseline/skills/code-baseline/scripts/scaffold.py by path and exercises
floor parsing, ruff.toml creation, the cool-down text edit, and the dry-run and
apply cycle inside tmp_path. No network.
"""

import importlib.util
import sys
import tomllib
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "plugins/house-baseline/skills/code-baseline/scripts/scaffold.py"

BASE = '[project]\nname = "demo"\nversion = "0.1.0"\nrequires-python = ">=3.11"\n'


@pytest.fixture(scope="module")
def sc() -> ModuleType:
    spec = importlib.util.spec_from_file_location("scaffold", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses resolves annotations through sys.modules
    spec.loader.exec_module(module)
    return module


def project(tmp_path: Path, pyproject: str | None = BASE, **files: str) -> Path:
    if pyproject is not None:
        (tmp_path / "pyproject.toml").write_text(pyproject)
    for name, text in files.items():
        (tmp_path / name.replace("_dot_", ".")).write_text(text)
    return tmp_path


def go(sc: ModuleType, path: Path, apply: bool = False) -> dict[str, Any]:
    args = sc.parse_args(["--lang", "python", "--path", str(path), *(["--apply"] if apply else [])])
    return sc.run(args)


def snapshot(path: Path) -> dict[str, str]:
    return {p.name: p.read_text() for p in path.iterdir()}


@pytest.mark.parametrize(
    ("spec", "floor"),
    [
        (">=3.11", "3.11"),
        (">=3.12,<4", "3.12"),
        (">= 3.10.2, <4", "3.10"),
        ("~=3.13", "3.13"),
        ("==3.11.*", "3.11"),
        (">3.10", None),
        (">=3", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_floor(sc: ModuleType, spec: str | None, floor: str | None) -> None:
    assert sc.parse_floor(spec) == floor


def test_ruff_toml_created_with_floor(sc: ModuleType, tmp_path: Path) -> None:
    result = go(sc, project(tmp_path, BASE.replace(">=3.11", "~=3.13")))
    ruff = next(a for a in result["actions"] if a["path"] == "ruff.toml")
    assert ruff["kind"] == "create"
    assert '+target-version = "py313"' in ruff["diff"]
    assert "line-length = 100" in ruff["diff"]


def test_unparseable_floor_keeps_asset_value_with_note(sc: ModuleType, tmp_path: Path) -> None:
    result = go(sc, project(tmp_path, BASE.replace('requires-python = ">=3.11"\n', "")))
    assert 'target-version = "py312"' in result["actions"][0]["diff"]
    assert any("floor not determined" in n for n in result["notes"])


@pytest.mark.parametrize("name", ["ruff.toml", ".ruff.toml"])
def test_existing_ruff_file_left_alone(sc: ModuleType, tmp_path: Path, name: str) -> None:
    (tmp_path / name).write_text('target-version = "py310"\n')
    result = go(sc, project(tmp_path))
    assert all(a["path"] != "ruff.toml" for a in result["actions"])
    assert any("left alone" in n for n in result["notes"])
    assert any('"py310" differs' in n for n in result["notes"])
    assert (tmp_path / name).read_text() == 'target-version = "py310"\n'


def test_existing_tool_ruff_table_left_alone(sc: ModuleType, tmp_path: Path) -> None:
    result = go(sc, project(tmp_path, BASE + "\n[tool.ruff]\nline-length = 88\n"))
    assert all(a["path"] != "ruff.toml" for a in result["actions"])
    assert any("left alone" in n for n in result["notes"])
    assert not any("differs" in n for n in result["notes"])


def test_existing_ruff_config_missing_house_rule_sets_noted(sc: ModuleType, tmp_path: Path) -> None:
    (tmp_path / "ruff.toml").write_text('[lint]\nselect = ["E", "F"]\nextend-select = ["I"]\n')
    result = go(sc, project(tmp_path))
    note = next(n for n in result["notes"] if "does not select" in n)
    assert note.endswith("W, B, UP, S, SIM, C4, RUF, ANN, DTZ, PTH, PERF, PLE, PLW.")


@pytest.mark.parametrize(
    "ruff_table",
    [
        '[tool.ruff.lint]\nselect = ["ALL"]\n',
        (
            '[tool.ruff]\nselect = ["E", "W", "F", "I", "B", "UP", "S", "SIM", "C4", "RUF"]\n'
            'extend-select = ["ANN", "DTZ", "PTH", "PERF", "PLE", "PLW"]\n'
        ),
    ],
)
def test_existing_ruff_config_with_house_rule_sets_not_noted(
    sc: ModuleType, tmp_path: Path, ruff_table: str
) -> None:
    result = go(sc, project(tmp_path, BASE + "\n" + ruff_table))
    assert not any("does not select" in n for n in result["notes"])


def test_cooldown_appended_when_no_table(sc: ModuleType, tmp_path: Path) -> None:
    result = go(sc, project(tmp_path, BASE + "\n[tool.other]\nx = 1\n"))
    edit = next(a for a in result["actions"] if a["path"] == "pyproject.toml")
    assert edit["kind"] == "edit"
    assert '+[tool.uv]\n+exclude-newer = "3 days"' in edit["diff"]
    go(sc, tmp_path, apply=True)
    text = (tmp_path / "pyproject.toml").read_text()
    assert text == BASE + '\n[tool.other]\nx = 1\n\n[tool.uv]\nexclude-newer = "3 days"\n'


def test_cooldown_inserted_under_existing_header_byte_for_byte(
    sc: ModuleType, tmp_path: Path
) -> None:
    original = (
        BASE
        + '\n[tool.uv]  # uv settings\n# keep me\ndev-dependencies = ["x"]\n\n[tool.z]\na = 1\n'
    )
    go(sc, project(tmp_path, original), apply=True)
    expected = original.replace("# uv settings\n", '# uv settings\nexclude-newer = "3 days"\n')
    assert (tmp_path / "pyproject.toml").read_text() == expected


def test_already_correct_is_in_sync(sc: ModuleType, tmp_path: Path) -> None:
    pyproject = BASE + '\n[tool.uv]\nexclude-newer = "3 days"\n'
    project(tmp_path, pyproject, ruff_dot_toml="")
    result = go(sc, tmp_path)
    assert result["outcome"] == "IN_SYNC"
    assert result["actions"] == []


def test_different_value_left_alone_with_note(sc: ModuleType, tmp_path: Path) -> None:
    pyproject = BASE + '\n[tool.uv]\nexclude-newer = "7 days"\n'
    result = go(sc, project(tmp_path, pyproject))
    assert all(a["path"] != "pyproject.toml" for a in result["actions"])
    assert any("'7 days'" in n for n in result["notes"])


def test_workspace_subtable_only_gets_new_header_and_stays_valid(
    sc: ModuleType, tmp_path: Path
) -> None:
    pyproject = BASE + '\n[tool.uv.workspace]\nmembers = ["a"]\n'
    go(sc, project(tmp_path, pyproject), apply=True)
    parsed = tomllib.loads((tmp_path / "pyproject.toml").read_text())
    assert parsed["tool"]["uv"]["exclude-newer"] == "3 days"
    assert parsed["tool"]["uv"]["workspace"] == {"members": ["a"]}


def test_dotted_definition_fails_and_writes_nothing(sc: ModuleType, tmp_path: Path) -> None:
    pyproject = BASE + "\n[tool]\nuv.sources = {}\n"
    project(tmp_path, pyproject)
    before = snapshot(tmp_path)
    result = go(sc, tmp_path, apply=True)
    assert result["outcome"] == "FAILED"
    assert snapshot(tmp_path) == before


def test_uv_toml_with_key_satisfies(sc: ModuleType, tmp_path: Path) -> None:
    (tmp_path / "ruff.toml").write_text("")
    result = go(sc, project(tmp_path, uv_dot_toml='exclude-newer = "3 days"\n'))
    assert result["outcome"] == "IN_SYNC"
    assert any("uv.toml" in n for n in result["notes"])


def test_missing_path_pyproject_or_invalid_toml_blocked(sc: ModuleType, tmp_path: Path) -> None:
    assert go(sc, tmp_path / "nope")["outcome"] == "BLOCKED"
    missing = go(sc, tmp_path)
    assert missing["outcome"] == "BLOCKED"
    assert "uv init" in missing["error"]
    project(tmp_path, "[project\n")
    assert go(sc, tmp_path)["outcome"] == "BLOCKED"


def test_exit_codes(sc: ModuleType) -> None:
    assert sc.EXIT_CODES["BLOCKED"] == 2
    assert sc.EXIT_CODES["FAILED"] == 1


def test_dry_run_writes_nothing(sc: ModuleType, tmp_path: Path) -> None:
    project(tmp_path)
    before = snapshot(tmp_path)
    result = go(sc, tmp_path)
    assert result["outcome"] == "WOULD_CHANGE"
    assert snapshot(tmp_path) == before


def test_apply_twice_changed_then_in_sync(sc: ModuleType, tmp_path: Path) -> None:
    project(tmp_path)
    assert go(sc, tmp_path, apply=True)["outcome"] == "CHANGED"
    assert 'target-version = "py311"' in (tmp_path / "ruff.toml").read_text()
    assert go(sc, tmp_path, apply=True)["outcome"] == "IN_SYNC"
