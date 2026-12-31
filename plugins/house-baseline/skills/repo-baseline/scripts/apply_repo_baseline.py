#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Close the GitHub-settings gaps between one repo and the house baseline.

Reads the repo's current state with read-only ``gh api`` GETs, plans only the
``gh api`` calls needed to close the gaps, and prints them as copy-pasteable
commands. Without ``--apply`` that is all it does (a dry run). With
``--apply`` it runs the same calls, in order, stopping at the first failure.
Planning is a pure function (``plan``); the only function that can run a
mutating call is ``execute``, and the dry-run path never reaches it.

It shares its helpers (gh wrappers, assets, tier logic, exception terms) with
the sibling read-only checker ``check_repo_baseline.py``, so both agree on
what counts as drift and on recorded exceptions. It modifies or deletes an
existing ruleset only when asked: ``--fold-ruleset NAME`` moves that ruleset's
rules into protect-main and deletes the emptied duplicate, and
``--replace-checks`` sets protect-main's required status checks to the
``--check`` names.
It changes the pull request creation policy only when asked
(``--pull-requests``). Exactly one outcome is reported: IN_SYNC, WOULD_APPLY,
APPLIED, BLOCKED, or FAILED.
"""

from __future__ import annotations

import argparse
import json
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

# The sibling checker owns the shared helpers; importing it keeps both
# scripts' notion of drift and of recorded exceptions identical.
import check_repo_baseline as checker

EXIT_CODES = {"IN_SYNC": 0, "WOULD_APPLY": 0, "APPLIED": 0, "BLOCKED": 2, "FAILED": 1}
RULESET_NAME = "protect-main"
BODY_PLACEHOLDER = "@BODY@"
BODY_FILENAME = "protect-main.ruleset.json"
SECURITY_ASSET = "repo-security-public.json"
RULESET_ASSET = "protect-main.ruleset.json"
TAG_RULESET_ASSET = checker.TAG_RULESET_ASSET
PULL_REQUEST_POLICIES = {"all": "all", "collaborators-only": "collaborators_only"}
DEFAULT_CHECK = "CI Summary"
# The one path a DELETE may target: a single ruleset, named by --fold-ruleset.
RULESET_PATH_RE = re.compile(r"^repos/[^/]+/[^/]+/rulesets/\d+$")
OUT_OF_SCOPE = (
    "out of scope (run the checker): standard files, Dependabot config, labels, "
    "default branch name, description and topics. The pull request creation policy "
    "is changed only when --pull-requests is passed. No API sets grouped security "
    "updates, malware alerts, automatic dependency submission, Copilot Autofix, "
    "agentic autofix, scan for AI applications, or commit comments; "
    "see references/github-settings.md."
)


class StateError(Exception):
    """Reading the repo's state failed; the message is gh's stderr verbatim."""


@dataclass
class Call:
    """One planned ``gh api`` call.

    ``args`` are the arguments after ``gh``. When ``body`` is set, ``args``
    holds BODY_PLACEHOLDER where the ``--input`` path goes; ``materialize``
    writes the body to a file and substitutes the path.
    """

    args: list[str]
    purpose: str
    body: dict[str, Any] | None = None
    status: str = "planned"  # planned, ok, FAILED, not-attempted
    error: str | None = None
    # Set only by fold_calls, on the DELETE of a ruleset it has just folded.
    allow_delete: bool = False

    def command(self) -> str:
        """The copy-pasteable shell command."""
        return shlex.join(["gh", *self.args])

    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly form."""
        return {
            "command": self.command(),
            "purpose": self.purpose,
            "body": self.body,
            "status": self.status,
            "error": self.error,
        }


@dataclass
class Plan:
    """Result of planning: calls to run and notes to show."""

    calls: list[Call] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


# --- I/O wrappers (read side) --------------------------------------------


def read_state(owner: str, name: str) -> dict[str, Any]:
    """Read the repo's current state with GETs only; raise StateError on failure.

    Returns {"repo": object, "tier": str, "workflows": bool, "terms": [...],
    "vuln_alerts": bool|None, "security_updates": bool|None (private repos),
    "pvr": bool|None, "code_scanning": str|None, "ai_scan": dict|None,
    "workflow_perms": dict|None, "immutable_releases": bool|None (gated repos),
    "rulesets": {"available": bool, "protect_main": dict|None,
    "others": [names], "findings": [str], "tag_findings": [str]}|None}.
    The repo object is read first; callers check fork/archived before the rest.
    """
    try:
        repo = checker.gh_json(f"repos/{owner}/{name}")
    except checker.GhError as err:
        if err.status == 404:
            return {"repo": None}
        raise StateError(str(err)) from err
    return {"repo": repo}


