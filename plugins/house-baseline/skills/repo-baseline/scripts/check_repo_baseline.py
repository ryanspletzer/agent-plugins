#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Report drift of GitHub repos from the house baseline.

Loads the baseline from `../assets/` (`repo-settings.json`,
`repo-security-public.json`, `repo-ai-scan.json`, `protect-main.ruleset.json`,
`protect-release-tags.ruleset.json`), lists the owner's
non-fork, non-archived repos via `gh api`, and prints one finding per
deviation. This script is strictly read-only: it only issues `gh api` GET
requests (no -X/--method, no -f/-F fields) and never edits anything.

Usage:
  check_repo_baseline.py [--owner NAME] [--repo NAME ...] [--since-days N]

  --owner       GitHub owner (default: `gh api user --jq .login`).
  --repo        Restrict to this repo name. Repeatable.
  --since-days  Skip repos whose pushed_at is older than N days
                (default: 365). The report names the repos it skipped.

Tiers:
  gated  public repo, or any file under .github/workflows
  light  everything else (only the all-tier checks apply)

Notes (printed as `note: ...`, never counted as drift):
  - a finding excepted under `## House-rule exceptions` in the repo's
    AGENTS.md (matched on the backticked terms in that section)
  - rulesets unavailable on the account's plan (private repo, GitHub Free)
  - an empty repo (no files on the default branch)

Some settings have no API and are never checked; the last line of the report
names them, and `references/github-settings.md` says what each should be.

Exit codes: 0 no drift, 1 drift found, 2 usage or gh errors.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"

REQUIRED_ROOT_FILES = [
    "README.md",
    "AGENTS.md",
    ".gitignore",
    ".editorconfig",
    ".gitattributes",
    ".gitmessage",
    ".markdownlint.yaml",
    ".pre-commit-config.yaml",
    ".vscode/extensions.json",
]
FORBIDDEN_ROOT_FILES = ["CLAUDE.md"]
CLOSE_WORKFLOW_ASSET = "close-outside-contributions.yml"
CLOSE_WORKFLOW_PATH = f".github/workflows/{CLOSE_WORKFLOW_ASSET}"
WORKFLOWS_DIR = ".github/workflows/"
# The checks every gated repo's CI runs, whatever its language.
CI_TOOLS = ["markdownlint-cli2", "actionlint", "zizmor", "betterleaks", "typos"]
# Root files a workflow may hand the real command to.
CI_COMMAND_FILES = ["Makefile", "package.json"]
# Config each tool needs, with the other names the tool also reads.
CI_CONFIG_FILES = {
    ".github/zizmor.yml": ["zizmor.yml"],
    ".typos.toml": ["typos.toml", "_typos.toml"],
}
# Settings GitHub exposes through no API, so no check here can cover them.
UNCHECKED = (
    "Not checked (no API; see references/github-settings.md): "
    "grouped security updates, malware alerts, automatic dependency submission, "
    "Copilot Autofix, agentic autofix, scan for AI applications, "
    "commit comments, and the account's defaults for new repositories."
)
CODEQL_ACTION = "github/codeql-action"
# The AI Scan switches a public repo carries, as the ai-scan endpoint names them.
AI_SCAN_ASSET = "repo-ai-scan.json"
# zizmor audits workflows, so CodeQL's `actions` language alone asks for nothing.
CODEQL_SKIPPED_LANGUAGES = {"actions"}
# The workflow a repo publishes from, under either extension.
RELEASE_WORKFLOWS = [f"{WORKFLOWS_DIR}release.yml", f"{WORKFLOWS_DIR}release.yaml"]
CHANGELOG = "CHANGELOG.md"
# The account's community health repo; its README is not about code.
HEALTH_REPO = ".github"
TAG_RULESET_ASSET = "protect-release-tags.ruleset.json"
IMMUTABLE_RELEASES_OFF = "immutable releases disabled"

HTTP_STATUS_RE = re.compile(r"HTTP (\d{3})")
NOTE_PREFIX = "note: "
EMPTY_TREE_SHA = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
EXCEPTIONS_HEADING_RE = re.compile(r"^##\s+House-rule exceptions\s*$", re.IGNORECASE | re.MULTILINE)
BACKTICK_RE = re.compile(r"`([^`\n]+)`")


class GhError(Exception):
    """A gh call failed; `status` is the HTTP status when known."""

    def __init__(self, status: int | None, message: str) -> None:
        super().__init__(message)
        self.status = status


# --- gh invocation -------------------------------------------------------


