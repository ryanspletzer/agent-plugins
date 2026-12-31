"""Pure-logic tests for the repo-baseline apply script.

Loads plugins/house-baseline/skills/repo-baseline/scripts/apply_repo_baseline.py by path and
exercises planning, ruleset substitution, exceptions, blocking, and the rule
that a dry run can never reach the mutating `execute`. No network.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any, Never

import pytest

if TYPE_CHECKING:
    from apply_repo_baseline import Call, Plan

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "plugins/house-baseline/skills/repo-baseline/scripts"
SCRIPT = SCRIPTS / "apply_repo_baseline.py"
OWNER = "ryanspletzer"


@pytest.fixture(scope="module")
def ab() -> ModuleType:
    sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location("apply_repo_baseline", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["apply_repo_baseline"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def assets(ab: ModuleType) -> dict[str, dict[str, Any]]:
    load = ab.checker.load_asset
    return {
        "settings": load("repo-settings.json"),
        "security": load("repo-security-public.json"),
        "ruleset": load("protect-main.ruleset.json"),
        "tag_ruleset": load("protect-release-tags.ruleset.json"),
    }


def make_repo(assets: dict[str, dict[str, Any]], **overrides: object) -> dict[str, Any]:
    repo = {
        "name": "demo",
        "private": False,
        "visibility": "public",
        "fork": False,
        "archived": False,
        "default_branch": "main",
        **assets["settings"],
        "security_and_analysis": {
            k: dict(v) for k, v in assets["security"]["security_and_analysis"].items()
        },
    }
    repo.update(overrides)
    return repo


def make_state(ab: ModuleType, repo: dict[str, Any], **overrides: object) -> dict[str, Any]:
    tier = ab.tier_for(repo, False)
    state = {
        "workflows": False,
        "tier": tier,
        "terms": [],
        "vuln_alerts": True if ab.is_public_repo(repo) else None,
        "pvr": True if ab.is_public_repo(repo) else None,
        "workflow_perms": (
            {"default_workflow_permissions": "read", "can_approve_pull_request_reviews": False}
            if tier == "gated"
            else None
        ),
        "rulesets": (
            {"available": True, "exists": True, "others": [], "findings": []}
            if tier == "gated"
            else None
        ),
    }
    state.update(overrides)
    return state


def do_plan(
    ab: ModuleType,
    assets: dict[str, dict[str, Any]],
    repo: dict[str, Any],
    state: dict[str, Any],
    checks: list[str] | None = None,
) -> Plan:
    return ab.plan(OWNER, repo, state, assets, state["terms"], checks or [])


def commands(plan: Plan) -> list[str]:
    return [c.command() for c in plan.calls]


def test_in_sync_plans_nothing(ab: ModuleType, assets: dict[str, dict[str, Any]]) -> None:
    repo = make_repo(assets)
    plan = do_plan(ab, assets, repo, make_state(ab, repo))
    assert plan.calls == []


def test_settings_patch_carries_only_differing_keys(
    ab: ModuleType, assets: dict[str, dict[str, Any]]
) -> None:
    repo = make_repo(assets, allow_squash_merge=True, has_wiki=True)
    plan = do_plan(ab, assets, repo, make_state(ab, repo))
    assert commands(plan) == [
        "gh api -X PATCH repos/ryanspletzer/demo -F allow_squash_merge=false -F has_wiki=false"
    ]


def test_light_tier_gets_settings_only(ab: ModuleType, assets: dict[str, dict[str, Any]]) -> None:
    repo = make_repo(assets, private=True, visibility="private", delete_branch_on_merge=False)
    state = make_state(ab, repo)
    assert state["tier"] == "light"
    plan = do_plan(ab, assets, repo, state)
    assert commands(plan) == [
        "gh api -X PATCH repos/ryanspletzer/demo -F delete_branch_on_merge=true"
    ]


def test_private_repo_gets_dependabot_alerts_then_security_updates(
    ab: ModuleType, assets: dict[str, dict[str, Any]]
) -> None:
    repo = make_repo(assets, private=True, visibility="private")
    state = make_state(ab, repo, vuln_alerts=False, security_updates=False)
    assert commands(do_plan(ab, assets, repo, state)) == [
        "gh api -X PUT repos/ryanspletzer/demo/vulnerability-alerts",
        "gh api -X PUT repos/ryanspletzer/demo/automated-security-fixes",
    ]


def test_private_repo_with_dependabot_on_plans_nothing(
    ab: ModuleType, assets: dict[str, dict[str, Any]]
) -> None:
    repo = make_repo(assets, private=True, visibility="private")
    state = make_state(ab, repo, vuln_alerts=True, security_updates=True)
    assert do_plan(ab, assets, repo, state).calls == []


def test_private_dependabot_exception_is_a_note(
    ab: ModuleType, assets: dict[str, dict[str, Any]]
) -> None:
    repo = make_repo(assets, private=True, visibility="private")
    state = make_state(
        ab,
        repo,
        vuln_alerts=True,
        security_updates=False,
        terms=["Dependabot security updates"],
    )
    plan = do_plan(ab, assets, repo, state)
    assert plan.calls == []
    assert plan.notes == ["skipped (excepted in AGENTS.md): Dependabot security updates disabled"]


def test_public_security_calls_only_when_off(
    ab: ModuleType, assets: dict[str, dict[str, Any]]
) -> None:
    repo = make_repo(assets)
    repo["security_and_analysis"]["secret_scanning"] = {"status": "disabled"}
    state = make_state(ab, repo, vuln_alerts=False, pvr=False)
    cmds = commands(do_plan(ab, assets, repo, state))
    assert "gh api -X PUT repos/ryanspletzer/demo/vulnerability-alerts" in cmds
    assert "gh api -X PUT repos/ryanspletzer/demo/private-vulnerability-reporting" in cmds
    assert len(cmds) == 3
    patch = next(
        c for c in do_plan(ab, assets, repo, state).calls if c.purpose.startswith("security")
    )
    # only one feature differs, so the body carries just that one
    assert patch.body == {"security_and_analysis": {"secret_scanning": {"status": "enabled"}}}


def test_codeql_default_setup_planned_from_the_checker_finding(
    ab: ModuleType, assets: dict[str, dict[str, Any]]
) -> None:
    repo = make_repo(assets)
    finding = "CodeQL default setup is not configured (languages: python)"
    state = make_state(ab, repo, code_scanning=finding)
    assert commands(do_plan(ab, assets, repo, state)) == [
        "gh api -X PATCH repos/ryanspletzer/demo/code-scanning/default-setup -f state=configured"
    ]
    excepted = make_state(ab, repo, code_scanning=finding, terms=["CodeQL"])
    result = do_plan(ab, assets, repo, excepted)
    assert result.calls == []
    assert result.notes == [f"skipped (excepted in AGENTS.md): {finding}"]


def test_ai_scan_patch_carries_only_the_switches_that_are_on(
    ab: ModuleType, assets: dict[str, dict[str, Any]]
) -> None:
    repo = make_repo(assets)
    scan = {
        "pr_scan": "enabled",
        "repository_scan": "disabled",
        "scheduled_repository_scan": "disabled",
    }
    plan = do_plan(ab, assets, repo, make_state(ab, repo, ai_scan=scan))
    assert [c.purpose for c in plan.calls] == ["AI Scan"]
    assert plan.calls[0].args[:4] == [
        "api",
        "-X",
        "PATCH",
        "repos/ryanspletzer/demo/code-scanning/ai-scan",
    ]
    assert plan.calls[0].body == {"pr_scan": "disabled"}
    excepted = do_plan(ab, assets, repo, make_state(ab, repo, ai_scan=scan, terms=["pr_scan"]))
    assert excepted.calls == []
    assert excepted.notes == [
        "skipped (excepted in AGENTS.md): AI Scan pr_scan is 'enabled', expected 'disabled'"
    ]


def test_ai_scan_off_or_unavailable_plans_nothing(
    ab: ModuleType, assets: dict[str, dict[str, Any]]
) -> None:
    repo = make_repo(assets)
    off = dict.fromkeys(("pr_scan", "repository_scan", "scheduled_repository_scan"), "disabled")
    assert do_plan(ab, assets, repo, make_state(ab, repo, ai_scan=off)).calls == []
    assert do_plan(ab, assets, repo, make_state(ab, repo, ai_scan=None)).calls == []


def test_all_security_features_off_uses_the_asset_file(
    ab: ModuleType, assets: dict[str, dict[str, Any]]
) -> None:
    repo = make_repo(assets)
    repo["security_and_analysis"] = {
        k: {"status": "disabled"} for k in repo["security_and_analysis"]
    }
    cmds = commands(do_plan(ab, assets, repo, make_state(ab, repo)))
    assert len(cmds) == 1
    assert "--input" in cmds[0]
    assert "repo-security-public.json" in cmds[0]


def test_workflow_permissions_put_when_differing(
    ab: ModuleType, assets: dict[str, dict[str, Any]]
) -> None:
    repo = make_repo(assets)
    perms = {"default_workflow_permissions": "write", "can_approve_pull_request_reviews": True}
    cmds = commands(do_plan(ab, assets, repo, make_state(ab, repo, workflow_perms=perms)))
    assert cmds == [
        "gh api -X PUT repos/ryanspletzer/demo/actions/permissions/workflow "
        "-f default_workflow_permissions=read -F can_approve_pull_request_reviews=false"
    ]


def test_private_gated_403_rulesets_notes_no_post(
    ab: ModuleType, assets: dict[str, dict[str, Any]]
) -> None:
    repo = make_repo(assets, private=True, visibility="private")
    rulesets = {"available": False, "exists": False, "others": [], "findings": []}
    perms = {"default_workflow_permissions": "read", "can_approve_pull_request_reviews": False}
    state = make_state(
        ab, repo, workflows=True, tier="gated", rulesets=rulesets, workflow_perms=perms
    )
    plan = do_plan(ab, assets, repo, state)
    assert plan.calls == []
    assert any("not available on this plan" in n for n in plan.notes)


def test_missing_protect_main_plans_post_with_note(
    ab: ModuleType, assets: dict[str, dict[str, Any]]
) -> None:
    repo = make_repo(assets)
    rulesets = {"available": True, "exists": False, "others": [], "findings": []}
    plan = do_plan(ab, assets, repo, make_state(ab, repo, rulesets=rulesets))
    assert len(plan.calls) == 1
    assert plan.calls[0].command().startswith("gh api -X POST repos/ryanspletzer/demo/rulesets")
    assert any("CI Summary" in n and "--check" in n for n in plan.notes)


def test_existing_different_protect_main_plans_nothing(
    ab: ModuleType, assets: dict[str, dict[str, Any]]
) -> None:
    repo = make_repo(assets)
    findings = ["no active ruleset enforces required_signatures"]
    rulesets = {"available": True, "exists": True, "others": [], "findings": findings}
    plan = do_plan(ab, assets, repo, make_state(ab, repo, rulesets=rulesets))
    assert plan.calls == []
    assert any("differs" in n and "by hand" in n for n in plan.notes)


def test_other_ruleset_gets_fold_note_never_deleted(
    ab: ModuleType, assets: dict[str, dict[str, Any]]
) -> None:
    repo = make_repo(assets)
    rulesets = {"available": True, "exists": True, "others": ["main"], "findings": []}
    plan = do_plan(ab, assets, repo, make_state(ab, repo, rulesets=rulesets))
    assert plan.calls == []
    assert any("fold it into protect-main with --fold-ruleset main" in n for n in plan.notes)


def test_check_substitution_in_ruleset_body(
    ab: ModuleType, assets: dict[str, dict[str, Any]], tmp_path: Path
) -> None:
    repo = make_repo(assets)
    rulesets = {"available": True, "exists": False, "others": [], "findings": []}
    state = make_state(ab, repo, rulesets=rulesets)
    plan = do_plan(ab, assets, repo, state, checks=["test", "lint", "test"])
    call = plan.calls[0]
    rule = next(r for r in call.body["rules"] if r["type"] == "required_status_checks")
    assert rule["parameters"]["required_status_checks"] == [
        {"context": "test"},
        {"context": "lint"},
    ]
    assert not any("CI Summary" in n for n in plan.notes)
    ab.materialize(plan.calls, tmp_path)
    written = json.loads((tmp_path / "protect-main.ruleset.json").read_text())
    assert written == call.body
    assert str(tmp_path / "protect-main.ruleset.json") in call.command()
    # the template asset itself is untouched
    assert assets["ruleset"]["rules"][-1]["parameters"]["required_status_checks"] == [
        {"context": "CI Summary"}
    ]


def test_exception_term_skips_change(ab: ModuleType, assets: dict[str, dict[str, Any]]) -> None:
    repo = make_repo(assets, allow_squash_merge=True, has_wiki=True)
    state = make_state(ab, repo, terms=["allow_squash_merge"])
    plan = do_plan(ab, assets, repo, state)
    assert commands(plan) == ["gh api -X PATCH repos/ryanspletzer/demo -F has_wiki=false"]
    assert any("excepted" in n and "allow_squash_merge" in n for n in plan.notes)


def test_exception_term_skips_missing_ruleset(
    ab: ModuleType, assets: dict[str, dict[str, Any]]
) -> None:
    repo = make_repo(assets)
    rulesets = {"available": True, "exists": False, "others": [], "findings": []}
    state = make_state(ab, repo, rulesets=rulesets, terms=["protect-main"])
    plan = do_plan(ab, assets, repo, state)
    assert plan.calls == []
    assert any("excepted" in n for n in plan.notes)


@pytest.mark.parametrize(("fork", "archived"), [(True, False), (False, True)])
def test_fork_or_archived_is_blocked(
    ab: ModuleType, assets: dict[str, dict[str, Any]], fork: bool, archived: bool
) -> None:
    assert ab.block_reason(make_repo(assets, fork=fork, archived=archived))
    assert ab.block_reason(None) == "repo not found"
    assert ab.block_reason(make_repo(assets)) is None


def test_no_planned_command_contains_delete(
    ab: ModuleType, assets: dict[str, dict[str, Any]]
) -> None:
    repo = make_repo(
        assets, allow_squash_merge=True, allow_rebase_merge=True, delete_branch_on_merge=False
    )
    repo["security_and_analysis"] = {}
    rulesets = {"available": True, "exists": False, "others": ["main"], "findings": []}
    state = make_state(
        ab,
        repo,
        vuln_alerts=False,
        pvr=False,
        rulesets=rulesets,
        workflow_perms={"default_workflow_permissions": "write"},
    )
    plan = do_plan(ab, assets, repo, state, checks=["ci"])
    assert plan.calls
    assert all("DELETE" not in a for c in plan.calls for a in c.args)
    assert all(ab.refuse_unsafe(c) is None for c in plan.calls)


def test_refuse_unsafe_blocks_delete(ab: ModuleType) -> None:
    assert ab.refuse_unsafe(ab.Call(["api", "-X", "DELETE", "repos/o/r/rulesets/1"], "x"))
    assert ab.refuse_unsafe(ab.Call(["repo", "delete", "o/r"], "x"))


def test_execute_stops_at_first_failure(ab: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = [ab.Call(["api", f"p{i}"], "x") for i in range(3)]

    class Done:
        def __init__(self, rc: int, err: str = "") -> None:
            self.returncode, self.stderr, self.stdout = rc, err, ""

    seen = []

    def fake(call: Call) -> Done:
        seen.append(call.args)
        return Done(1, "HTTP 422 nope") if call.args[1] == "p1" else Done(0)

    monkeypatch.setattr(ab, "run_call", fake)
    assert ab.execute(calls) is False
    assert [c.status for c in calls] == ["ok", "FAILED", "not-attempted"]
    assert calls[1].error == "HTTP 422 nope"
    assert len(seen) == 2


def run_with(
    ab: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    repo: dict[str, Any],
    state: dict[str, Any],
    apply: bool,
    executor: Callable[[list[Call]], bool],
) -> dict[str, Any]:
    monkeypatch.setattr(ab, "read_state", lambda owner, name: {"repo": repo})
    monkeypatch.setattr(ab, "read_details", lambda owner, r: state)
    monkeypatch.setattr(ab, "execute", executor)
    args = argparse.Namespace(
        repo="demo",
        owner=OWNER,
        check=None,
        pull_requests=None,
        fold_ruleset=None,
        replace_checks=False,
        apply=apply,
        json=False,
    )
    return ab.run(args)


def test_dry_run_never_reaches_execute(
    ab: ModuleType, assets: dict[str, dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(assets, has_wiki=True)

    def boom(calls: list[Call]) -> Never:
        raise AssertionError("execute reached on a dry run")

    result = run_with(ab, monkeypatch, repo, make_state(ab, repo), False, boom)
    assert result["outcome"] == "WOULD_APPLY"
    assert result["calls"][0].status == "planned"


def test_apply_runs_execute_and_points_at_checker(
    ab: ModuleType, assets: dict[str, dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(assets, has_wiki=True)

    def ok(calls: list[Call]) -> bool:
        for c in calls:
            c.status = "ok"
        return True

    result = run_with(ab, monkeypatch, repo, make_state(ab, repo), True, ok)
    assert result["outcome"] == "APPLIED"
    assert "check_repo_baseline.py --repo demo" in result["verify"]


def test_in_sync_and_blocked_outcomes(
    ab: ModuleType, assets: dict[str, dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(assets)
    result = run_with(ab, monkeypatch, repo, make_state(ab, repo), True, lambda c: True)
    assert result["outcome"] == "IN_SYNC"
    forked = make_repo(assets, fork=True)
    result = run_with(ab, monkeypatch, forked, make_state(ab, forked), True, lambda c: True)
    assert result["outcome"] == "BLOCKED"
    assert ab.EXIT_CODES["BLOCKED"] == 2
    assert ab.EXIT_CODES["FAILED"] == 1


PR_PATCH = (
    "gh api -X PATCH repos/ryanspletzer/demo -f pull_request_creation_policy=collaborators_only"
)


def pr_plan(
    ab: ModuleType, assets: dict[str, dict[str, Any]], choice: str | None, **repo_overrides: object
) -> Plan:
    repo = make_repo(assets, **repo_overrides)
    state = make_state(ab, repo)
    return ab.plan(OWNER, repo, state, assets, state["terms"], [], choice)


def test_pull_requests_omitted_plans_nothing(
    ab: ModuleType, assets: dict[str, dict[str, Any]]
) -> None:
    assert pr_plan(ab, assets, None, pull_request_creation_policy="all").calls == []


@pytest.mark.parametrize("overrides", [{"pull_request_creation_policy": "all"}, {}])
def test_pull_requests_collaborators_only_when_all_or_missing(
    ab: ModuleType, assets: dict[str, dict[str, Any]], overrides: dict[str, str]
) -> None:
    plan = pr_plan(ab, assets, "collaborators-only", **overrides)
    assert commands(plan) == [PR_PATCH]
    assert plan.calls[0].purpose == "pull request creation policy"


def test_pull_requests_already_collaborators_only_is_in_sync(
    ab: ModuleType, assets: dict[str, dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(assets, pull_request_creation_policy="collaborators_only")
    state = make_state(ab, repo)
    assert ab.plan(OWNER, repo, state, assets, [], [], "collaborators-only").calls == []
    monkeypatch.setattr(ab, "read_state", lambda owner, name: {"repo": repo})
    monkeypatch.setattr(ab, "read_details", lambda owner, r: state)
    args = argparse.Namespace(
        repo="demo",
        owner=OWNER,
        check=None,
        pull_requests="collaborators-only",
        fold_ruleset=None,
        replace_checks=False,
        apply=False,
        json=False,
    )
    assert ab.run(args)["outcome"] == "IN_SYNC"


def test_pull_requests_all_when_collaborators_only(
    ab: ModuleType, assets: dict[str, dict[str, Any]]
) -> None:
    plan = pr_plan(ab, assets, "all", pull_request_creation_policy="collaborators_only")
    assert commands(plan) == [
        "gh api -X PATCH repos/ryanspletzer/demo -f pull_request_creation_policy=all"
    ]


def test_pull_requests_patch_is_separate_from_settings_patch(
    ab: ModuleType, assets: dict[str, dict[str, Any]]
) -> None:
    plan = pr_plan(ab, assets, "collaborators-only", has_wiki=True)
    assert commands(plan) == [
        "gh api -X PATCH repos/ryanspletzer/demo -F has_wiki=false",
        PR_PATCH,
    ]


# --- --fold-ruleset ----------------------------------------------------------

DEFAULT_REF = {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}}


def ruleset(ruleset_id: int, name: str, rules: list[dict[str, Any]], **overrides: object) -> Any:
    detail = {
        "id": ruleset_id,
        "name": name,
        "target": "branch",
        "enforcement": "active",
        "conditions": DEFAULT_REF,
        "bypass_actors": [],
        "rules": rules,
        "updated_at": "2026-07-15T21:28:40Z",
    }
    detail.update(overrides)
    return detail


def fold_state(other: dict[str, Any], target: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "available": True,
        "exists": target is not None,
        "others": [other["name"]],
        "findings": [],
        "branch": "main",
        "protect_main": target,
        "other_details": {other["name"]: other},
    }


PULL_REQUEST = {"type": "pull_request", "parameters": {"allowed_merge_methods": ["merge"]}}
OLD_MAIN = [{"type": "deletion"}, {"type": "non_fast_forward"}, {"type": "required_signatures"}]


def test_fold_adds_missing_rule_types_then_deletes(ab: ModuleType) -> None:
    target = ruleset(2, "protect-main", [{"type": "deletion"}, PULL_REQUEST])
    notes: list[str] = []
    calls = ab.fold_calls(
        OWNER, "demo", fold_state(ruleset(1, "main", OLD_MAIN), target), "main", notes
    )
    assert [c.args[:4] for c in calls] == [
        ["api", "-X", "PUT", "repos/ryanspletzer/demo/rulesets/2"],
        ["api", "-X", "DELETE", "repos/ryanspletzer/demo/rulesets/1"],
    ]
    put = calls[0]
    assert put.body is not None
    assert [r["type"] for r in put.body["rules"]] == [
        "deletion",
        "pull_request",
        "non_fast_forward",
        "required_signatures",
    ]
    assert put.body["rules"][1] == PULL_REQUEST
    assert set(put.body) == {
        "name",
        "target",
        "enforcement",
        "conditions",
        "bypass_actors",
        "rules",
    }
    assert not put.allow_delete
    assert calls[1].allow_delete
    assert notes == []


def test_fold_of_a_pure_duplicate_only_deletes(ab: ModuleType) -> None:
    target = ruleset(2, "protect-main", [*OLD_MAIN, PULL_REQUEST])
    notes: list[str] = []
    calls = ab.fold_calls(
        OWNER, "demo", fold_state(ruleset(1, "main", OLD_MAIN), target), "main", notes
    )
    assert [c.args[2] for c in calls] == ["DELETE"]
    assert any("already carries every rule" in n for n in notes)


@pytest.mark.parametrize(
    ("other", "target", "reason"),
    [
        (
            ruleset(
                1, "main", OLD_MAIN, conditions={"ref_name": {"include": ["~ALL"], "exclude": []}}
            ),
            ruleset(2, "protect-main", [PULL_REQUEST]),
            "covers more than the default branch",
        ),
        (
            ruleset(1, "main", OLD_MAIN),
            ruleset(2, "protect-main", [PULL_REQUEST], enforcement="disabled"),
            "not an active branch ruleset",
        ),
        (
            ruleset(
                1,
                "main",
                [{"type": "pull_request", "parameters": {"allowed_merge_methods": ["squash"]}}],
            ),
            ruleset(2, "protect-main", [PULL_REQUEST]),
            "pull_request with different parameters",
        ),
    ],
)
def test_fold_that_could_loosen_protection_plans_nothing(
    ab: ModuleType, other: dict[str, Any], target: dict[str, Any], reason: str
) -> None:
    notes: list[str] = []
    assert ab.fold_calls(OWNER, "demo", fold_state(other, target), "main", notes) == []
    assert any(reason in n and "by hand" in n for n in notes)


def test_fold_needs_a_named_ruleset_and_protect_main(ab: ModuleType) -> None:
    other = ruleset(1, "main", OLD_MAIN)
    notes: list[str] = []
    state = fold_state(other, ruleset(2, "protect-main", [PULL_REQUEST]))
    assert ab.fold_calls(OWNER, "demo", state, "legacy", notes) == []
    assert ab.fold_calls(OWNER, "demo", fold_state(other, None), "main", notes) == []
    assert ab.fold_calls(OWNER, "demo", state, None, notes) == []
    assert len(notes) == 2


def test_delete_runs_only_for_a_marked_ruleset_call(ab: ModuleType) -> None:
    path = "repos/ryanspletzer/demo/rulesets/1"
    assert ab.refuse_unsafe(ab.Call(["api", "-X", "DELETE", path], "x", allow_delete=True)) is None
    assert ab.refuse_unsafe(ab.Call(["api", "-X", "DELETE", path], "x"))
    for other in ("repos/ryanspletzer/demo", "repos/ryanspletzer/demo/rulesets"):
        assert ab.refuse_unsafe(ab.Call(["api", "-X", "DELETE", other], "x", allow_delete=True))


def test_plan_without_fold_never_deletes_and_points_at_the_option(
    ab: ModuleType, assets: dict[str, dict[str, Any]]
) -> None:
    repo = make_repo(assets)
    target = ruleset(2, "protect-main", [PULL_REQUEST])
    rulesets = fold_state(ruleset(1, "main", OLD_MAIN), target)
    state = make_state(ab, repo, rulesets=rulesets)
    plain = do_plan(ab, assets, repo, state)
    assert plain.calls == []
    assert any("--fold-ruleset main" in n for n in plain.notes)
    folded = ab.plan(OWNER, repo, state, assets, [], [], None, "main")
    assert [c.args[2] for c in folded.calls] == ["PUT", "DELETE"]
    assert not any("fold it into" in n for n in folded.notes)


# --- --replace-checks --------------------------------------------------------


def status_rule(*contexts: str) -> dict[str, Any]:
    return {
        "type": "required_status_checks",
        "parameters": {
            "strict_required_status_checks_policy": False,
            "required_status_checks": [{"context": c, "integration_id": 15368} for c in contexts],
        },
    }


def test_replace_checks_puts_only_the_new_names(ab: ModuleType) -> None:
    target = ruleset(2, "protect-main", [*OLD_MAIN, PULL_REQUEST, status_rule("build", "analyze")])
    notes: list[str] = []
    rulesets = {"protect_main": target}
    calls = ab.replace_checks_calls(OWNER, "demo", rulesets, ["CI Summary", "analyze"], notes)
    assert [c.args[:4] for c in calls] == [
        ["api", "-X", "PUT", "repos/ryanspletzer/demo/rulesets/2"]
    ]
    body = calls[0].body
    assert body is not None
    assert [r["type"] for r in body["rules"]] == [r["type"] for r in target["rules"]]
    status = body["rules"][-1]["parameters"]
    assert status["required_status_checks"] == [{"context": "CI Summary"}, {"context": "analyze"}]
    assert status["strict_required_status_checks_policy"] is False
    assert any("were 'build', 'analyze'" in n for n in notes)
    # the planning input is left as it was read
    assert target["rules"][-1] == status_rule("build", "analyze")


def test_replace_checks_with_the_same_names_plans_nothing(ab: ModuleType) -> None:
    target = ruleset(2, "protect-main", [status_rule("analyze", "CI Summary")])
    notes: list[str] = []
    rulesets = {"protect_main": target}
    assert ab.replace_checks_calls(OWNER, "demo", rulesets, ["CI Summary", "analyze"], notes) == []
    assert notes == []


@pytest.mark.parametrize(
    ("rulesets", "checks", "reason"),
    [
        (
            {"protect_main": ruleset(2, "protect-main", [status_rule("a")])},
            [],
            "needs at least one",
        ),
        ({"protect_main": None}, ["CI Summary"], "does not exist"),
        (None, ["CI Summary"], "does not exist"),
        ({"protect_main": ruleset(2, "protect-main", OLD_MAIN)}, ["CI Summary"], "by hand"),
    ],
)
def test_replace_checks_that_cannot_apply_says_why(
    ab: ModuleType, rulesets: dict[str, Any] | None, checks: list[str], reason: str
) -> None:
    notes: list[str] = []
    assert ab.replace_checks_calls(OWNER, "demo", rulesets, checks, notes) == []
    assert any(reason in n for n in notes)


def test_check_without_replace_leaves_an_existing_ruleset_alone(
    ab: ModuleType, assets: dict[str, dict[str, Any]]
) -> None:
    repo = make_repo(assets)
    target = ruleset(2, "protect-main", [status_rule("build")])
    rulesets = {
        **fold_state(ruleset(1, "main", OLD_MAIN), target),
        "others": [],
        "other_details": {},
    }
    state = make_state(ab, repo, rulesets=rulesets)
    plain = do_plan(ab, assets, repo, state, checks=["CI Summary"])
    assert plain.calls == []
    assert any("pass --replace-checks" in n for n in plain.notes)
    replaced = ab.plan(OWNER, repo, state, assets, [], ["CI Summary"], None, None, True)
    assert [c.args[2] for c in replaced.calls] == ["PUT"]


def test_immutable_releases_off_plans_a_put(
    ab: ModuleType, assets: dict[str, dict[str, Any]]
) -> None:
    repo = make_repo(assets)
    plan = do_plan(ab, assets, repo, make_state(ab, repo, immutable_releases=False))
    assert commands(plan) == ["gh api -X PUT repos/ryanspletzer/demo/immutable-releases"]


def test_immutable_releases_on_or_unread_plans_nothing(
    ab: ModuleType, assets: dict[str, dict[str, Any]]
) -> None:
    repo = make_repo(assets)
    for value in (True, None):
        plan = do_plan(ab, assets, repo, make_state(ab, repo, immutable_releases=value))
        assert plan.calls == []


def test_immutable_releases_exception_is_a_note(
    ab: ModuleType, assets: dict[str, dict[str, Any]]
) -> None:
    repo = make_repo(assets)
    state = make_state(ab, repo, immutable_releases=False, terms=["immutable releases"])
    plan = do_plan(ab, assets, repo, state)
    assert plan.calls == []
    assert any("immutable releases disabled" in n for n in plan.notes)


def test_light_tier_gets_no_release_protection(
    ab: ModuleType, assets: dict[str, dict[str, Any]]
) -> None:
    repo = make_repo(assets, private=True, visibility="private")
    state = make_state(ab, repo, vuln_alerts=True, security_updates=True, immutable_releases=False)
    assert do_plan(ab, assets, repo, state).calls == []


def tag_rulesets(*tag_findings: str, available: bool = True) -> dict[str, Any]:
    return {
        "available": available,
        "exists": True,
        "others": [],
        "findings": [],
        "tag_findings": list(tag_findings),
    }


def test_missing_tag_ruleset_plans_post_of_the_asset(
    ab: ModuleType, assets: dict[str, dict[str, Any]]
) -> None:
    repo = make_repo(assets)
    rulesets = tag_rulesets("no ruleset named protect-release-tags")
    plan = do_plan(ab, assets, repo, make_state(ab, repo, rulesets=rulesets))
    assert len(plan.calls) == 1
    command = plan.calls[0].command()
    assert command.startswith("gh api -X POST repos/ryanspletzer/demo/rulesets --input ")
    assert command.endswith("assets/protect-release-tags.ruleset.json")


def test_existing_different_tag_ruleset_plans_nothing(
    ab: ModuleType, assets: dict[str, dict[str, Any]]
) -> None:
    repo = make_repo(assets)
    rulesets = tag_rulesets("ruleset protect-release-tags does not enforce update")
    plan = do_plan(ab, assets, repo, make_state(ab, repo, rulesets=rulesets))
    assert plan.calls == []
    assert any("protect-release-tags exists but differs" in n for n in plan.notes)


def test_tag_ruleset_exception_is_a_note(ab: ModuleType, assets: dict[str, dict[str, Any]]) -> None:
    repo = make_repo(assets)
    rulesets = tag_rulesets("no ruleset named protect-release-tags")
    state = make_state(ab, repo, rulesets=rulesets, terms=["protect-release-tags"])
    plan = do_plan(ab, assets, repo, state)
    assert plan.calls == []
    assert any(n.startswith("skipped (excepted in AGENTS.md)") for n in plan.notes)


def test_tag_ruleset_is_not_planned_where_rulesets_are_unavailable(
    ab: ModuleType, assets: dict[str, dict[str, Any]]
) -> None:
    repo = make_repo(assets)
    rulesets = tag_rulesets("no ruleset named protect-release-tags", available=False)
    plan = do_plan(ab, assets, repo, make_state(ab, repo, rulesets=rulesets))
    assert plan.calls == []