def read_details(owner: str, repo: dict[str, Any]) -> dict[str, Any]:
    """Read everything the plan needs beyond the repo object."""
    name = repo["name"]
    try:
        workflows, wf_err = checker.has_workflows(owner, name)
        if wf_err:
            raise StateError(wf_err)
        is_public = is_public_repo(repo)
        state: dict[str, Any] = {
            "workflows": workflows,
            "tier": tier_for(repo, workflows),
            "terms": read_exception_terms(owner, name),
            "vuln_alerts": read_vuln_alerts(owner, name),
            "security_updates": None,
            "pvr": None,
            "code_scanning": None,
            "ai_scan": None,
            "workflow_perms": None,
            "immutable_releases": None,
            "rulesets": None,
        }
        if not is_public:
            fixes = checker.gh_json(f"repos/{owner}/{name}/automated-security-fixes")
            state["security_updates"] = (fixes or {}).get("enabled") is True
        if is_public:
            pvr = checker.gh_json(f"repos/{owner}/{name}/private-vulnerability-reporting")
            state["pvr"] = (pvr or {}).get("enabled") is True
            # The checker's finding, or None when CodeQL is on or does not apply.
            state["code_scanning"] = checker.code_scanning_finding(
                checker.read_code_scanning(owner, name),
                checker.read_workflow_text(owner, name) if workflows else "",
            )
            state["ai_scan"] = checker.read_ai_scan(owner, name)
        if state["tier"] == "gated":
            state["workflow_perms"] = checker.gh_json(
                f"repos/{owner}/{name}/actions/permissions/workflow"
            )
            releases = checker.gh_json(f"repos/{owner}/{name}/immutable-releases")
            state["immutable_releases"] = (releases or {}).get("enabled") is True
            state["rulesets"] = read_rulesets(owner, repo, not is_public)
    except checker.GhError as err:
        raise StateError(str(err)) from err
    return state


def read_vuln_alerts(owner: str, name: str) -> bool:
    """True when Dependabot alerts are on: the GET answers 204, or 404 when off."""
    try:
        checker.gh_get(f"repos/{owner}/{name}/vulnerability-alerts")
    except checker.GhError as err:
        if err.status == 404:
            return False
        raise
    return True


def read_exception_terms(owner: str, name: str) -> list[str]:
    """Backticked House-rule exception terms from the repo's AGENTS.md, if any."""
    try:
        text = checker.gh_get(f"repos/{owner}/{name}/contents/AGENTS.md", raw=True)
    except checker.GhError as err:
        if err.status == 404:
            return []
        raise
    return checker.exception_terms(text)


def read_rulesets(owner: str, repo: dict[str, Any], private: bool) -> dict[str, Any]:
    """Summarise the repo's rulesets for the plan.

    ``available`` is False for the private-repo 403 carve-out (GitHub Free).
    ``findings`` is the checker's own ruleset report, collected only when
    protect-main exists, so drift on it is judged exactly as the checker does.
    ``tag_findings`` is the checker's report on the release-tag ruleset.
    """
    name = repo["name"]
    branch = repo.get("default_branch") or "main"
    try:
        listing = checker.gh_json(f"repos/{owner}/{name}/rulesets") or []
    except checker.GhError as err:
        if private and err.status == 403:
            return {"available": False, "exists": False, "others": [], "findings": []}
        raise
    exists = False
    protect_main: dict[str, Any] | None = None
    others: list[str] = []
    other_details: dict[str, dict[str, Any]] = {}
    details: list[dict[str, Any]] = []
    for item in listing:
        detail = checker.gh_json(f"repos/{owner}/{name}/rulesets/{item['id']}")
        details.append(detail)
        if item.get("name") == RULESET_NAME:
            exists = True
            protect_main = detail
            continue
        if (
            detail.get("enforcement") == "active"
            and detail.get("target") == "branch"
            and checker.covers_branch(detail, branch)
        ):
            others.append(str(detail.get("name")))
            other_details[str(detail.get("name"))] = detail
    findings: list[str] = []
    if exists:
        template = checker.load_asset(RULESET_ASSET)
        findings = checker.check_rulesets(owner, name, branch, template, private=private)
    return {
        "available": True,
        "exists": exists,
        "others": others,
        "findings": findings,
        "tag_findings": checker.tag_ruleset_findings(
            details, checker.load_asset(TAG_RULESET_ASSET)
        ),
        "branch": branch,
        "protect_main": protect_main,
        "other_details": other_details,
    }


# --- Pure decisions --------------------------------------------------------


def is_public_repo(repo: dict[str, Any]) -> bool:
    """Public per the checker's rule."""
    return bool(repo.get("visibility") == "public" or not repo.get("private"))


