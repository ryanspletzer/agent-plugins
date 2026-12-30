"""Tests for the code scanning alert report script.

Loads plugins/security-hygiene/skills/check-code-scanning-alerts/scripts/
check_code_scanning_alerts.py by path and exercises failure classification,
alert flattening, filtering, ordering, the rendered report, and main() with
the `gh` call monkeypatched. No network.
"""

import importlib.util
import json
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = (
    REPO
    / "plugins/security-hygiene/skills/check-code-scanning-alerts/scripts"
    / "check_code_scanning_alerts.py"
)

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def check() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_code_scanning_alerts", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_alert(**overrides: object) -> dict[str, Any]:
    alert: dict[str, Any] = {
        "number": 3,
        "created_at": "2026-12-20T12:00:00Z",
        "html_url": "https://github.com/o/r/security/code-scanning/3",
        "rule": {
            "id": "py/clear-text-logging-sensitive-data",
            "severity": "error",
            "description": "Clear-text logging of sensitive information",
            "security_severity_level": "high",
        },
        "tool": {"name": "CodeQL"},
        "most_recent_instance": {
            "message": {"text": "This expression logs sensitive data."},
            "location": {"path": "tests/test_oauth.py", "start_line": 160},
            "classifications": ["test"],
        },
    }
    alert.update(overrides)
    return alert


@pytest.mark.parametrize(
    ("stderr", "outcome"),
    [
        ("gh: no analysis found (HTTP 404)", "NO_ANALYSIS"),
        (
            "gh: Code scanning is not enabled for this repository. "
            "Please enable code scanning in the repository settings. (HTTP 403)",
            "NOT_ENABLED",
        ),
        (
            "gh: Advanced Security must be enabled for this repository "
            "to use code scanning. (HTTP 403)",
            "NOT_ENABLED",
        ),
        ("gh: Not Found (HTTP 404)", "ERROR"),
        ("gh: API rate limit exceeded (HTTP 403)", "ERROR"),
        ("", "ERROR"),
    ],
)
def test_classify_failure(check: ModuleType, stderr: str, outcome: str) -> None:
    assert check.classify_failure(stderr)[0] == outcome


def test_classify_failure_keeps_the_first_line_of_an_error(check: ModuleType) -> None:
    detail = check.classify_failure("gh: Not Found (HTTP 404)\nsecond line")[1]
    assert detail == "gh: Not Found (HTTP 404)"


def test_severity_prefers_the_security_level(check: ModuleType) -> None:
    assert check.severity_of(make_alert()) == "high"


def test_severity_falls_back_to_the_rule_severity(check: ModuleType) -> None:
    alert = make_alert(rule={"id": "x", "severity": "warning", "security_severity_level": None})
    assert check.severity_of(alert) == "warning"


@pytest.mark.parametrize("rule", [None, {}, {"severity": "none"}, {"severity": "odd"}])
def test_severity_is_unknown_without_a_usable_value(
    check: ModuleType, rule: dict[str, Any] | None
) -> None:
    assert check.severity_of({"rule": rule}) == "unknown"


def test_normalize_alert(check: ModuleType) -> None:
    assert check.normalize_alert("o/r", make_alert(), NOW) == {
        "repo": "o/r",
        "number": 3,
        "severity": "high",
        "rule": "py/clear-text-logging-sensitive-data",
        "description": "Clear-text logging of sensitive information",
        "tool": "CodeQL",
        "path": "tests/test_oauth.py",
        "line": 160,
        "message": "This expression logs sensitive data.",
        "classifications": ["test"],
        "in_tests": True,
        "created_at": "2026-12-20T12:00:00Z",
        "age_days": 10,
        "url": "https://github.com/o/r/security/code-scanning/3",
    }


def test_normalize_alert_survives_an_empty_alert(check: ModuleType) -> None:
    record = check.normalize_alert("o/r", {}, NOW)
    assert record["severity"] == "unknown"
    assert record["age_days"] is None
    assert record["in_tests"] is False
    assert record["classifications"] == []


@pytest.mark.parametrize("created", [None, "", "yesterday", "2026-12-20T12:00:00"])
def test_age_is_none_for_an_unusable_date(check: ModuleType, created: str | None) -> None:
    assert check.age_days(created, NOW) is None


def test_age_is_never_negative(check: ModuleType) -> None:
    assert check.age_days("2027-01-05T00:00:00Z", NOW) == 0


def record(check: ModuleType, number: int, level: str, tool: str = "CodeQL") -> dict[str, Any]:
    rule = {"id": f"rule/{number}", "security_severity_level": level}
    alert = make_alert(number=number, rule=rule, tool={"name": tool})
    return check.normalize_alert("o/r", alert, NOW)


def test_sort_is_most_severe_first_then_by_number(check: ModuleType) -> None:
    alerts = [record(check, 4, "medium"), record(check, 2, "critical"), record(check, 1, "medium")]
    assert [alert["number"] for alert in check.sort_alerts(alerts)] == [2, 1, 4]


