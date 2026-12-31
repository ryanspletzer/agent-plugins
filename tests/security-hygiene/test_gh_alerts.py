"""Tests for the shared helpers in plugins/security-hygiene/lib/gh_alerts.py.

Loads the module by path and stubs subprocess or `run_gh`. No gh or network.
"""

import importlib.util
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[2]
MODULE = REPO / "plugins/security-hygiene/lib/gh_alerts.py"

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def lib() -> ModuleType:
    spec = importlib.util.spec_from_file_location("gh_alerts_under_test", MODULE)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def stub_gh(
    monkeypatch: pytest.MonkeyPatch, returncode: int, stdout: str = "", stderr: str = ""
) -> list[list[str]]:
    calls: list[list[str]] = []

    def run(command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(command, returncode, stdout, stderr)

    monkeypatch.setattr(subprocess, "run", run)
    return calls


def test_run_gh_returns_stdout(lib: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = stub_gh(monkeypatch, 0, stdout="ok\n")
    assert lib.run_gh(["rate_limit"]) == "ok\n"
    assert calls == [["gh", "api", "rate_limit"]]


def test_run_gh_raises_what_gh_wrote(lib: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    stub_gh(monkeypatch, 1, stderr="gh: Not Found (HTTP 404)\n")
    with pytest.raises(lib.GhError, match=r"Not Found \(HTTP 404\)"):
        lib.run_gh(["repos/o/r"])


def test_run_gh_names_the_call_when_gh_wrote_nothing(
    lib: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub_gh(monkeypatch, 1)
    with pytest.raises(lib.GhError, match="gh api repos/o/r failed"):
        lib.run_gh(["repos/o/r"])


def test_list_repos_adds_forks_only_on_request(
    lib: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    queries: list[str] = []

    def run_gh(args: list[str]) -> str:
        queries.append(next(arg for arg in args if arg.startswith("q=")))
        return "o/b\no/A\no/b\n"

    monkeypatch.setattr(lib, "run_gh", run_gh)

    assert lib.list_repos("o", include_forks=False) == ["o/A", "o/b"]
    lib.list_repos("o", include_forks=True)
    assert queries == ["q=user:o archived:false", "q=user:o archived:false fork:true"]


def test_read_alerts_parses_one_object_per_line(
    lib: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[list[str]] = []

    def run_gh(args: list[str]) -> str:
        calls.append(args)
        return '{"number": 1}\n\n{"number": 2}\n'

    monkeypatch.setattr(lib, "run_gh", run_gh)

    assert lib.read_alerts("repos/o/r/x/alerts", ".[]") == [{"number": 1}, {"number": 2}]
    assert calls == [["--paginate", "repos/o/r/x/alerts", "--jq", ".[]"]]


def test_age_counts_whole_days(lib: ModuleType) -> None:
    assert lib.age_days("2026-12-20T12:00:00Z", NOW) == 10
    assert lib.age_days("2026-12-20T13:00:00+00:00", NOW) == 9


@pytest.mark.parametrize("created", [None, "", "yesterday", "2026-12-20T12:00:00"])
def test_age_is_none_for_an_unusable_date(lib: ModuleType, created: str | None) -> None:
    assert lib.age_days(created, NOW) is None


def test_age_is_never_negative(lib: ModuleType) -> None:
    assert lib.age_days("2027-01-05T00:00:00Z", NOW) == 0