def tier_for(repo: dict[str, Any], workflows: bool) -> str:
    """Gated = public or has workflows; light otherwise."""
    return "gated" if (is_public_repo(repo) or workflows) else "light"


def block_reason(repo: dict[str, Any] | None) -> str | None:
    """Why the baseline does not apply to this repo, or None when it does."""
    if repo is None:
        return "repo not found"
    if repo.get("fork"):
        return "repo is a fork; the baseline does not apply to forks"
    if repo.get("archived"):
        return "repo is archived; the baseline does not apply to archived repos"
    return None


def is_excepted(finding: str, terms: list[str]) -> bool:
    """The checker's own rule, so both scripts except the same findings."""
    return checker.is_excepted(finding, terms)


def settings_call(
    owner: str,
    name: str,
    repo: dict[str, Any],
    settings: dict[str, Any],
    terms: list[str],
    notes: list[str],
) -> Call | None:
    """One PATCH carrying only the differing, non-excepted settings."""
    fields: list[str] = []
    for key, want in settings.items():
        msgs = checker.check_settings(repo, {key: want})
        if not msgs:
            continue
        if is_excepted(msgs[0], terms):
            notes.append(f"skipped (excepted in AGENTS.md): {msgs[0]}")
            continue
        fields += ["-F", f"{key}={json.dumps(want)}"]
    if not fields:
        return None
    return Call(["api", "-X", "PATCH", f"repos/{owner}/{name}", *fields], "repo settings")


def pull_request_policy_call(
    owner: str, name: str, repo: dict[str, Any], choice: str | None
) -> Call | None:
    """PATCH the pull request creation policy when one was asked for and it differs.

    A missing key counts as "all", as the checker does. No choice means no call.
    """
    if choice is None:
        return None
    want = PULL_REQUEST_POLICIES[choice]
    if repo.get("pull_request_creation_policy", "all") == want:
        return None
    return Call(
        [
            "api",
            "-X",
            "PATCH",
            f"repos/{owner}/{name}",
            "-f",
            f"pull_request_creation_policy={want}",
        ],
        "pull request creation policy",
    )


def public_calls(
    owner: str,
    name: str,
    repo: dict[str, Any],
    state: dict[str, Any],
    security: dict[str, Any],
    terms: list[str],
    notes: list[str],
) -> list[Call]:
    """Calls for the public-only security features."""
    calls: list[Call] = []
    if state.get("vuln_alerts") is False:
        if is_excepted("Dependabot alerts disabled", terms):
            notes.append("skipped (excepted in AGENTS.md): Dependabot alerts disabled")
        else:
            calls.append(
                Call(
                    ["api", "-X", "PUT", f"repos/{owner}/{name}/vulnerability-alerts"],
                    "Dependabot alerts",
                )
            )

    want_all = security["security_and_analysis"]
    have_sa = repo.get("security_and_analysis")
    if have_sa is None:
        notes.append("security_and_analysis not visible on the repo object; not planning it")
    else:
        chosen: dict[str, Any] = {}
        for feature, want in want_all.items():
            have = (have_sa.get(feature) or {}).get("status")
            if have == want["status"]:
                continue
            finding = f"{feature} is {have!r}, expected {want['status']!r}"
            if is_excepted(finding, terms):
                notes.append(f"skipped (excepted in AGENTS.md): {finding}")
            else:
                chosen[feature] = want
        if chosen:
            path = f"repos/{owner}/{name}"
            if chosen == want_all:
                asset = str(checker.ASSETS_DIR / SECURITY_ASSET)
                calls.append(
                    Call(["api", "-X", "PATCH", path, "--input", asset], "security_and_analysis")
                )
            else:
                calls.append(
                    Call(
                        ["api", "-X", "PATCH", path, "--input", BODY_PLACEHOLDER],
                        "security_and_analysis",
                        body={"security_and_analysis": chosen},
                    )
                )

    if state.get("pvr") is False:
        if is_excepted("private vulnerability reporting disabled", terms):
            notes.append(
                "skipped (excepted in AGENTS.md): private vulnerability reporting disabled"
            )
        else:
            calls.append(
                Call(
                    ["api", "-X", "PUT", f"repos/{owner}/{name}/private-vulnerability-reporting"],
                    "private vulnerability reporting",
                )
            )

    finding = state.get("code_scanning")
    if finding:
        if is_excepted(finding, terms):
            notes.append(f"skipped (excepted in AGENTS.md): {finding}")
        else:
            path = f"repos/{owner}/{name}/code-scanning/default-setup"
            calls.append(
                Call(["api", "-X", "PATCH", path, "-f", "state=configured"], "CodeQL default setup")
            )

    want_scan = checker.load_asset(checker.AI_SCAN_ASSET)
    chosen_scan: dict[str, Any] = {}
    for key, finding in checker.ai_scan_findings(state.get("ai_scan"), want_scan).items():
        if is_excepted(finding, terms):
            notes.append(f"skipped (excepted in AGENTS.md): {finding}")
        else:
            chosen_scan[key] = want_scan[key]
    if chosen_scan:
        path = f"repos/{owner}/{name}/code-scanning/ai-scan"
        calls.append(
            Call(
                ["api", "-X", "PATCH", path, "--input", BODY_PLACEHOLDER],
                "AI Scan",
                body=chosen_scan,
            )
        )
    return calls