def run_gh(args: list[str]) -> str:
    """Run `gh` with args and return stdout; raise GhError on failure."""
    try:
        result = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
    except FileNotFoundError:
        print("error: `gh` CLI not found on PATH", file=sys.stderr)
        sys.exit(2)
    if result.returncode != 0:
        m = HTTP_STATUS_RE.search(result.stderr)
        status = int(m.group(1)) if m else None
        raise GhError(status, result.stderr.strip())
    return result.stdout


def gh_get(path: str, raw: bool = False) -> str:
    """GET an API path (read-only); `raw` asks for the raw file content."""
    args = ["api", path]
    if raw:
        args += ["-H", "Accept: application/vnd.github.raw"]
    return run_gh(args)


def gh_json(path: str) -> Any:
    """GET an API path and decode the JSON body."""
    out = gh_get(path)
    return json.loads(out) if out.strip() else None


def describe(err: GhError) -> str:
    """Short HTTP description for a 'could not read' finding."""
    if err.status is not None:
        return f"HTTP {err.status}"
    first = err.args[0].splitlines()[0] if err.args and err.args[0] else ""
    return first or "unknown error"


def list_owner_repos(owner: str) -> list[dict[str, Any]]:
    """Return all repos owned by `owner` (public and private)."""
    out = run_gh(
        [
            "api",
            "--paginate",
            "--slurp",
            "user/repos?affiliation=owner&per_page=100",
        ]
    )
    pages = json.loads(out)
    repos = [r for page in pages for r in page]
    return [r for r in repos if r["owner"]["login"].lower() == owner.lower()]


# --- Checks ----------------------------------------------------------------


def check_settings(repo: dict[str, Any], settings: dict[str, Any]) -> list[str]:
    """Check 1: every baseline setting equals the repo's value."""
    msgs = []
    for key, want in settings.items():
        have = repo.get(key, "<missing>")
        if have != want:
            msgs.append(f"{key} is {have!r}, expected {want!r}")
    return msgs


def check_default_branch(repo: dict[str, Any]) -> list[str]:
    """Check 2: default branch is main."""
    branch = repo.get("default_branch")
    if branch != "main":
        return [f"default branch is {branch!r}, expected 'main'"]
    return []


def check_root_files(paths: set[str]) -> list[str]:
    """Check 3: required root files present, forbidden ones absent."""
    msgs = [f"missing {p}" for p in REQUIRED_ROOT_FILES if p not in paths]
    msgs += [f"{p} must not exist" for p in FORBIDDEN_ROOT_FILES if p in paths]
    return msgs


def covers_branch(rs: dict[str, Any], branch: str) -> bool:
    """True if a ruleset targets the default branch (and doesn't exclude it)."""
    ref = (rs.get("conditions") or {}).get("ref_name") or {}
    include = ref.get("include") or []
    exclude = ref.get("exclude") or []
    names = {"~DEFAULT_BRANCH", "~ALL", f"refs/heads/{branch}"}
    if not names & set(include):
        return False
    return not ({"~DEFAULT_BRANCH", f"refs/heads/{branch}"} & set(exclude))


