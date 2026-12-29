"""Tests for the check-pr skill's script.

Loads plugins/pr-flow/skills/check-pr/scripts/check_pr.py by path and exercises
the outcome classification, the failed-log digest, and the whole run with
``gh`` stubbed. No gh, git, or network.
"""

import importlib.util
import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "plugins/pr-flow/skills/check-pr/scripts/check_pr.py"

URL = "https://github.com/ryanspletzer/demo/pull/7"
JOB = "https://github.com/ryanspletzer/demo/actions/runs/11/job/22"
PR = {
    "number": 7,
    "title": "feat: thing",
    "url": URL,
    "state": "OPEN",
    "headRefName": "feat/thing",
    "baseRefName": "main",
}
STAMP = "2026-12-23T13:00:00.0000000Z"
LOG = "\n".join(
    [
        f"Lint\tRun ruff\t\ufeff{STAMP} ##[group]Run make lint",
        f"Lint\tRun ruff\t{STAMP} ##[endgroup]",
        f"Lint\tRun ruff\t{STAMP} \x1b[31ma.py:1:1: F401 unused import\x1b[0m",
        f"Lint\tRun ruff\t{STAMP} ##[error]Process completed with exit code 1.",
        f"Lint\tUNKNOWN STEP\t{STAMP} Cleaning up orphan processes",
    ]
)


@pytest.fixture(scope="module")
def cp() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_pr", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check(name: str, bucket: str, link: str = JOB) -> dict[str, str]:
    return {"name": name, "bucket": bucket, "link": link, "workflow": "CI"}


@pytest.mark.parametrize(
    ("buckets", "outcome"),
    [
        ([], "NO_CHECKS"),
        (["pass", "skipping"], "PASSING"),
        (["pass", "pending"], "PENDING"),
        (["pending", "fail"], "FAILING"),
        (["cancel"], "FAILING"),
    ],
)
def test_classify(cp: ModuleType, buckets: list[str], outcome: str) -> None:
    assert cp.classify([check(f"c{i}", b) for i, b in enumerate(buckets)]) == outcome


def test_job_ids(cp: ModuleType) -> None:
    assert cp.job_ids(JOB) == ("11", "22")
    assert cp.job_ids("https://example.com/status/1") is None
    assert cp.job_ids("") is None


def test_clean_line_strips_timestamp_bom_and_colour(cp: ModuleType) -> None:
    assert cp.clean_line(f"\ufeff{STAMP} \x1b[31mred\x1b[0m  ") == "red"
    assert cp.clean_line("no stamp") == "no stamp"


def test_log_digest_stops_at_the_last_error(cp: ModuleType) -> None:
    digest = cp.parse_failed_log(LOG, 30)
    assert digest["steps"] == ["Run ruff"]
    assert digest["errors"] == ["Process completed with exit code 1."]
    assert digest["tail"] == [
        "a.py:1:1: F401 unused import",
        "error: Process completed with exit code 1.",
    ]


def test_log_digest_honours_the_tail_length(cp: ModuleType) -> None:
    assert cp.parse_failed_log(LOG, 1)["tail"] == ["error: Process completed with exit code 1."]
    assert cp.parse_failed_log(LOG, 0)["tail"] == []


def test_log_without_an_error_line_shows_its_end(cp: ModuleType) -> None:
    digest = cp.parse_failed_log(f"Lint\tBuild\t{STAMP} one\nLint\tBuild\t{STAMP} two", 1)
    assert digest == {"steps": ["Build"], "errors": [], "tail": ["two"]}


def test_summarize_groups_by_bucket(cp: ModuleType) -> None:
    checks = [check("a", "pass"), check("b", "fail"), check("c", "pass")]
    assert cp.summarize(checks) == {"pass": ["a", "c"], "fail": ["b"]}


# --- The whole run, with gh stubbed ---------------------------------------