def private_calls(
    owner: str,
    name: str,
    state: dict[str, Any],
    terms: list[str],
    notes: list[str],
) -> list[Call]:
    """Calls for a private repo's Dependabot alerts and security updates.

    Alerts go first, because security updates depend on them.
    Turning alerts on also turns on the dependency graph.
    """
    calls: list[Call] = []
    wanted = (
        ("vuln_alerts", "Dependabot alerts", "vulnerability-alerts"),
        ("security_updates", "Dependabot security updates", "automated-security-fixes"),
    )
    for key, label, endpoint in wanted:
        if state.get(key) is not False:
            continue
        finding = f"{label} disabled"
        if is_excepted(finding, terms):
            notes.append(f"skipped (excepted in AGENTS.md): {finding}")
        else:
            calls.append(Call(["api", "-X", "PUT", f"repos/{owner}/{name}/{endpoint}"], label))
    return calls


def workflow_permissions_call(
    owner: str,
    name: str,
    perms: dict[str, Any],
    terms: list[str],
    notes: list[str],
) -> Call | None:
    """PUT the read-only token and no-PR-approval settings when either differs."""
    fields: list[str] = []
    have = perms.get("default_workflow_permissions")
    if have != "read":
        finding = f"default_workflow_permissions is {have!r}, expected 'read'"
        if is_excepted(finding, terms):
            notes.append(f"skipped (excepted in AGENTS.md): {finding}")
        else:
            fields += ["-f", "default_workflow_permissions=read"]
    approve = perms.get("can_approve_pull_request_reviews")
    if approve is not False:
        finding = f"can_approve_pull_request_reviews is {approve!r}, expected False"
        if is_excepted(finding, terms):
            notes.append(f"skipped (excepted in AGENTS.md): {finding}")
        else:
            fields += ["-F", "can_approve_pull_request_reviews=false"]
    if not fields:
        return None
    return Call(
        ["api", "-X", "PUT", f"repos/{owner}/{name}/actions/permissions/workflow", *fields],
        "Actions workflow permissions",
    )


def immutable_releases_call(
    owner: str,
    name: str,
    enabled: bool | None,
    terms: list[str],
    notes: list[str],
) -> Call | None:
    """PUT that turns immutable releases on, when they are off."""
    if enabled is not False:
        return None
    finding = checker.IMMUTABLE_RELEASES_OFF
    if is_excepted(finding, terms):
        notes.append(f"skipped (excepted in AGENTS.md): {finding}")
        return None
    return Call(
        ["api", "-X", "PUT", f"repos/{owner}/{name}/immutable-releases"], "immutable releases"
    )


def tag_ruleset_calls(
    owner: str,
    name: str,
    rulesets: dict[str, Any] | None,
    template: dict[str, Any],
    terms: list[str],
    notes: list[str],
) -> list[Call]:
    """Plan the release-tag ruleset's POST, or a note. Never changes an existing one.

    Where rulesets are unavailable, ruleset_calls has already said so.
    """
    if rulesets is None or not rulesets["available"]:
        return []
    tag_name = template["name"]
    live = [f for f in rulesets.get("tag_findings") or [] if not is_excepted(f, terms)]
    skipped = [f for f in rulesets.get("tag_findings") or [] if is_excepted(f, terms)]
    notes.extend(f"skipped (excepted in AGENTS.md): {f}" for f in skipped)
    if not live:
        return []
    if live != [f"no ruleset named {tag_name}"]:
        notes.append(
            f"{tag_name} exists but differs from the baseline; "
            "not changing it, change it by hand: " + "; ".join(live)
        )
        return []
    asset = str(checker.ASSETS_DIR / TAG_RULESET_ASSET)
    path = f"repos/{owner}/{name}/rulesets"
    return [Call(["api", "-X", "POST", path, "--input", asset], f"ruleset {tag_name}")]