def check_rulesets(
    owner: str,
    name: str,
    branch: str,
    template: dict[str, Any],
    private: bool = False,
    tag_template: dict[str, Any] | None = None,
) -> list[str]:
    """Check 4: protect-main ruleset, union of rule types, no classic protection.

    With ``tag_template``, the release-tag ruleset is judged from the same read.
    """
    msgs: list[str] = []
    try:
        listing = gh_json(f"repos/{owner}/{name}/rulesets") or []
    except GhError as err:
        if private and err.status == 403 and "upgrade to" in str(err).lower():
            # GitHub Free offers neither rulesets nor classic protection on
            # private repos; the baseline carves this case out.
            return [
                f"{NOTE_PREFIX}rulesets not available on this plan "
                "(private repo); ruleset checks skipped"
            ]
        return [f"could not read rulesets ({describe(err)})"]

    details: list[dict[str, Any]] = []
    for item in listing:
        try:
            details.append(gh_json(f"repos/{owner}/{name}/rulesets/{item['id']}"))
        except GhError as err:
            msgs.append(f"could not read ruleset {item.get('name')} ({describe(err)})")

    named = [d for d in details if d.get("name") == template["name"]]
    if not named and not any("could not read ruleset" in m for m in msgs):
        msgs.append(f"no ruleset named {template['name']}")
    for rs in named:
        if rs.get("enforcement") != template["enforcement"]:
            msgs.append(
                f"ruleset {rs['name']} enforcement is "
                f"{rs.get('enforcement')!r}, expected {template['enforcement']!r}"
            )
        if rs.get("target") != template["target"]:
            msgs.append(
                f"ruleset {rs['name']} target is {rs.get('target')!r}, "
                f"expected {template['target']!r}"
            )
        include = ((rs.get("conditions") or {}).get("ref_name") or {}).get("include") or []
        if "~DEFAULT_BRANCH" not in include:
            msgs.append(f"ruleset {rs['name']} does not target ~DEFAULT_BRANCH")
        if rs.get("bypass_actors") != template["bypass_actors"]:
            msgs.append(f"ruleset {rs['name']} has bypass actors")
    if tag_template is not None and not any("could not read ruleset" in m for m in msgs):
        msgs += tag_ruleset_findings(details, tag_template)

    active = [
        d
        for d in details
        if d.get("enforcement") == "active"
        and d.get("target") == "branch"
        and covers_branch(d, branch)
    ]
    rules = [rule for d in active for rule in d.get("rules") or []]
    present = {rule.get("type") for rule in rules}
    msgs.extend(
        f"no active ruleset enforces {rule['type']}"
        for rule in template["rules"]
        if rule["type"] not in present
    )

    want_methods = next(
        r["parameters"]["allowed_merge_methods"]
        for r in template["rules"]
        if r["type"] == "pull_request"
    )
    for rule in rules:
        if rule.get("type") == "pull_request":
            have = (rule.get("parameters") or {}).get("allowed_merge_methods")
            if have != want_methods:
                msgs.append(
                    f"pull_request allowed_merge_methods is {have!r}, expected {want_methods!r}"
                )
    status_rules = [r for r in rules if r.get("type") == "required_status_checks"]
    if status_rules and not any(
        (r.get("parameters") or {}).get("required_status_checks") for r in status_rules
    ):
        msgs.append("required_status_checks lists no checks")

    try:
        gh_get(f"repos/{owner}/{name}/branches/{branch}/protection")
        msgs.append("classic branch protection present; migrate to ruleset")
    except GhError as err:
        if err.status != 404:
            msgs.append(f"could not read classic branch protection ({describe(err)})")
    return msgs


def tag_ruleset_findings(details: list[dict[str, Any]], template: dict[str, Any]) -> list[str]:
    """Check 16: the release-tag ruleset exists and blocks moving or deleting a tag.

    ``details`` is every ruleset of the repo, in full. Pure: no I/O.
    """
    name = template["name"]
    named = [d for d in details if d.get("name") == name]
    if not named:
        return [f"no ruleset named {name}"]
    want_ref = template["conditions"]["ref_name"]
    msgs: list[str] = []
    for rs in named:
        if rs.get("enforcement") != template["enforcement"]:
            msgs.append(
                f"ruleset {name} enforcement is "
                f"{rs.get('enforcement')!r}, expected {template['enforcement']!r}"
            )
        if rs.get("target") != template["target"]:
            msgs.append(
                f"ruleset {name} target is {rs.get('target')!r}, expected {template['target']!r}"
            )
        ref = (rs.get("conditions") or {}).get("ref_name") or {}
        msgs.extend(
            f"ruleset {name} does not target {pattern}"
            for pattern in want_ref["include"]
            if pattern not in (ref.get("include") or [])
        )
        if ref.get("exclude"):
            msgs.append(f"ruleset {name} excludes some tags")
        if rs.get("bypass_actors") != template["bypass_actors"]:
            msgs.append(f"ruleset {name} has bypass actors")
        present = {rule.get("type") for rule in rs.get("rules") or []}
        msgs.extend(
            f"ruleset {name} does not enforce {rule['type']}"
            for rule in template["rules"]
            if rule["type"] not in present
        )
    return msgs


def check_immutable_releases(owner: str, name: str) -> list[str]:
    """Check 17: a published release's assets and tag cannot be changed."""
    try:
        state = gh_json(f"repos/{owner}/{name}/immutable-releases")
    except GhError as err:
        return [f"could not read immutable releases ({describe(err)})"]
    if (state or {}).get("enabled") is not True:
        return [IMMUTABLE_RELEASES_OFF]
    return []


def check_dependabot(owner: str, name: str, paths: set[str]) -> list[str]:
    """Check 5: dependabot.yml present and covering github-actions."""
    if ".github/dependabot.yml" not in paths:
        return ["missing .github/dependabot.yml"]
    try:
        text = gh_get(f"repos/{owner}/{name}/contents/.github/dependabot.yml", raw=True)
    except GhError as err:
        return [f"could not read .github/dependabot.yml ({describe(err)})"]
    if "github-actions" not in text:
        return [".github/dependabot.yml does not cover github-actions"]
    return dependabot_cooldown_findings(text)


