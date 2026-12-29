"""Tests for the Dependabot merge script's REST fallback.

Loads plugins/dep-hygiene/skills/merge-dependabot-prs/scripts/merge_dependabot_prs.py
by path and stubs gh. No network.
"""

import importlib.util
import json
import subprocess
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "plugins/dep-hygiene/skills/merge-dependabot-prs/scripts/merge_dependabot_prs.py"
REFUSAL = "HTTP 403: GitHub GraphQL is not available from Claude Code sessions; use the REST API"
URL = "https://github.com/ryanspletzer/dotfiles/pull/7"


@pytest.fixture(scope="module")
def merge() -> ModuleType:
    spec = importlib.util.spec_from_file_location("merge_dependabot_prs", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def stub(
    merge: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    pr_error: str,
    pull: dict[str, object] | None = None,
) -> list[list[str]]:
    calls = []

    def fake(args: list[str]) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        if args[0] == "pr":
            code = 1 if pr_error else 0
            out = json.dumps({"state": "MERGED", "mergeCommit": {"oid": "c" * 40}})
            return subprocess.CompletedProcess(args, code, out, pr_error)
        return subprocess.CompletedProcess(args, 0, json.dumps(pull or {}), "")

    monkeypatch.setattr(merge, "run_gh", fake)
    return calls


def test_merge_and_verify_use_gh_pr_when_graphql_works(
    merge: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = stub(merge, monkeypatch, "")
    assert merge.merge_pr(URL, "merge") == (True, "")
    assert merge.verify_merged(URL) == ("MERGED", "c" * 7)
    assert [c[0] for c in calls] == ["pr", "pr"]


def test_refused_merge_goes_over_rest(merge: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = stub(merge, monkeypatch, REFUSAL)
    assert merge.merge_pr(URL, "merge") == (True, "")
    assert calls[-1] == [
        *("api", "--method", "PUT", "repos/ryanspletzer/dotfiles/pulls/7/merge"),
        *("-f", "merge_method=merge"),
    ]


def test_refused_verify_reads_the_pull_over_rest(
    merge: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub(merge, monkeypatch, REFUSAL, {"merged": True, "merge_commit_sha": "b" * 40})
    assert merge.verify_merged(URL) == ("MERGED", "b" * 7)
    stub(merge, monkeypatch, REFUSAL, {"merged": False, "state": "open"})
    assert merge.verify_merged(URL) == ("OPEN", None)


def test_other_merge_errors_are_not_retried(
    merge: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = stub(merge, monkeypatch, "HTTP 405: not mergeable")
    assert merge.merge_pr(URL, "merge") == (False, "HTTP 405: not mergeable")
    assert len(calls) == 1