def with_checks(template: dict[str, Any], checks: list[str]) -> dict[str, Any]:
    """Copy of the ruleset template whose required status checks are ``checks``."""
    body = json.loads(json.dumps(template))
    contexts = [{"context": c} for c in dict.fromkeys(checks)]
    for rule in body["rules"]:
        if rule["type"] == "required_status_checks":
            rule["parameters"]["required_status_checks"] = contexts
    return body


def ruleset_calls(
    owner: str,
    name: str,
    rulesets: dict[str, Any] | None,
    template: dict[str, Any],
    checks: list[str],
    terms: list[str],
    notes: list[str],
    fold: str | None = None,
    replace_checks: bool = False,
) -> list[Call]:
    """Plan the protect-main POST, or notes. Never modifies or deletes a ruleset."""
    if rulesets is None:
        return []
    if not rulesets["available"]:
        notes.append(
            "rulesets are not available on this plan (private repo); "
            "protect-main skipped until the repo goes public or the plan changes"
        )
        return []
    calls: list[Call] = []
    if rulesets["exists"]:
        drift = [f for f in rulesets["findings"] if not f.startswith(checker.NOTE_PREFIX)]
        live = [f for f in drift if not is_excepted(f, terms)]
        if live:
            notes.append(
                f"{RULESET_NAME} exists but differs from the baseline; "
                "not changing it, change it by hand: " + "; ".join(live)
            )
        if checks and not replace_checks:
            notes.append(
                f"--check ignored: {RULESET_NAME} already exists; "
                "pass --replace-checks to set its required status checks"
            )
    else:
        finding = f"no ruleset named {RULESET_NAME}"
        if is_excepted(finding, terms):
            notes.append(f"skipped (excepted in AGENTS.md): {finding}")
        else:
            path = f"repos/{owner}/{name}/rulesets"
            if checks:
                calls.append(
                    Call(
                        ["api", "-X", "POST", path, "--input", BODY_PLACEHOLDER],
                        "ruleset protect-main",
                        body=with_checks(template, checks),
                    )
                )
            else:
                asset = str(checker.ASSETS_DIR / RULESET_ASSET)
                calls.append(
                    Call(["api", "-X", "POST", path, "--input", asset], "ruleset protect-main")
                )
                notes.append(
                    f"the ruleset will require a status check named {DEFAULT_CHECK!r}; "
                    "pass --check CONTEXT (repeatable) to require the repo's real check names"
                )
    for other in rulesets["others"]:
        if other == fold:
            continue
        notes.append(
            f"ruleset {other!r} also covers the default branch; "
            f"fold it into {RULESET_NAME} with --fold-ruleset {shlex.quote(other)}"
        )
    return calls


def replace_checks_calls(
    owner: str,
    name: str,
    rulesets: dict[str, Any] | None,
    checks: list[str],
    notes: list[str],
) -> list[Call]:
    """Plan a PUT that sets protect-main's required status checks to ``checks``.

    Every other rule and setting is sent back as it is. Nothing is planned
    when the ruleset is missing, has no status check rule, or already
    requires exactly these checks.
    """
    prefix = "--replace-checks: "
    if not checks:
        notes.append(prefix + "needs at least one --check CONTEXT; nothing changed")
        return []
    target = (rulesets or {}).get("protect_main")
    if target is None:
        notes.append(prefix + f"{RULESET_NAME} does not exist; --check sets a new ruleset's checks")
        return []
    rules = [rule_shape(rule) for rule in target.get("rules") or []]
    status = next((r for r in rules if r["type"] == "required_status_checks"), None)
    if status is None:
        notes.append(prefix + f"{RULESET_NAME} has no required_status_checks rule; add it by hand")
        return []
    wanted = list(dict.fromkeys(checks))
    have = [c.get("context") for c in status["parameters"].get("required_status_checks") or []]
    if sorted(have) == sorted(wanted):
        return []
    status["parameters"] = {
        **status["parameters"],
        "required_status_checks": [{"context": c} for c in wanted],
    }
    body = {
        "name": target["name"],
        "target": target["target"],
        "enforcement": target["enforcement"],
        "conditions": target.get("conditions"),
        "bypass_actors": target.get("bypass_actors") or [],
        "rules": rules,
    }
    notes.append(prefix + "required checks were " + ", ".join(repr(c) for c in have))
    path = f"repos/{owner}/{name}/rulesets/{target['id']}"
    return [
        Call(
            ["api", "-X", "PUT", path, "--input", BODY_PLACEHOLDER],
            f"set {RULESET_NAME} required status checks",
            body=body,
        )
    ]


def rule_shape(rule: dict[str, Any]) -> dict[str, Any]:
    """A rule as the API takes it back: its type, and its parameters when it has any."""
    shape: dict[str, Any] = {"type": rule["type"]}
    if rule.get("parameters"):
        shape["parameters"] = rule["parameters"]
    return shape