DEPENDABOT_ENTRY_RE = re.compile(
    r"^\s*-\s*package-ecosystem:\s*[\"']?([A-Za-z0-9_-]+)", re.MULTILINE
)
DEPENDABOT_COOLDOWN_RE = re.compile(
    r"^\s+cooldown:\s*(?:#.*)?\n(?:\s+[a-z-]+:.*\n)*?\s+default-days:\s*(\d+)",
    re.MULTILINE,
)
DEPENDABOT_DIRECTORY_RE = re.compile(r"^\s+directory:\s*[\"']?([^\"'\s#]+)", re.MULTILINE)
COOLDOWN_DAYS = 3


def dependabot_cooldown_findings(text: str) -> list[str]:
    """Every updates entry sets cooldown default-days of at least three."""
    active = (
        "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#")) + "\n"
    )
    starts = [(m.start(), m.group(1)) for m in DEPENDABOT_ENTRY_RE.finditer(active)]
    msgs = []
    for i, (start, ecosystem) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else len(active)
        block = active[start:end]
        directory = DEPENDABOT_DIRECTORY_RE.search(block)
        entry = f"{ecosystem} ({directory.group(1)})" if directory else ecosystem
        match = DEPENDABOT_COOLDOWN_RE.search(block)
        if match is None:
            msgs.append(f".github/dependabot.yml entry {entry} sets no cooldown default-days")
        elif int(match.group(1)) < COOLDOWN_DAYS:
            msgs.append(
                f".github/dependabot.yml entry {entry} cooldown is "
                f"{match.group(1)} days, below {COOLDOWN_DAYS}"
            )
    return msgs


def check_actions_permissions(owner: str, name: str) -> list[str]:
    """Check 6: read-only default workflow token, no PR approval."""
    try:
        perms = gh_json(f"repos/{owner}/{name}/actions/permissions/workflow")
    except GhError as err:
        return [f"could not read workflow permissions ({describe(err)})"]
    msgs = []
    if perms.get("default_workflow_permissions") != "read":
        msgs.append(
            "default_workflow_permissions is "
            f"{perms.get('default_workflow_permissions')!r}, expected 'read'"
        )
    if perms.get("can_approve_pull_request_reviews") is not False:
        msgs.append(
            "can_approve_pull_request_reviews is "
            f"{perms.get('can_approve_pull_request_reviews')!r}, expected False"
        )
    return msgs


def dependabot_alerts_finding(owner: str, name: str) -> str | None:
    """Dependabot alerts are on: the GET answers 204, or 404 when they are off."""
    try:
        gh_get(f"repos/{owner}/{name}/vulnerability-alerts")
    except GhError as err:
        if err.status == 404:
            return "Dependabot alerts disabled"
        return f"could not read Dependabot alerts ({describe(err)})"
    return None


def check_private_dependabot(owner: str, name: str) -> list[str]:
    """Private repos: Dependabot alerts and security updates are on.

    A private repo's object carries no security_and_analysis on GitHub Free,
    so security updates are read from their own endpoint.
    """
    msgs: list[str] = []
    finding = dependabot_alerts_finding(owner, name)
    if finding:
        msgs.append(finding)
    try:
        fixes = gh_json(f"repos/{owner}/{name}/automated-security-fixes")
        if (fixes or {}).get("enabled") is not True:
            msgs.append("Dependabot security updates disabled")
    except GhError as err:
        msgs.append(f"could not read Dependabot security updates ({describe(err)})")
    return msgs


def check_public(
    owner: str,
    name: str,
    repo: dict[str, Any],
    paths: set[str],
    security: dict[str, Any],
) -> list[str]:
    """Checks 7-10: public-repo-only checks."""
    msgs: list[str] = []

    have_sa = repo.get("security_and_analysis")
    if have_sa is None:
        msgs.append("security_and_analysis not visible on repo object")
    else:
        for feature, want in security["security_and_analysis"].items():
            have = (have_sa.get(feature) or {}).get("status")
            if have != want["status"]:
                msgs.append(f"{feature} is {have!r}, expected {want['status']!r}")

    finding = dependabot_alerts_finding(owner, name)
    if finding:
        msgs.append(finding)

    try:
        pvr = gh_json(f"repos/{owner}/{name}/private-vulnerability-reporting")
        if (pvr or {}).get("enabled") is not True:
            msgs.append("private vulnerability reporting disabled")
    except GhError as err:
        msgs.append(f"could not read private vulnerability reporting ({describe(err)})")

    license_found = any(
        p.upper().split(".")[0] in ("LICENSE", "LICENCE", "COPYING") for p in paths if "/" not in p
    )
    if not license_found:
        msgs.append("missing LICENSE")
    if "SECURITY.md" not in paths:
        msgs.append("missing SECURITY.md")
    if not (repo.get("description") or "").strip():
        msgs.append("description is empty")
    if not repo.get("topics"):
        msgs.append("no topics")
    return msgs


