"""Tests for the Dependabot alert report script.

Loads plugins/security-hygiene/skills/check-dependabot-alerts/scripts/
check_dependabot_alerts.py by path and exercises failure classification,
alert flattening, filtering, ordering, the rendered report, and main() with
the `gh` call monkeypatched. No network.
"""

import importlib.util
import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

REPO = Path(__file__).resolve().parents[2]
SCRIPT = (
    REPO
    / "plugins/security-hygiene/skills/check-dependabot-alerts/scripts"
    / "check_dependabot_alerts.py"
)

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_dependabot_alerts", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MODULE = load()


@pytest.fixture(scope="module")
def check() -> ModuleType:
    return MODULE


def make_alert(**overrides: object) -> dict[str, Any]:
    alert: dict[str, Any] = {
        "number": 26,
        "created_at": "2026-12-20T12:00:00Z",
        "html_url": "https://github.com/o/r/security/dependabot/26",
        "dependency": {
            "package": {"ecosystem": "npm", "name": "cross-spawn"},
            "manifest_path": "bun.lock",
            "scope": "development",
            "relationship": "transitive",
        },
        "security_advisory": {
            "ghsa_id": "GHSA-ghv9-86vm-4v8m",
            "cve_id": "CVE-2026-137199",
            "summary": "cross-spawn: Command injection on Windows",
            "severity": "critical",
        },
        "security_vulnerability": {
            "severity": "critical",
            "vulnerable_version_range": ">= 7.0.0, < 7.1.0",
            "first_patched_version": {"identifier": "7.1.0"},
        },
    }
    alert.update(overrides)
    return alert


def record(check: ModuleType, **overrides: object) -> dict[str, Any]:
    return check.normalize_alert("o/r", make_alert(**overrides), NOW)


@pytest.mark.parametrize(
    ("stderr", "outcome"),
    [
        ("gh: Dependabot alerts are disabled for this repository. (HTTP 403)", "NOT_ENABLED"),
        ("gh: Dependabot alerts are not enabled for this repository. (HTTP 403)", "NOT_ENABLED"),
        ("gh: Not Found (HTTP 404)", "ERROR"),
        ("gh: API rate limit exceeded (HTTP 403)", "ERROR"),
        ("gh: Resource not accessible by integration (HTTP 403)", "ERROR"),
        ("", "ERROR"),
    ],
)
def test_classify_failure(check: ModuleType, stderr: str, outcome: str) -> None:
    assert check.classify_failure(stderr)[0] == outcome


def test_classify_failure_keeps_the_first_line_of_an_error(check: ModuleType) -> None:
    assert check.classify_failure("gh: boom (HTTP 500)\nmore")[1] == "gh: boom (HTTP 500)"


def test_normalize_alert(check: ModuleType) -> None:
    assert record(check) == {
        "repo": "o/r",
        "number": 26,
        "severity": "critical",
        "package": "cross-spawn",
        "ecosystem": "npm",
        "manifest": "bun.lock",
        "scope": "development",
        "relationship": "transitive",
        "vulnerable_range": ">= 7.0.0, < 7.1.0",
        "fixed_in": "7.1.0",
        "ghsa": "GHSA-ghv9-86vm-4v8m",
        "cve": "CVE-2026-137199",
        "summary": "cross-spawn: Command injection on Windows",
        "created_at": "2026-12-20T12:00:00Z",
        "age_days": 10,
        "url": "https://github.com/o/r/security/dependabot/26",
    }


def test_normalize_alert_survives_an_empty_alert(check: ModuleType) -> None:
    empty = check.normalize_alert("o/r", {}, NOW)
    assert empty["severity"] == "unknown"
    assert empty["fixed_in"] is None
    assert empty["age_days"] is None
    assert check.format_alert(empty)


def test_severity_falls_back_to_the_vulnerability(check: ModuleType) -> None:
    alert = make_alert(security_advisory={}, security_vulnerability={"severity": "HIGH"})
    assert check.severity_of(alert) == "high"


def test_an_alert_without_a_patch_has_no_fixed_version(check: ModuleType) -> None:
    unpatched = record(check, security_vulnerability={"first_patched_version": None})
    assert unpatched["fixed_in"] is None
    assert "no fixed version" in check.format_alert(unpatched)[1]