def fold_blocker(other: dict[str, Any], target: dict[str, Any], branch: str) -> str | None:
    """Why folding ``other`` into ``target`` could loosen protection, or None.

    Deleting ``other`` is safe only when it protects nothing but the default
    branch and ``target`` is an active ruleset on that branch. A rule type both
    carry with different parameters has no mechanical merge.
    """
    ref = (other.get("conditions") or {}).get("ref_name") or {}
    if ref.get("exclude") or set(ref.get("include") or []) - {
        "~DEFAULT_BRANCH",
        f"refs/heads/{branch}",
    }:
        return "it covers more than the default branch"
    if target.get("enforcement") != "active" or target.get("target") != "branch":
        return f"{RULESET_NAME} is not an active branch ruleset"
    target_ref = (target.get("conditions") or {}).get("ref_name") or {}
    if "~DEFAULT_BRANCH" not in (target_ref.get("include") or []) or target_ref.get("exclude"):
        return f"{RULESET_NAME} does not target ~DEFAULT_BRANCH"
    have = {rule["type"]: rule_shape(rule) for rule in target.get("rules") or []}
    for rule in other.get("rules") or []:
        kept = have.get(rule["type"])
        if kept is not None and kept != rule_shape(rule):
            return f"both rulesets carry {rule['type']} with different parameters"
    return None


def fold_calls(
    owner: str,
    name: str,
    rulesets: dict[str, Any] | None,
    fold: str | None,
    notes: list[str],
) -> list[Call]:
    """Plan moving one other ruleset's rules into protect-main, then deleting it.

    The PUT comes first and only adds rule types protect-main lacks, so the
    branch is never less protected than before, whichever call fails.
    """
    if fold is None:
        return []
    prefix = f"--fold-ruleset {fold}: "
    if not rulesets or not rulesets.get("available"):
        notes.append(prefix + "rulesets are not available for this repo; nothing folded")
        return []
    other = (rulesets.get("other_details") or {}).get(fold)
    target = rulesets.get("protect_main")
    if other is None:
        notes.append(prefix + "no active branch ruleset of that name covers the default branch")
        return []
    if target is None:
        notes.append(prefix + f"{RULESET_NAME} does not exist yet; create it first, then fold")
        return []
    blocker = fold_blocker(other, target, rulesets.get("branch") or "main")
    if blocker:
        notes.append(prefix + f"not folded, {blocker}; change it by hand")
        return []

    base = f"repos/{owner}/{name}/rulesets"
    rules = [rule_shape(rule) for rule in target.get("rules") or []]
    present = {rule["type"] for rule in rules}
    added = [rule_shape(r) for r in other.get("rules") or [] if r["type"] not in present]
    calls: list[Call] = []
    if added:
        body = {
            "name": target["name"],
            "target": target["target"],
            "enforcement": target["enforcement"],
            "conditions": target.get("conditions"),
            "bypass_actors": target.get("bypass_actors") or [],
            "rules": rules + added,
        }
        moved = ", ".join(rule["type"] for rule in added)
        calls.append(
            Call(
                ["api", "-X", "PUT", f"{base}/{target['id']}", "--input", BODY_PLACEHOLDER],
                f"add {moved} to {RULESET_NAME}",
                body=body,
            )
        )
    else:
        notes.append(prefix + f"{RULESET_NAME} already carries every rule it has")
    calls.append(
        Call(
            ["api", "-X", "DELETE", f"{base}/{other['id']}"],
            f"delete ruleset {fold!r}, now a duplicate",
            allow_delete=True,
        )
    )
    return calls