def git_blob_sha(data: bytes) -> str:
    """The SHA-1 git assigns to a blob with this content."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def check_contribution_policy(repo: dict[str, Any], blobs: dict[str, str]) -> list[str]:
    """Check 11: a repo closed to outside contributions is consistently so.

    A repo is closed when it carries the auto-close workflow or restricts
    pull request creation. Such a repo has no CONTRIBUTING file, and its
    workflow is an unmodified copy of the baseline asset.
    """
    msgs: list[str] = []
    has_workflow = CLOSE_WORKFLOW_PATH in blobs
    restricted = (
        repo.get("pull_request_creation_policy", "all") != "all"
        or repo.get("has_pull_requests") is False
    )
    if has_workflow or restricted:
        msgs.extend(
            f"{path} present, but the repo is closed to outside contributions"
            for path in sorted(blobs)
            if path.rsplit("/", 1)[-1].lower().startswith("contributing")
        )
    if has_workflow:
        try:
            want = git_blob_sha((ASSETS_DIR / CLOSE_WORKFLOW_ASSET).read_bytes())
        except OSError as err:
            msgs.append(f"could not read asset {CLOSE_WORKFLOW_ASSET} ({err})")
        else:
            if blobs[CLOSE_WORKFLOW_PATH] != want:
                msgs.append(f"{CLOSE_WORKFLOW_PATH} differs from the baseline asset")
    return msgs


def badge_workflows(paths: set[str]) -> list[str]:
    """File names of the workflows whose status a README badge can show.

    The auto-close workflow is left out: it says nothing about the code.
    """
    names = [
        p[len(WORKFLOWS_DIR) :]
        for p in paths
        if p.startswith(WORKFLOWS_DIR) and p.endswith((".yml", ".yaml"))
    ]
    return sorted(n for n in names if "/" not in n and n != CLOSE_WORKFLOW_ASSET)


def badge_exempt(owner: str, name: str) -> bool:
    """True for the profile repo and the community health repo."""
    return name.lower() in (owner.lower(), HEALTH_REPO)


def has_workflow_badge(readme: str, owner: str, name: str, workflows: list[str]) -> bool:
    """True if the README shows the status badge of one of the repo's workflows."""
    if not workflows:
        return False
    files = "|".join(re.escape(w) for w in workflows)
    pattern = (
        rf"https://github\.com/{re.escape(owner)}/{re.escape(name)}"
        rf"/actions/workflows/(?-i:{files})/badge\.svg"
    )
    return re.search(pattern, readme, re.IGNORECASE) is not None


def check_ci_badge(owner: str, name: str, paths: set[str]) -> list[str]:
    """Check 12: a public repo with a workflow shows its status in the README."""
    workflows = badge_workflows(paths)
    if not workflows or badge_exempt(owner, name) or "README.md" not in paths:
        return []
    try:
        readme = gh_get(f"repos/{owner}/{name}/contents/README.md", raw=True)
    except GhError as err:
        return [f"could not read README.md ({describe(err)})"]
    if has_workflow_badge(readme, owner, name, workflows):
        return []
    return ["README.md has no workflow status badge"]


def read_workflow_text(owner: str, name: str) -> str:
    """The text of every workflow file, joined; empty when the repo has none.

    The auto-close workflow is left out: it runs no check on the code.
    """
    try:
        listing = gh_json(f"repos/{owner}/{name}/contents/{WORKFLOWS_DIR.rstrip('/')}") or []
    except GhError as err:
        if err.status == 404:
            return ""
        raise
    names = sorted(
        e["name"]
        for e in listing
        if e.get("type") == "file"
        and e["name"].endswith((".yml", ".yaml"))
        and e["name"] != CLOSE_WORKFLOW_ASSET
    )
    return "\n".join(
        gh_get(f"repos/{owner}/{name}/contents/{WORKFLOWS_DIR}{n}", raw=True) for n in names
    )