def test_keep_filters_by_tool_ignoring_case(check: ModuleType) -> None:
    assert check.keep(record(check, 1, "low"), {"codeql"}, None)
    assert not check.keep(record(check, 1, "low", tool="zizmor"), {"codeql"}, None)


def test_keep_filters_by_minimum_severity(check: ModuleType) -> None:
    assert check.keep(record(check, 1, "high"), set(), "high")
    assert check.keep(record(check, 1, "critical"), set(), "high")
    assert not check.keep(record(check, 1, "medium"), set(), "high")


def test_repo_report_outcomes(check: ModuleType) -> None:
    assert check.repo_report("o/r", [])["outcome"] == "CLEAN"
    assert check.repo_report("o/r", [record(check, 1, "low")])["outcome"] == "ALERTS"


def test_describe_filters(check: ModuleType) -> None:
    assert check.describe_filters(set(), None) == ""
    assert (
        check.describe_filters({"codeql"}, "high")
        == " (filtered: tool codeql; severity high or higher)"
    )


def test_format_report(check: ModuleType) -> None:
    reports = [
        check.repo_report("o/alerts", [record(check, 3, "high")]),
        check.repo_report("o/clean", []),
        {"repo": "o/none", "outcome": "NO_ANALYSIS", "detail": "x", "alerts": []},
        {"repo": "o/broken", "outcome": "ERROR", "detail": "gh: boom (HTTP 500)", "alerts": []},
    ]
    assert check.format_report(reports, "") == [
        "o/alerts  ALERTS (1)",
        "  #3  high  rule/3  CodeQL  10d  [test]",
        "    tests/test_oauth.py:160",
        "    This expression logs sensitive data.",
        "    https://github.com/o/r/security/code-scanning/3",
        "",
        "CLEAN (1):",
        "  o/clean",
        "",
        "NO_ANALYSIS (1):",
        "  o/none",
        "",
        "ERROR (1):",
        "  o/broken  gh: boom (HTTP 500)",
        "",
        "Total: 1 open alert(s) in 1 of 4 repo(s)",
        "  high: 1",
        "  in test code: 1",
    ]


def test_format_report_without_repos(check: ModuleType) -> None:
    assert check.format_report([], "") == ["No repos to check."]


def fake_gh(check: ModuleType, alerts: dict[str, list[dict[str, Any]] | str]) -> Any:
    """Return a run_gh stand-in: a repo maps to its alerts, or to gh's stderr."""

    def run_gh(args: list[str]) -> str:
        if "search/repositories" in args:
            return "\n".join(alerts) + "\n"
        repo = args[1].removeprefix("repos/").split("/code-scanning/")[0]
        answer = alerts[repo]
        if isinstance(answer, str):
            raise check.GhError(answer)
        return "\n".join(json.dumps(alert) for alert in answer)

    return run_gh


def test_main_reports_every_repo_as_json(
    check: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    answers: dict[str, list[dict[str, Any]] | str] = {
        "o/b": "gh: no analysis found (HTTP 404)",
        "o/a": [make_alert()],
        "o/c": [],
    }
    monkeypatch.setattr(check, "run_gh", fake_gh(check, answers))

    assert check.main(["--json"]) == 0

    reports = json.loads(capsys.readouterr().out)
    assert [(r["repo"], r["outcome"]) for r in reports] == [
        ("o/a", "ALERTS"),
        ("o/b", "NO_ANALYSIS"),
        ("o/c", "CLEAN"),
    ]
    assert reports[0]["alerts"][0]["number"] == 3


def test_main_with_repo_does_not_list_the_owner(
    check: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[list[str]] = []

    def run_gh(args: list[str]) -> str:
        calls.append(args)
        return ""

    monkeypatch.setattr(check, "run_gh", run_gh)

    assert check.main(["--repo", "o/only"]) == 0

    assert len(calls) == 1
    assert calls[0][1].startswith("repos/o/only/code-scanning/alerts")
    assert "CLEAN (1):" in capsys.readouterr().out


def test_main_exits_one_when_a_repo_cannot_be_read(
    check: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(check, "run_gh", fake_gh(check, {"o/a": "gh: Not Found (HTTP 404)"}))

    assert check.main([]) == 1
    assert "o/a  gh: Not Found (HTTP 404)" in capsys.readouterr().out


def test_main_exits_one_when_the_repos_cannot_be_listed(
    check: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def run_gh(args: list[str]) -> str:
        raise check.GhError("gh: Bad credentials (HTTP 401)")

    monkeypatch.setattr(check, "run_gh", run_gh)

    assert check.main([]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Bad credentials" in captured.err


def test_list_repos_adds_forks_only_on_request(
    check: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    queries: list[str] = []

    def run_gh(args: list[str]) -> str:
        queries.append(next(arg for arg in args if arg.startswith("q=")))
        return "o/b\no/A\no/b\n"

    monkeypatch.setattr(check, "run_gh", run_gh)

    assert check.list_repos("o", include_forks=False) == ["o/A", "o/b"]
    check.list_repos("o", include_forks=True)
    assert queries == ["q=user:o archived:false", "q=user:o archived:false fork:true"]