def plan(
    owner: str,
    repo: dict[str, Any],
    state: dict[str, Any],
    assets: dict[str, dict[str, Any]],
    terms: list[str],
    checks: list[str],
    pull_requests: str | None = None,
    fold: str | None = None,
    replace_checks: bool = False,
) -> Plan:
    """Decide the calls needed to close the gaps; pure, no I/O.

    ``assets`` maps "settings", "security", "ruleset", and "tag_ruleset" to the
    loaded baseline JSON. ``state`` is read_details' result.
    """
    name = repo["name"]
    result = Plan()
    notes = result.notes
    tier = state["tier"]

    call = settings_call(owner, name, repo, assets["settings"], terms, notes)
    if call:
        result.calls.append(call)
    call = pull_request_policy_call(owner, name, repo, pull_requests)
    if call:
        result.calls.append(call)
    if is_public_repo(repo):
        result.calls += public_calls(owner, name, repo, state, assets["security"], terms, notes)
    else:
        result.calls += private_calls(owner, name, state, terms, notes)
    if tier == "gated":
        call = workflow_permissions_call(
            owner, name, state.get("workflow_perms") or {}, terms, notes
        )
        if call:
            result.calls.append(call)
        call = immutable_releases_call(owner, name, state.get("immutable_releases"), terms, notes)
        if call:
            result.calls.append(call)
        result.calls += ruleset_calls(
            owner,
            name,
            state.get("rulesets"),
            assets["ruleset"],
            checks,
            terms,
            notes,
            fold,
            replace_checks,
        )
        result.calls += tag_ruleset_calls(
            owner, name, state.get("rulesets"), assets["tag_ruleset"], terms, notes
        )
        if replace_checks:
            result.calls += replace_checks_calls(owner, name, state.get("rulesets"), checks, notes)
        result.calls += fold_calls(owner, name, state.get("rulesets"), fold, notes)
    else:
        if checks:
            notes.append("--check ignored: light-tier repos get no ruleset")
        if fold:
            notes.append("--fold-ruleset ignored: light-tier repos get no ruleset")
    return result


# --- Execution ------------------------------------------------------------


def materialize(calls: list[Call], directory: Path) -> None:
    """Write each call's body to a file under ``directory`` and fill in its path."""
    for i, call in enumerate(calls):
        if call.body is None:
            continue
        path = directory / (BODY_FILENAME if i == 0 else f"{i}-{BODY_FILENAME}")
        path.write_text(json.dumps(call.body, indent=2) + "\n")
        call.args = [str(path) if a == BODY_PLACEHOLDER else a for a in call.args]


def refuse_unsafe(call: Call) -> str | None:
    """Reason a call must never run, or None.

    Blocks non-api calls and every DELETE except the one fold_calls plans:
    a call it marked, aimed at a single ruleset.
    """
    if call.args[:1] != ["api"]:
        return "only `gh api` calls may run"
    for i, arg in enumerate(call.args):
        if arg.upper() == "DELETE" and call.args[i - 1] in ("-X", "--method"):
            if call.allow_delete and RULESET_PATH_RE.match(call.args[-1]):
                continue
            return "DELETE calls are never run, except the ruleset --fold-ruleset names"
    return None


def run_call(call: Call) -> subprocess.CompletedProcess[str]:
    """Run one planned call through gh."""
    return subprocess.run(["gh", *call.args], capture_output=True, text=True, check=False)


def execute(calls: list[Call]) -> bool:
    """Run the calls in order, stopping at the first failure.

    Sets each call's status (ok, FAILED, not-attempted) and returns True when
    all succeeded. This is the only function that runs a mutating call; the
    dry-run path never reaches it.
    """
    failed = False
    for call in calls:
        if failed:
            call.status = "not-attempted"
            continue
        unsafe = refuse_unsafe(call)
        if unsafe:
            call.status, call.error, failed = "FAILED", unsafe, True
            continue
        result = run_call(call)
        if result.returncode == 0:
            call.status = "ok"
        else:
            call.status, failed = "FAILED", True
            call.error = result.stderr.strip() or result.stdout.strip() or "gh failed"
    return not failed


# --- Orchestration ---------------------------------------------------------


def new_result(owner: str, name: str) -> dict[str, Any]:
    """Return an empty result record."""
    return {
        "repo": f"{owner}/{name}",
        "tier": None,
        "outcome": None,
        "calls": [],
        "notes": [],
        "blockers": [],
        "error": None,
        "out_of_scope": OUT_OF_SCOPE,
        "verify": None,
    }


def checker_command(name: str) -> str:
    """The command that confirms an applied baseline."""
    script = Path(__file__).resolve().parent / "check_repo_baseline.py"
    return f"uv run --script {script} --repo {name}"