def missing_ci_tools(text: str) -> list[str]:
    """The house CI tools that `text` never names as a whole word."""
    return [
        tool for tool in CI_TOOLS if not re.search(rf"(?<![\w-]){re.escape(tool)}(?![\w-])", text)
    ]


def missing_ci_configs(paths: set[str]) -> list[str]:
    """The tool config files the repo lacks under every name the tool reads."""
    return [
        path
        for path, others in CI_CONFIG_FILES.items()
        if path not in paths and not any(o in paths for o in others)
    ]


def check_ci_tools(owner: str, name: str, paths: set[str], workflow_text: str) -> list[str]:
    """Check 13: a repo with workflows runs the checks every gated repo runs.

    A tool counts as run when a workflow, the root Makefile, or the root
    package.json names it; a workflow often only calls `make check`.
    """
    if not badge_workflows(paths):
        return []
    text = workflow_text
    for path in CI_COMMAND_FILES:
        if path in paths:
            try:
                text += "\n" + gh_get(f"repos/{owner}/{name}/contents/{path}", raw=True)
            except GhError as err:
                return [f"could not read {path} ({describe(err)})"]
    msgs = [f"CI does not run {tool}" for tool in missing_ci_tools(text)]
    msgs += [f"missing {path}" for path in missing_ci_configs(paths)]
    return msgs


def read_code_scanning(owner: str, name: str) -> dict[str, Any] | None:
    """The repo's CodeQL default-setup state, or None where code scanning is unavailable."""
    try:
        return gh_json(f"repos/{owner}/{name}/code-scanning/default-setup")
    except GhError as err:
        if err.status in (403, 404):
            return None
        raise


def code_scanning_finding(setup: dict[str, Any] | None, workflow_text: str) -> str | None:
    """Check 14: CodeQL runs where GitHub detects a language it can analyze.

    Default setup or a workflow that uses the CodeQL action both count.
    """
    if not setup:
        return None
    languages = sorted(set(setup.get("languages") or []) - CODEQL_SKIPPED_LANGUAGES)
    if not languages or setup.get("state") == "configured" or CODEQL_ACTION in workflow_text:
        return None
    return f"CodeQL default setup is not configured (languages: {', '.join(languages)})"


def read_ai_scan(owner: str, name: str) -> dict[str, Any] | None:
    """The repo's AI Scan switches, or None where AI Scan is unavailable."""
    try:
        return gh_json(f"repos/{owner}/{name}/code-scanning/ai-scan")
    except GhError as err:
        if err.status in (403, 404):
            return None
        raise


def ai_scan_findings(have: dict[str, Any] | None, want: dict[str, Any]) -> dict[str, str]:
    """Check 18: each AI Scan switch matches the baseline; they consume AI credits.

    Returns the finding for each differing switch, keyed by the switch's name.
    """
    if not have:
        return {}
    return {
        key: f"AI Scan {key} is {have.get(key)!r}, expected {value!r}"
        for key, value in want.items()
        if have.get(key) != value
    }


def names_changelog(workflow: str) -> bool:
    """True if a workflow names the changelog outside a comment line."""
    return any(
        CHANGELOG in line for line in workflow.splitlines() if not line.lstrip().startswith("#")
    )


def check_changelog(owner: str, name: str, paths: set[str]) -> list[str]:
    """Check 15: a repo that publishes from release.yml keeps a changelog.

    The release workflow also has to read the changelog, which is how it
    fails a tag whose version has no section there.
    """
    workflow = next((p for p in RELEASE_WORKFLOWS if p in paths), None)
    if workflow is None:
        return []
    if CHANGELOG not in paths:
        return [f"missing {CHANGELOG}"]
    try:
        text = gh_get(f"repos/{owner}/{name}/contents/{workflow}", raw=True)
    except GhError as err:
        return [f"could not read {workflow} ({describe(err)})"]
    if not names_changelog(text):
        return [f"{workflow} does not check {CHANGELOG} for the released version"]
    return []


# --- Exceptions and notes ----------------------------------------------------


def exception_terms(agents_md: str) -> list[str]:
    """Backticked terms under `## House-rule exceptions` in an AGENTS.md."""
    m = EXCEPTIONS_HEADING_RE.search(agents_md)
    if not m:
        return []
    section = agents_md[m.end() :]
    nxt = re.search(r"^#{1,2}\s", section, re.MULTILINE)
    if nxt:
        section = section[: nxt.start()]
    return [t.strip() for t in BACKTICK_RE.findall(section) if len(t.strip()) >= 4]