def test_sort_is_most_severe_first_then_by_number(check: ModuleType) -> None:
    low = record(check, number=1, security_advisory={"severity": "low"})
    high_late = record(check, number=9, security_advisory={"severity": "high"})
    high_early = record(check, number=2, security_advisory={"severity": "high"})
    numbers = [a["number"] for a in check.sort_alerts([low, high_late, high_early])]
    assert numbers == [2, 9, 1]


def test_keep_filters(check: ModuleType) -> None:
    alert = record(check, security_advisory={"severity": "medium"})
    assert check.keep(alert, set(), None, None)
    assert check.keep(alert, {"npm"}, "development", "medium")
    assert not check.keep(alert, {"pip"}, None, None)
    assert not check.keep(alert, set(), "runtime", None)
    assert not check.keep(alert, set(), None, "high")
    assert check.keep(alert, set(), None, "low")


def test_describe_filters(check: ModuleType) -> None:
    assert check.describe_filters(set(), None, None) == ""
    assert (
        check.describe_filters({"npm"}, "runtime", "high")
        == " (filtered: ecosystem npm; scope runtime; severity high or higher)"
    )


def test_format_report(check: ModuleType) -> None:
    runtime = make_alert(number=3)
    runtime["dependency"] = {**runtime["dependency"], "scope": "runtime"}
    runtime["security_vulnerability"] = {"vulnerable_version_range": "< 2.0.0"}
    reports = [
        check.repo_report(
            "o/a",
            [check.normalize_alert("o/a", a, NOW) for a in (make_alert(), runtime)],
        ),
        check.repo_report("o/b", []),
        {"repo": "o/c", "outcome": "NOT_ENABLED", "detail": "off", "alerts": []},
        {"repo": "o/d", "outcome": "ERROR", "detail": "gh: boom (HTTP 500)", "alerts": []},
    ]
    assert check.format_report(reports, "") == [
        "o/a  ALERTS (2)",
        "  #3  critical  cross-spawn  npm  10d  [runtime]  [transitive]",
        "    bun.lock  affects < 2.0.0  no fixed version",
        "    GHSA-ghv9-86vm-4v8m  CVE-2026-137199  cross-spawn: Command injection on Windows",
        "    https://github.com/o/r/security/dependabot/26",
        "  #26  critical  cross-spawn  npm  10d  [development]  [transitive]",
        "    bun.lock  affects >= 7.0.0, < 7.1.0  fixed in 7.1.0",
        "    GHSA-ghv9-86vm-4v8m  CVE-2026-137199  cross-spawn: Command injection on Windows",
        "    https://github.com/o/r/security/dependabot/26",
        "",
        "CLEAN (1):",
        "  o/b",
        "",
        "NOT_ENABLED (1):",
        "  o/c",
        "",
        "ERROR (1):",
        "  o/d  gh: boom (HTTP 500)",
        "",
        "Total: 2 open alert(s) in 1 of 4 repo(s)",
        "  critical: 2",
        "  in runtime dependencies: 1",
        "  with no fixed version: 1",
    ]


def test_format_report_without_repos(check: ModuleType) -> None:
    assert check.format_report([], "") == ["No repos to check."]


def fake_gh(check: ModuleType, answers: dict[str, Any]) -> Callable[[list[str]], str]:
    """Return a run_gh stand-in: a repo maps to its alerts, or to gh's stderr."""

    def run_gh(args: list[str]) -> str:
        if "search/repositories" in args:
            return "\n".join(answers)
        repo = next(arg for arg in args if arg.startswith("repos/")).split("/dependabot/")[0][6:]
        answer = answers[repo]
        if isinstance(answer, str):
            raise check.GhError(answer)
        return "\n".join(json.dumps(alert) for alert in answer)

    return run_gh