def run(args: argparse.Namespace) -> dict[str, Any]:
    """Read state, plan, and (with --apply) execute; return the result record."""
    owner, name = args.owner, args.repo
    result = new_result(owner, name)
    assets = {
        "settings": checker.load_asset("repo-settings.json"),
        "security": checker.load_asset(SECURITY_ASSET),
        "ruleset": checker.load_asset(RULESET_ASSET),
        "tag_ruleset": checker.load_asset(TAG_RULESET_ASSET),
    }
    try:
        repo = read_state(owner, name)["repo"]
        reason = block_reason(repo)
        if reason:
            result["outcome"] = "BLOCKED"
            result["blockers"].append(reason)
            return result
        state = read_details(owner, repo)
    except StateError as exc:
        result["outcome"], result["error"] = "FAILED", str(exc)
        return result

    result["tier"] = state["tier"]
    planned = plan(
        owner,
        repo,
        state,
        assets,
        state["terms"],
        args.check or [],
        args.pull_requests,
        args.fold_ruleset,
        args.replace_checks,
    )
    result["notes"] = planned.notes
    result["calls"] = planned.calls
    if not planned.calls:
        result["outcome"] = "IN_SYNC"
        return result

    # A temp dir is needed only when a call carries a generated body. A dry run
    # leaves it in place so the printed command stays copy-pasteable.
    tmpdir: Path | None = None
    if any(call.body is not None for call in planned.calls):
        tmpdir = Path(tempfile.mkdtemp(prefix="repo-baseline-"))
        materialize(planned.calls, tmpdir)
    if not args.apply:
        result["outcome"] = "WOULD_APPLY"
        return result
    ok = execute(planned.calls)
    if tmpdir is not None:
        shutil.rmtree(tmpdir, ignore_errors=True)
    if ok:
        result["outcome"] = "APPLIED"
        result["verify"] = checker_command(name)
    else:
        result["outcome"] = "FAILED"
        failed = next(c for c in planned.calls if c.status == "FAILED")
        result["error"] = failed.error
    return result


# --- Reporting -------------------------------------------------------------


def format_report(result: dict[str, Any], applying: bool) -> str:
    """Render the human-readable report."""
    lines = [f"repo: {result['repo']}"]
    if result["tier"]:
        lines.append(f"tier: {result['tier']}")
    lines.append(f"outcome: {result['outcome']}")
    lines.extend(f"blocked: {reason}" for reason in result["blockers"])
    marks = {"ok": "ok", "FAILED": "FAILED", "not-attempted": "not attempted"}
    for call in result["calls"]:
        prefix = f"[{marks[call.status]}] " if applying and call.status in marks else ""
        lines.append(f"{prefix}{call.command()}")
        if call.body is not None:
            lines.append("  body:")
            lines += [f"    {ln}" for ln in json.dumps(call.body, indent=2).splitlines()]
    if result["error"]:
        lines.append("error (gh stderr, verbatim):")
        lines += [f"  {ln}" for ln in str(result["error"]).splitlines()]
    for note in result["notes"]:
        lines.append(f"note: {note}")
    if result["outcome"] == "WOULD_APPLY":
        lines.append("dry run: nothing was changed; re-run with --apply to run these commands.")
    if result["verify"]:
        lines.append(f"confirm with: {result['verify']}")
    lines.append(f"note: {result['out_of_scope']}")
    return "\n".join(lines)


def serializable(result: dict[str, Any]) -> dict[str, Any]:
    """Result record with calls turned into plain dicts."""
    return {**result, "calls": [c.to_dict() for c in result["calls"]]}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description="Plan (and optionally apply) the house baseline for one GitHub repo.",
        epilog="Exit codes: 0 IN_SYNC/WOULD_APPLY/APPLIED, 2 BLOCKED, 1 FAILED.",
    )
    parser.add_argument("--repo", required=True, metavar="NAME", help="Repo name (exactly one).")
    parser.add_argument(
        "--owner",
        default="ryanspletzer",
        help="GitHub owner of the repo (default: ryanspletzer).",
    )
    parser.add_argument(
        "--check",
        action="append",
        metavar="CONTEXT",
        help=(
            "Required status check name for a new protect-main ruleset; repeatable. "
            f"Replaces the template's {DEFAULT_CHECK!r}."
        ),
    )
    parser.add_argument(
        "--pull-requests",
        choices=sorted(PULL_REQUEST_POLICIES),
        help=(
            "Set who may open pull requests: all, or collaborators-only (closed and "
            "issues-only repos). Omitted: the policy is left alone."
        ),
    )
    parser.add_argument(
        "--replace-checks",
        action="store_true",
        help=(
            "With --check: set an existing protect-main's required status checks to "
            "exactly those names. Omitted: an existing ruleset's checks are left alone."
        ),
    )
    parser.add_argument(
        "--fold-ruleset",
        metavar="NAME",
        help=(
            "Fold another ruleset on the default branch into protect-main: add the rule "
            "types protect-main lacks, then delete the other ruleset. Omitted: no existing "
            "ruleset is changed or deleted."
        ),
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Run the planned gh api calls, in order, stopping at the first failure "
        "(default: dry run, print them only).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit one JSON object instead of a human-readable report.",
    )
    return parser.parse_args(argv)


def main() -> None:
    """Entry point: plan or apply the baseline for one repo and report."""
    args = parse_args()
    result = run(args)
    if args.json:
        print(json.dumps(serializable(result), indent=2))
    else:
        print(format_report(result, args.apply))
    sys.exit(EXIT_CODES[result["outcome"]])


if __name__ == "__main__":
    main()