def term_matches(term: str, finding: str) -> bool:
    """True when a finding names the excepted term as a whole word or path.

    A term that is only the start of a longer path or name does not match:
    excepting the repo name `.github` must not also except a finding about
    `.github/zizmor.yml`.
    """
    return re.search(rf"(?<![\w./-]){re.escape(term)}(?![\w/-])", finding) is not None


def is_excepted(finding: str, terms: list[str]) -> bool:
    """True when any excepted term matches the finding."""
    return any(term_matches(term, finding) for term in terms)


def apply_exceptions(findings: list[str], terms: list[str]) -> list[str]:
    """Turn findings that mention an excepted term into notes."""
    out = []
    for finding in findings:
        if not finding.startswith(NOTE_PREFIX) and is_excepted(finding, terms):
            out.append(f"{NOTE_PREFIX}excepted in AGENTS.md: {finding}")
        else:
            out.append(finding)
    return out


def is_empty_repo(owner: str, name: str, branch: str) -> bool:
    """True if the default branch's head commit has the empty tree."""
    try:
        info = gh_json(f"repos/{owner}/{name}/branches/{branch}")
    except GhError:
        return False
    sha = (((info or {}).get("commit") or {}).get("commit") or {}).get("tree", {})
    return sha.get("sha") == EMPTY_TREE_SHA


# --- Per-repo scan -----------------------------------------------------------


def has_workflows(owner: str, name: str) -> tuple[bool, str | None]:
    """Return (has any workflow file, error message or None)."""
    try:
        listing = gh_json(f"repos/{owner}/{name}/contents/.github/workflows")
    except GhError as err:
        if err.status == 404:
            return False, None
        return False, f"could not read .github/workflows ({describe(err)})"
    return bool(listing), None


def scan_repo(
    owner: str,
    repo: dict[str, Any],
    settings: dict[str, Any],
    security: dict[str, Any],
    ruleset: dict[str, Any],
    tag_ruleset: dict[str, Any] | None = None,
) -> tuple[str, list[str]]:
    """Return (tier, findings) for one repo.

    The release-tag ruleset is checked only when ``tag_ruleset`` is given.
    """
    name = repo["name"]
    findings: list[str] = []

    workflows, wf_err = has_workflows(owner, name)
    if wf_err:
        findings.append(wf_err)
    is_public = repo.get("visibility") == "public" or not repo.get("private")
    tier = "gated" if (is_public or workflows) else "light"

    findings += check_settings(repo, settings)
    findings += check_default_branch(repo)
    branch = repo.get("default_branch") or "main"

    paths: set[str] = set()
    blobs: dict[str, str] = {}
    try:
        tree = gh_json(f"repos/{owner}/{name}/git/trees/{branch}?recursive=1")
        blobs = {e["path"]: e.get("sha", "") for e in tree.get("tree", [])}
        paths = set(blobs)
        if tree.get("truncated"):
            findings.append("file tree truncated; file checks may be incomplete")
        findings += check_root_files(paths)
    except GhError as err:
        if err.status in (404, 409) and is_empty_repo(owner, name, branch):
            findings.append(f"{NOTE_PREFIX}empty repo (no files on {branch}); file checks skipped")
        else:
            findings.append(f"could not read file tree ({describe(err)})")

    workflow_text = ""
    if workflows:
        try:
            workflow_text = read_workflow_text(owner, name)
        except GhError as err:
            findings.append(f"could not read workflow files ({describe(err)})")

    if tier == "gated":
        findings += check_rulesets(
            owner, name, branch, ruleset, private=not is_public, tag_template=tag_ruleset
        )
        findings += check_immutable_releases(owner, name)
        if paths:
            findings += check_dependabot(owner, name, paths)
            findings += check_ci_tools(owner, name, paths, workflow_text)
            findings += check_changelog(owner, name, paths)
        findings += check_actions_permissions(owner, name)
    if is_public:
        findings += check_public(owner, name, repo, paths, security)
        findings += check_contribution_policy(repo, blobs)
        findings += check_ci_badge(owner, name, paths)
        try:
            finding = code_scanning_finding(read_code_scanning(owner, name), workflow_text)
        except GhError as err:
            finding = f"could not read CodeQL default setup ({describe(err)})"
        if finding:
            findings.append(finding)
        try:
            scan = ai_scan_findings(read_ai_scan(owner, name), load_asset(AI_SCAN_ASSET))
            findings += scan.values()
        except GhError as err:
            findings.append(f"could not read AI Scan ({describe(err)})")
    else:
        findings += check_private_dependabot(owner, name)

    if "AGENTS.md" in paths and any(not f.startswith(NOTE_PREFIX) for f in findings):
        try:
            text = gh_get(f"repos/{owner}/{name}/contents/AGENTS.md", raw=True)
            findings = apply_exceptions(findings, exception_terms(text))
        except GhError as err:
            findings.append(f"could not read AGENTS.md ({describe(err)})")
    return tier, findings