def test_main_reports_every_repo_as_json(
    check: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    answers = {
        "o/a": [make_alert()],
        "o/b": [],
        "o/c": "gh: Dependabot alerts are disabled for this repository. (HTTP 403)",
    }
    monkeypatch.setattr(check.gh_alerts, "run_gh", fake_gh(check, answers))

    assert check.main(["--owner", "o", "--json"]) == 0

    reports = json.loads(capsys.readouterr().out)
    assert [(r["repo"], r["outcome"]) for r in reports] == [
        ("o/a", "ALERTS"),
        ("o/b", "CLEAN"),
        ("o/c", "NOT_ENABLED"),
    ]
    assert reports[0]["alerts"][0]["package"] == "cross-spawn"


def test_main_applies_the_filters(
    check: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(check.gh_alerts, "run_gh", fake_gh(check, {"o/a": [make_alert()]}))

    assert check.main(["--repo", "o/a", "--scope", "runtime"]) == 0

    out = capsys.readouterr().out
    assert "CLEAN (1):" in out
    assert "Total: 0 open alert(s) in 0 of 1 repo(s) (filtered: scope runtime)" in out


def test_main_with_repo_does_not_list_the_owner(
    check: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def run_gh(args: list[str]) -> str:
        assert "search/repositories" not in args
        return ""

    monkeypatch.setattr(check.gh_alerts, "run_gh", run_gh)

    assert check.main(["--repo", "o/a"]) == 0
    assert "CLEAN (1):" in capsys.readouterr().out


def test_main_exits_one_when_a_repo_cannot_be_read(
    check: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        check.gh_alerts, "run_gh", fake_gh(check, {"o/a": "gh: Not Found (HTTP 404)"})
    )

    assert check.main(["--owner", "o"]) == 1
    assert "o/a  gh: Not Found (HTTP 404)" in capsys.readouterr().out


def test_main_exits_one_when_the_repos_cannot_be_listed(
    check: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def run_gh(args: list[str]) -> str:
        raise check.GhError("gh: Bad credentials (HTTP 401)")

    monkeypatch.setattr(check.gh_alerts, "run_gh", run_gh)

    assert check.main(["--owner", "o"]) == 1
    assert "Bad credentials" in capsys.readouterr().err


# --- properties -------------------------------------------------------------------

text = st.text(max_size=20)
maybe_text = st.none() | text


def objects(**fields: st.SearchStrategy[Any]) -> st.SearchStrategy[Any]:
    """An object GitHub may send as null, or with any of its fields missing."""
    return st.none() | st.fixed_dictionaries({}, optional=fields)


# The shape GitHub documents, with every field optional or null and every
# string arbitrary: an object is never a string, but it may be absent.
ALERTS = st.fixed_dictionaries(
    {},
    optional={
        "number": st.none() | st.integers(min_value=0, max_value=10**6),
        "created_at": maybe_text,
        "html_url": maybe_text,
        "dependency": objects(
            package=objects(name=maybe_text, ecosystem=maybe_text),
            manifest_path=maybe_text,
            scope=maybe_text,
            relationship=maybe_text,
        ),
        "security_advisory": objects(
            ghsa_id=maybe_text, cve_id=maybe_text, summary=maybe_text, severity=maybe_text
        ),
        "security_vulnerability": objects(
            severity=maybe_text,
            vulnerable_version_range=maybe_text,
            first_patched_version=objects(identifier=maybe_text),
        ),
    },
)


@given(ALERTS)
def test_any_alert_flattens_and_renders(alert: dict[str, Any]) -> None:
    flat = MODULE.normalize_alert("o/r", alert, NOW)
    assert flat["severity"] in MODULE.RANK
    assert flat["age_days"] is None or flat["age_days"] >= 0
    assert all(isinstance(line, str) for line in MODULE.format_alert(flat))


@given(
    st.lists(
        st.tuples(st.sampled_from(["critical", "high", "medium", "low", ""]), st.integers(0, 99))
    )
)
def test_sort_keeps_every_alert_and_never_puts_a_lower_severity_first(
    pairs: list[tuple[str, int]],
) -> None:
    alerts = [
        MODULE.normalize_alert("o/r", {"number": n, "security_advisory": {"severity": s}}, NOW)
        for s, n in pairs
    ]
    ordered = MODULE.sort_alerts(alerts)
    assert len(ordered) == len(alerts)
    ranks = [MODULE.RANK[a["severity"]] for a in ordered]
    assert ranks == sorted(ranks)