@pytest.fixture
def gh(cp: ModuleType, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Stub gh: answers come from a dict keyed by the first two arguments."""
    answers = {}
    calls = []

    def fake(args: list[str]) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        code, out, err = answers.get(tuple(args[:2]), (1, "", "unexpected gh call"))
        return subprocess.CompletedProcess(args, code, out, err)

    monkeypatch.setattr(cp.merge_pr, "run_gh", fake)
    monkeypatch.setattr(cp.merge_pr, "current_branch", lambda: "feat/thing")
    monkeypatch.setattr(cp.merge_pr, "default_branch", lambda: "main")
    answers["pr", "view"] = (0, json.dumps(PR), "")
    return {"answers": answers, "calls": calls}


def run(cp: ModuleType, *argv: str) -> dict[str, Any]:
    return cp.run(cp.parse_args(list(argv)))


def test_failing_run_reads_the_failed_log(cp: ModuleType, gh: dict[str, Any]) -> None:
    checks = [check("Lint", "fail"), check("Test", "pass"), check("Deploy", "fail", "https://x/y")]
    gh["answers"]["pr", "checks"] = (1, json.dumps(checks), "")
    gh["answers"]["run", "view"] = (0, LOG, "")
    result = run(cp)
    assert result["outcome"] == "FAILING"
    assert result["checks"] == {"fail": ["Lint", "Deploy"], "pass": ["Test"]}
    lint, deploy = result["failures"]
    assert lint["steps"] == ["Run ruff"]
    assert lint["errors"] == ["Process completed with exit code 1."]
    assert "not a GitHub Actions job" in deploy["note"]
    log_calls = [c for c in gh["calls"] if c[:2] == ["run", "view"]]
    assert log_calls == [
        ["run", "view", "11", "--repo", "ryanspletzer/demo", "--job", "22", "--log-failed"]
    ]
    report = cp.format_report(result)
    assert "fail: CI / Lint" in report
    assert "    failed step: Run ruff" in report
    assert "      a.py:1:1: F401 unused import" in report


def test_only_read_commands_are_run(cp: ModuleType, gh: dict[str, Any]) -> None:
    gh["answers"]["pr", "checks"] = (1, json.dumps([check("Lint", "fail")]), "")
    gh["answers"]["run", "view"] = (0, LOG, "")
    run(cp)
    assert {tuple(c[:2]) for c in gh["calls"]} == {
        ("pr", "view"),
        ("pr", "checks"),
        ("run", "view"),
    }


def test_an_unreadable_log_is_a_note_not_a_failure(cp: ModuleType, gh: dict[str, Any]) -> None:
    gh["answers"]["pr", "checks"] = (1, json.dumps([check("Lint", "fail")]), "")
    gh["answers"]["run", "view"] = (1, "", "run is still in progress")
    [failure] = run(cp)["failures"]
    assert "run is still in progress" in failure["note"]


def test_passing_and_pending(cp: ModuleType, gh: dict[str, Any]) -> None:
    gh["answers"]["pr", "checks"] = (0, json.dumps([check("Lint", "pass")]), "")
    assert run(cp)["outcome"] == "PASSING"
    gh["answers"]["pr", "checks"] = (8, json.dumps([check("Lint", "pending")]), "")
    result = run(cp)
    assert result["outcome"] == "PENDING"
    assert result["failures"] == []


def test_wait_watches_pending_checks_then_reads_again(
    cp: ModuleType, gh: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    gh["answers"]["pr", "checks"] = (8, json.dumps([check("Lint", "pending")]), "")

    def watch(url: str, timeout: int) -> int:
        gh["answers"]["pr", "checks"] = (0, json.dumps([check("Lint", "pass")]), "")
        return 5

    monkeypatch.setattr(cp.merge_pr, "watch_checks", watch)
    result = run(cp, "--wait")
    assert result["outcome"] == "PASSING"
    assert result["notes"] == ["waited 5s for checks: Lint"]


def test_no_checks(cp: ModuleType, gh: dict[str, Any]) -> None:
    gh["answers"]["pr", "checks"] = (1, "", "no checks reported on the 'feat/thing' branch")
    assert run(cp)["outcome"] == "NO_CHECKS"


def test_a_closed_pull_request_is_noted(cp: ModuleType, gh: dict[str, Any]) -> None:
    gh["answers"]["pr", "view"] = (0, json.dumps({**PR, "state": "MERGED"}), "")
    gh["answers"]["pr", "checks"] = (0, json.dumps([check("Lint", "pass")]), "")
    assert run(cp)["notes"] == ["the pull request is MERGED, not OPEN"]


@pytest.mark.parametrize(
    ("setup", "fragment"),
    [
        (lambda a, m, cp: m.setattr(cp.merge_pr, "current_branch", lambda: "main"), "default"),
        (lambda a, m, cp: a.update({("pr", "view"): (1, "", "no pull requests found")}), "no pull"),
        (lambda a, m, cp: a.update({("pr", "checks"): (1, "", "HTTP 502")}), "HTTP 502"),
    ],
)
def test_blocked(
    cp: ModuleType,
    gh: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    setup: Callable[
        [dict[tuple[str, ...], tuple[int, str, str]], pytest.MonkeyPatch, ModuleType], None
    ],
    fragment: str,
) -> None:
    setup(gh["answers"], monkeypatch, cp)
    result = run(cp)
    assert result["outcome"] == "BLOCKED"
    assert fragment in result["blockers"][0]
    assert "BLOCKED" in cp.format_report(result)