# --- Main ------------------------------------------------------------------


def load_asset(name: str) -> dict[str, Any]:
    """Load a baseline JSON asset, exiting with code 2 if unreadable."""
    path = ASSETS_DIR / name
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        print(f"error: cannot load {path}: {exc}", file=sys.stderr)
        sys.exit(2)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--owner",
        help="GitHub owner (default: the authenticated user).",
    )
    parser.add_argument(
        "--repo",
        action="append",
        metavar="NAME",
        help="Restrict to this repo name. Repeatable.",
    )
    parser.add_argument(
        "--since-days",
        type=int,
        default=365,
        help="Skip repos pushed more than N days ago (default: 365).",
    )
    return parser.parse_args(argv)


def select_repos(
    repos: list[dict[str, Any]],
    wanted: set[str] | None,
    cutoff: datetime.datetime,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Split the owner's repos into those to check and the names skipped as dormant.

    Forks and archived repos are out of the baseline's scope and appear in neither.
    A dormant repo is in scope but was last pushed before `cutoff`;
    it is skipped, not passed, so the report names it.
    Both results are sorted by name, case-insensitively.
    """
    selected: list[dict[str, Any]] = []
    dormant: list[str] = []
    for repo in repos:
        if repo.get("fork") or repo.get("archived"):
            continue
        if wanted is not None and repo["name"].lower() not in wanted:
            continue
        pushed = repo.get("pushed_at")
        if pushed:
            when = datetime.datetime.fromisoformat(pushed.replace("Z", "+00:00"))
            if when < cutoff:
                dormant.append(repo["name"])
                continue
        selected.append(repo)
    selected.sort(key=lambda r: r["name"].lower())
    dormant.sort(key=str.lower)
    return selected, dormant


def main() -> None:
    """Entry point: scan repos and print the drift report."""
    args = parse_args()
    settings = load_asset("repo-settings.json")
    security = load_asset("repo-security-public.json")
    ruleset = load_asset("protect-main.ruleset.json")
    tag_ruleset = load_asset(TAG_RULESET_ASSET)

    try:
        owner = args.owner or run_gh(["api", "user", "--jq", ".login"]).strip()
        repos = list_owner_repos(owner)
    except GhError as err:
        print(f"error: gh failed: {err}", file=sys.stderr)
        sys.exit(2)
    except (json.JSONDecodeError, KeyError) as exc:
        print(f"error: unexpected gh output: {exc}", file=sys.stderr)
        sys.exit(2)

    wanted = {r.lower() for r in args.repo} if args.repo else None
    cutoff = datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=args.since_days)
    selected, dormant = select_repos(repos, wanted, cutoff)

    if wanted is not None:
        missing = wanted - {r["name"].lower() for r in selected}
        for name in sorted(missing):
            print(
                f"warning: {name} not found, fork, archived, or too old",
                file=sys.stderr,
            )

    drifted = 0
    total = 0
    for repo in selected:
        # The list endpoint lacks some fields (e.g. security_and_analysis
        # details); fetch the full repo object.
        try:
            full = gh_json(f"repos/{owner}/{repo['name']}")
        except GhError as err:
            print(f"{repo['name']}: [?] could not read repo ({describe(err)})")
            drifted += 1
            total += 1
            continue
        tier, findings = scan_repo(owner, full, settings, security, ruleset, tag_ruleset)
        drift = [f for f in findings if not f.startswith(NOTE_PREFIX)]
        if not drift:
            print(f"{repo['name']}: [{tier}] OK")
        for finding in findings:
            print(f"{repo['name']}: [{tier}] {finding}")
        if drift:
            drifted += 1
            total += len(drift)

    print()
    print(f"Checked {len(selected)} repo(s); {drifted} with drift; {total} finding(s)")
    if dormant:
        print(
            f"Skipped {len(dormant)} repo(s) with no push in {args.since_days} days "
            f"(not checked; archive them or pass --since-days): {', '.join(dormant)}"
        )
    print(UNCHECKED)
    sys.exit(1 if drifted else 0)


if __name__ == "__main__":
    main()
