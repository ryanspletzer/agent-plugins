#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Commit named files, push them, and open a GitHub pull request.

Only the files named on the command line are staged. From the default branch
the script first creates ``--branch`` at the current HEAD; on any other branch
it commits there and opens a pull request only when none is open yet. With
``--no-commit`` it makes no commit: it pushes the commits the current branch
already has and opens the pull request, titled by ``--title``. Without
``--apply`` it is a dry run that changes nothing and prints the plan. All
decisions live in pure functions; ``gh`` and ``git`` calls live in thin
wrappers. Exactly one outcome is reported: OPENED, UPDATED, WOULD_OPEN,
WOULD_UPDATE, BLOCKED, or FAILED.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any

COMMIT_TYPES = (
    "feat",
    "fix",
    "docs",
    "chore",
    "ci",
    "test",
    "refactor",
    "perf",
    "style",
    "build",
    "revert",
)
EXTRA_TYPE_RE = re.compile(r"[a-z][a-z0-9]*")
GITHUB_REMOTE_OWNER_RE = re.compile(r"^(?:https://github\.com/|git@github\.com:)([^/\s]+)/")
MAX_SUBJECT = 72
UNMERGED_CODES = {"DD", "AU", "UD", "UA", "DU", "AA", "UU"}
OPERATION_HEADS = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD")
SIGNING_TIMEOUT_SECONDS = 120
# The origin of a Claude Code cloud session is a local git proxy, not github.com.
LOCAL_PROXY_OWNER_RE = re.compile(
    r"^https?://(?:[^@/\s]+@)?(?:127\.0\.0\.1|localhost)(?::\d+)?/git/([^/\s]+)/"
)
REMOTE_REPO_RE = re.compile(r"[:/]([^/:\s]+)/([^/\s]+?)(?:\.git)?/?$")
# What the proxy of a Claude Code cloud session answers to any GraphQL call.
GRAPHQL_REFUSED = "GraphQL is not available"
REST_NOTE = "GitHub's GraphQL API is refused in this session; used the REST API instead"

# Set once gh reports the refusal; the later gh steps then use the REST API.
_rest_only = False
EXIT_CODES = {
    "OPENED": 0,
    "UPDATED": 0,
    "WOULD_OPEN": 0,
    "WOULD_UPDATE": 0,
    "BLOCKED": 2,
    "FAILED": 1,
}


# --- I/O wrappers ---------------------------------------------------------


def run_command(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
    """Run a command and return the process; a missing program is exit 127."""
    try:
        return subprocess.run(argv, capture_output=True, text=True, check=False, **kwargs)
    except OSError as exc:
        return subprocess.CompletedProcess(argv, 127, "", f"failed to run {argv[0]}: {exc}")


def run_git(args: list[str], cwd: str | None = None) -> subprocess.CompletedProcess[str]:
    """Run a ``git`` command."""
    return run_command(["git", *args], cwd=cwd)


def run_gh(args: list[str], cwd: str | None = None) -> subprocess.CompletedProcess[str]:
    """Run a ``gh`` command."""
    return run_command(["gh", *args], cwd=cwd)


def rest_mode() -> bool:
    """Return True once a GraphQL refusal has switched this run to REST."""
    return _rest_only


def note_graphql(result: subprocess.CompletedProcess[str]) -> bool:
    """Switch to REST if this gh call was refused for using GraphQL."""
    global _rest_only  # noqa: PLW0603 - process-wide REST switch
    if result.returncode != 0 and GRAPHQL_REFUSED.lower() in result.stderr.lower():
        _rest_only = True
    return _rest_only


def read_repo(origin: str, root: str | None) -> tuple[dict[str, Any] | None, str]:
    """Read the origin repo; return (repo, error) in ``gh repo view --json`` shape."""
    if not rest_mode():
        fields = "isFork,isArchived,defaultBranchRef,url"
        view = run_gh(["repo", "view", origin, "--json", fields], root)
        if view.returncode == 0:
            return json.loads(view.stdout), ""
        if not note_graphql(view):
            return None, f"gh repo view failed: {error_text(view)}"
    slug = remote_repo(origin)
    if slug is None:
        return None, f"cannot derive OWNER/NAME from the origin URL {origin}"
    api = run_gh(["api", f"repos/{slug}"], root)
    if api.returncode != 0:
        return None, f"gh api repos/{slug} failed: {error_text(api)}"
    return repo_from_rest(json.loads(api.stdout)), ""


def error_text(result: subprocess.CompletedProcess[str]) -> str:
    """Return a failed command's own output, verbatim."""
    text = "\n".join(part.strip() for part in (result.stderr, result.stdout) if part.strip())
    return text or f"exit {result.returncode}"


def git_value(args: list[str], cwd: str | None = None) -> str | None:
    """Return a git command's stripped stdout, or None when it fails."""
    result = run_git(args, cwd)
    return result.stdout.strip() if result.returncode == 0 else None


def read_text_file(path: str | None) -> str | None:
    """Return a file's text, or None when it is not named or cannot be read."""
    if path is None:
        return None
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def resolve_file(given: str, root: str) -> dict[str, Any]:
    """Map a FILE argument to a path relative to the work tree root.

    Symlinks in the parent directories are resolved, but not the file itself:
    a tracked symlink is its own file.
    """
    absolute = Path(os.path.abspath(given))  # noqa: PTH100 - collapses "..", absolute() does not
    real = str(Path(os.path.realpath(absolute.parent)) / absolute.name)
    rel = os.path.relpath(real, os.path.realpath(root))
    return {
        "given": given,
        "rel": rel,
        "outside": rel == ".." or rel.startswith(f"..{os.sep}"),
        # os.path returns False where Path would raise, e.g. on permission denied.
        "is_dir": os.path.isdir(real) and not os.path.islink(real),  # noqa: PTH112, PTH114
    }


def preflight_signing(root: str) -> str | None:
    """Make sure commit signing can succeed before anything is changed.

    Signs a throwaway message with the configured key, which raises the
    pinentry or hardware token prompt once, up front. Returns an error note,
    or None when signing works, is off, or is not OpenPGP.
    """
    if git_value(["config", "--type=bool", "--get", "commit.gpgsign"], root) != "true":
        return None
    if (git_value(["config", "--get", "gpg.format"], root) or "openpgp").lower() != "openpgp":
        return None
    gpg = git_value(["config", "--get", "gpg.program"], root) or "gpg"
    key = git_value(["config", "--get", "user.signingkey"], root)
    cmd = [gpg, "--detach-sign", "--output", os.devnull, "-"]
    if key:
        cmd[1:1] = ["--local-user", key]
    try:
        result = run_command(cmd, input="", timeout=SIGNING_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        return f"signing prompt not answered within {SIGNING_TIMEOUT_SECONDS}s"
    return None if result.returncode == 0 else error_text(result)


# --- Pure decisions -------------------------------------------------------


def parse_status(porcelain: str) -> dict[str, str]:
    """Parse ``git status --porcelain=v1 -z --no-renames`` into {path: XY}."""
    return {entry[3:]: entry[:2] for entry in porcelain.split("\0") if entry}


def parse_ls_remote(text: str) -> dict[str, str]:
    """Parse ``git ls-remote`` output into {ref: sha}."""
    pairs = (line.split("\t", 1) for line in text.splitlines() if "\t" in line)
    return {ref: sha for sha, ref in pairs}


def commit_subject(message: str) -> str:
    """Return the first non-blank line of a commit message."""
    lines = message.strip().splitlines()
    return lines[0].strip() if lines else ""


def all_types(extra: tuple[str, ...] = ()) -> tuple[str, ...]:
    """Return the house commit types plus the ones a repo's own rules add."""
    return tuple(dict.fromkeys((*COMMIT_TYPES, *extra)))


def branch_name_errors(branch: str, extra: tuple[str, ...] = ()) -> list[str]:
    """Return why a branch name breaks the house rules."""
    types = all_types(extra)
    pattern = rf"(?:{'|'.join(map(re.escape, types))})/[a-z0-9]+(?:-[a-z0-9]+)*"
    if re.fullmatch(pattern, branch):
        return []
    return [f"branch {branch!r} is not TYPE/kebab-slug (TYPE: {', '.join(types)})"]


def subject_errors(subject: str, extra: tuple[str, ...] = ()) -> list[str]:
    """Return why a commit subject or pull request title breaks the house rules."""
    errors = []
    types = all_types(extra)
    pattern = rf"(?:{'|'.join(map(re.escape, types))})(?:\([^()]+\))?!?: (\S.*)"
    match = re.fullmatch(pattern, subject)
    if not match:
        errors.append(
            f"subject is not 'TYPE(scope)!: description' (TYPE: {', '.join(types)}): {subject!r}"
        )
    elif match.group(1)[0].isupper():
        errors.append("subject description starts with an upper-case letter")
    if len(subject) > MAX_SUBJECT:
        errors.append(f"subject is {len(subject)} characters; the limit is {MAX_SUBJECT}")
    if subject.endswith("."):
        errors.append("subject ends with a period")
    return errors


def choose_mode(current: str | None, default: str | None) -> str | None:
    """Return "A" on the default branch, "B" on another, None when unknown."""
    if not current or not default:
        return None
    return "A" if current == default else "B"


def target_branch(mode: str | None, current: str | None, requested: str | None) -> str | None:
    """Return the branch the commit will go to."""
    return requested if mode == "A" else current


def file_reasons(files: list[dict[str, Any]], status: dict[str, str]) -> list[str]:
    """Return every problem with the named files and the index."""
    if not files:
        return [
            "no FILE given (to open a pull request for commits already made, "
            "pass --no-commit and --title)"
        ]
    reasons = []
    named = set()
    for entry in files:
        given, rel = entry["given"], entry["rel"]
        if entry["outside"]:
            reasons.append(f"{given} is outside the work tree")
        elif entry["is_dir"]:
            reasons.append(f"{given} is a directory; name each file")
        elif rel not in status:
            reasons.append(f"{given} has no change to commit (unchanged, ignored, or missing)")
        elif status[rel] in UNMERGED_CODES:
            reasons.append(f"{given} has unresolved conflicts")
        named.add(rel)
    swept = sorted(p for p, code in status.items() if p not in named and code[0] not in " ?")
    if swept:
        reasons.append(f"the index has staged changes in unnamed paths: {', '.join(swept)}")
    return reasons


def option_reasons(
    no_commit: bool,
    title: str | None,
    message_file: str | None,
    files: list[str],
    extra_types: tuple[str, ...] = (),
) -> list[str]:
    """Return every reason the options given do not go together."""
    reasons = []
    if no_commit:
        if files:
            reasons.append("--no-commit takes no FILE: it pushes the commits already made")
        if message_file is not None:
            reasons.append("--message-file is not used with --no-commit: give the title in --title")
        if not (title or "").strip():
            reasons.append("--no-commit needs --title, the pull request title")
    elif title is not None:
        reasons.append("--title is only for --no-commit: the commit subject is the title")
    reasons.extend(
        f"--type {name!r} is not a lower-case word"
        for name in extra_types
        if not EXTRA_TYPE_RE.fullmatch(name)
    )
    return reasons


def no_commit_reasons(facts: dict[str, Any], mode: str | None) -> list[str]:
    """Return why the current branch's commits cannot be pushed as they are."""
    current, default = facts["current"], facts["default"]
    if mode == "A":
        return [
            f"on the default branch {default}: --no-commit needs a branch "
            "that already holds the commits"
        ]
    if mode != "B":
        return []
    if facts["remote_diverged"]:
        return [f"origin/{current} has commits that HEAD does not: merge them first"]
    pushed = facts["remote_head"] is not None and facts["remote_head"] == facts["head"]
    if facts["pr_url"] and pushed:
        return [f"nothing to do: {facts['pr_url']} is open and origin/{current} is at HEAD"]
    if not facts["pr_url"] and not facts["ahead"]:
        return [f"{current} has no commits that are not on origin/{default}"]
    return []


def evaluate(
    facts: dict[str, Any],
    requested: str | None,
    house: bool,
    title: str | None = None,
    extra_types: tuple[str, ...] = (),
) -> list[str]:
    """Return every reason nothing may be changed. ``facts`` is plain data.

    A ``title`` means no commit is made: the branch's commits are pushed as they are.
    """
    no_commit = title is not None
    reasons = list(facts["errors"])
    checked = [("PR body file", "pr_body")]
    if not no_commit:
        checked.insert(0, ("message file", "message"))
    for label, key in checked:
        if not (facts[key] or "").strip():
            reasons.append(f"the {label} is missing, unreadable, or empty")

    if not facts["in_work_tree"]:
        reasons.append("not inside a git work tree")
        if not facts["files"] and not no_commit:
            reasons.append("no FILE given")
        return reasons

    current, default = facts["current"], facts["default"]
    if current is None:
        reasons.append("HEAD is detached")
    if not facts["has_origin"]:
        reasons.append("there is no origin remote")
    if facts["is_fork"]:
        reasons.append(
            "origin is a fork: pull requests from forks follow the upstream project's "
            "conventions and must be opened by hand"
        )
    if facts["operation"]:
        reasons.append(f"an unfinished operation is in progress ({facts['operation']})")
    if not no_commit:
        reasons.extend(file_reasons(facts["files"], facts["status"]))

    mode = choose_mode(current, default)
    if no_commit:
        reasons.extend(no_commit_reasons(facts, mode))
    if mode == "A" and no_commit:
        pass
    elif mode == "A":
        if not requested:
            reasons.append(f"on the default branch {default}: --branch is required")
        elif not facts["branch_valid"]:
            reasons.append(f"{requested!r} is not a valid branch name")
        else:
            if facts["branch_local"]:
                reasons.append(f"branch {requested} already exists locally")
            if facts["branch_remote"]:
                reasons.append(f"branch {requested} already exists on origin")
    elif current is not None and requested and requested != current:
        reasons.append(f"--branch {requested} differs from the current branch {current}")

    if house and facts["owned"]:
        branch = target_branch(mode, current, requested)
        if branch:
            reasons.extend(branch_name_errors(branch, extra_types))
        message = (title if no_commit else facts["message"] or "").strip()
        if message:
            reasons.extend(subject_errors(commit_subject(message), extra_types))
            lines = message.splitlines()
            if len(lines) > 1 and lines[1].strip():
                reasons.append("the commit subject is not followed by a blank line")
    return reasons


def build_notes(
    facts: dict[str, Any], mode: str | None, house: bool, draft: bool, no_commit: bool = False
) -> list[str]:
    """Return the informational notes for a run."""
    notes = []
    named = {entry["rel"] for entry in facts["files"]}
    left = sorted(path for path in facts["status"] if path not in named)
    if left and no_commit:
        notes.append(f"left uncommitted: {', '.join(left)}")
    elif left:
        notes.append(f"left uncommitted (not named): {', '.join(left)}")
    if house and facts["in_work_tree"] and not facts["owned"]:
        notes.append("origin is not the owner's repo: house-rule format checks skipped")
    default = facts["default"]
    if mode == "A" and facts["behind"]:
        notes.append(f"HEAD is behind origin/{default}; branching from HEAD as it is")
    if facts["ahead"] and no_commit:
        notes.append(f"the pull request carries {facts['ahead']} commit(s) not on origin/{default}")
    elif facts["ahead"]:
        notes.append(
            f"the pull request also carries {facts['ahead']} earlier commit(s) "
            f"not on origin/{default}"
        )
    if draft and facts["pr_url"]:
        notes.append("--draft ignored: the pull request already exists")
    return notes


def literal_pathspec(path: str) -> str:
    """Stop git from reading a file name as a pattern."""
    if path.startswith(":") or any(char in path for char in "*?[\\"):
        return f":(literal){path}"
    return path


def paths_to_add(files: list[dict[str, Any]], status: dict[str, str]) -> list[str]:
    """Return the named paths with changes not yet in the index."""
    rels = dict.fromkeys(entry["rel"] for entry in files)
    return [rel for rel in rels if status.get(rel, "  ")[1] != " "]


def paths_to_unstage(added: list[str], status: dict[str, str]) -> list[str]:
    """Return the added paths that had nothing staged before the run."""
    return [rel for rel in added if status[rel][0] in " ?"]


def remote_repo(url: str) -> str | None:
    """Return OWNER/NAME from a remote or repo URL: its last two path segments."""
    match = REMOTE_REPO_RE.search(url.strip())
    return f"{match.group(1)}/{match.group(2)}" if match else None


def repo_from_rest(data: dict[str, Any]) -> dict[str, Any]:
    """Map a REST repository onto the fields ``gh repo view --json`` gives."""
    default = data.get("default_branch")
    return {
        "isFork": bool(data.get("fork")),
        "isArchived": bool(data.get("archived")),
        "url": data["html_url"],
        "defaultBranchRef": {"name": default} if default else None,
    }


def prs_from_rest(pulls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Map REST pull requests onto the fields ``gh pr list --json`` gives."""
    return [
        {
            "url": pull["html_url"],
            "isCrossRepository": ((pull.get("head") or {}).get("repo") or {}).get("full_name")
            != ((pull.get("base") or {}).get("repo") or {}).get("full_name"),
        }
        for pull in pulls
    ]


def build_create_argv(
    repo_url: str,
    branch: str,
    subject: str,
    body_file: str,
    draft: bool,
    base: str | None = None,
    rest: bool = False,
) -> list[str]:
    """Return the command that opens the pull request and prints its URL."""
    if rest:
        create = ["gh", "api", "--method", "POST", f"repos/{remote_repo(repo_url)}/pulls"]
        create += ["-f", f"title={subject}", "-f", f"head={branch}", "-f", f"base={base}"]
        create += ["-F", f"body=@{body_file}"]
        if draft:
            create += ["-F", "draft=true"]
        return [*create, "--jq", ".html_url"]
    create = ["gh", "pr", "create", "--repo", repo_url, "--head", branch]
    create += ["--title", subject, "--body-file", body_file]
    if draft:
        create.append("--draft")
    return create


def command_label(argv: list[str]) -> str:
    """Name a command in an error: its first words, without the arguments."""
    return shlex.join(argv[:5] if argv[:2] == ["gh", "api"] else argv[:3])


def build_commands(
    mode: str,
    branch: str,
    add: list[str],
    subject: str,
    message_file: str,
    body_file: str,
    repo_url: str,
    draft: bool,
    pr_exists: bool,
    base: str | None = None,
    rest: bool = False,
    commit: bool = True,
) -> list[list[str]]:
    """Return the git and gh commands of a run, in order."""
    commands = []
    if commit:
        if mode == "A":
            commands.append(["git", "switch", "-c", branch])
        if add:
            commands.append(["git", "add", "--", *map(literal_pathspec, add)])
        commands.append(["git", "commit", "-F", message_file])
    commands.append(["git", "push", "-u", "origin", branch])
    if not pr_exists:
        commands.append(build_create_argv(repo_url, branch, subject, body_file, draft, base, rest))
    return commands


# --- Gathering ------------------------------------------------------------


def empty_facts() -> dict[str, Any]:
    """Return the facts of a directory nothing is known about."""
    return {
        "errors": [],
        "in_work_tree": False,
        "root": None,
        "current": None,
        "default": None,
        "has_origin": False,
        "owned": False,
        "is_fork": False,
        "repo_url": None,
        "operation": None,
        "files": [],
        "status": {},
        "branch_valid": False,
        "branch_local": False,
        "branch_remote": False,
        "behind": False,
        "ahead": 0,
        "head": None,
        "remote_head": None,
        "remote_diverged": False,
        "pr_url": None,
        "message": None,
        "pr_body": None,
    }


def origin_owner(url: str) -> str | None:
    """Return the GitHub owner named in an origin remote URL, or None."""
    match = GITHUB_REMOTE_OWNER_RE.match(url.strip()) or LOCAL_PROXY_OWNER_RE.match(url.strip())
    return match.group(1) if match else None


def gh_read(args: list[str], root: str, facts: dict[str, Any]) -> Any:
    """Run a read-only gh command for JSON; record a failure as a reason."""
    result = run_gh(args, root)
    if result.returncode == 0:
        try:
            return json.loads(result.stdout)
        except json.JSONDecodeError:
            pass
    facts["errors"].append(f"gh {' '.join(args[:2])} failed: {error_text(result)}")
    return None


def gather(args: argparse.Namespace) -> dict[str, Any]:
    """Collect everything the decisions need, using read-only commands."""
    facts = empty_facts()
    facts["message"] = read_text_file(args.message_file)
    facts["pr_body"] = read_text_file(args.pr_body_file)
    root = git_value(["rev-parse", "--show-toplevel"])
    if not root:
        facts["files"] = [{"given": f, "rel": f, "outside": False} for f in args.files]
        return facts
    facts.update(in_work_tree=True, root=root)
    facts["files"] = [resolve_file(given, root) for given in args.files]
    facts["current"] = git_value(["symbolic-ref", "--quiet", "--short", "HEAD"], root)

    status = run_git(
        ["--no-optional-locks", "status", "--porcelain=v1", "-z", "--no-renames", "-uall"], root
    )
    if status.returncode != 0:
        facts["errors"].append(f"git status failed: {error_text(status)}")
    facts["status"] = parse_status(status.stdout)
    for name in OPERATION_HEADS:
        if git_value(["rev-parse", "--verify", "--quiet", name], root):
            facts["operation"] = name

    origin = git_value(["remote", "get-url", "origin"], root)
    if not origin:
        return facts
    facts["has_origin"] = True
    owner = origin_owner(origin) or ""
    facts["owned"] = owner.lower() == args.owner.lower()

    repo, error = read_repo(origin, root)
    if repo is None:
        facts["errors"].append(error)
        return facts
    facts["is_fork"] = repo["isFork"]
    facts["repo_url"] = repo["url"]
    facts["default"] = (repo.get("defaultBranchRef") or {}).get("name")
    if not facts["default"]:
        facts["errors"].append("origin has no default branch")
        return facts
    gather_branches(args, root, facts)
    return facts


def gather_branches(args: argparse.Namespace, root: str, facts: dict[str, Any]) -> None:
    """Add the facts about the target branch and the default branch."""
    default = facts["default"]
    mode = choose_mode(facts["current"], default)
    if mode is None:
        return
    default_ref = f"refs/heads/{default}"
    refs = [default_ref]
    if mode == "A" and args.branch:
        valid = run_git(["check-ref-format", "--branch", args.branch], root)
        facts["branch_valid"] = valid.returncode == 0
        local = f"refs/heads/{args.branch}"
        exists = run_git(["show-ref", "--verify", "--quiet", local], root)
        facts["branch_local"] = exists.returncode == 0
        refs.append(local)
    current_ref = f"refs/heads/{facts['current']}"
    if mode == "B":
        refs.append(current_ref)

    remote = run_git(["ls-remote", "origin", *refs], root)
    if remote.returncode != 0:
        facts["errors"].append(f"git ls-remote origin failed: {error_text(remote)}")
        return
    shas = parse_ls_remote(remote.stdout)
    if mode == "A":
        facts["branch_remote"] = f"refs/heads/{args.branch}" in shas
    if default_ref in shas:
        ancestor = run_git(["merge-base", "--is-ancestor", shas[default_ref], "HEAD"], root)
        facts["behind"] = ancestor.returncode != 0
    ahead = git_value(["rev-list", "--count", f"refs/remotes/origin/{default}..HEAD"], root)
    facts["ahead"] = int(ahead or 0)

    if mode == "B":
        facts["head"] = git_value(["rev-parse", "HEAD"], root)
        facts["remote_head"] = shas.get(current_ref)
        if facts["remote_head"] and facts["remote_head"] != facts["head"]:
            # Also true when the remote commit was never fetched.
            reached = run_git(["merge-base", "--is-ancestor", facts["remote_head"], "HEAD"], root)
            facts["remote_diverged"] = reached.returncode != 0
        if rest_mode():
            slug = remote_repo(facts["repo_url"]) or ""
            head = f"{slug.split('/')[0]}:{facts['current']}"
            pulls = gh_read(["api", f"repos/{slug}/pulls?head={head}&state=open"], root, facts)
            prs = prs_from_rest(pulls or [])
        else:
            prs = gh_read(
                [
                    *("pr", "list", "--repo", facts["repo_url"], "--head", facts["current"]),
                    *("--state", "open", "--json", "url,isCrossRepository"),
                ],
                root,
                facts,
            )
        own = [pr for pr in prs or [] if not pr.get("isCrossRepository")]
        if own:
            facts["pr_url"] = own[0]["url"]
            facts["ahead"] = 0  # an open pull request already carries them


# --- Orchestration --------------------------------------------------------


def new_result() -> dict[str, Any]:
    """Return an empty result record."""
    return {
        "outcome": None,
        "branch": None,
        "files": [],
        "subject": None,
        "pr_url": None,
        "reasons": [],
        "notes": [],
        "commands": [],
        "error": None,
        "left_behind": None,
    }


def roll_back(plan: dict[str, Any], added: list[str]) -> str:
    """Undo a run whose commit was never made; describe what is left."""
    root, branch, default = plan["root"], plan["branch"], plan["default"]
    steps = []
    unstage = paths_to_unstage(added, plan["status"])
    if unstage:
        steps.append(["restore", "--staged", "--", *map(literal_pathspec, unstage)])
    if plan["mode"] == "A":
        steps.append(["switch", default])
        steps.append(["branch", "-d", branch])
    for step in steps:
        result = run_git(step, root)
        if result.returncode != 0:
            return (
                f"cleanup stopped at 'git {shlex.join(step)}': {error_text(result)}; "
                f"no commit was made, but check the current branch, the index, and {branch}"
            )
    kept = [rel for rel in added if rel not in unstage]
    if kept:
        return f"no commit was made; still staged, as some of it was before: {', '.join(kept)}"
    return "nothing was left behind"


def perform(plan: dict[str, Any], result: dict[str, Any]) -> None:
    """Run the planned commands, stopping at the first failure."""
    root, branch = plan["root"], plan["branch"]
    added: list[str] = []
    committed = pushed = False
    for argv in plan["commands"]:
        program, action = argv[0], argv[1]
        done = (run_git if program == "git" else run_gh)(argv[1:], root)
        if done.returncode != 0:
            result["outcome"] = "FAILED"
            result["error"] = f"{command_label(argv)}: {error_text(done)}"
            if pushed and not plan.get("commit", True):
                left = f"pushed to origin/{branch}; no pull request was opened"
            elif pushed:
                left = f"committed and pushed to origin/{branch}; no pull request was opened"
            elif committed:
                left = f"the commit is on local branch {branch} (checked out) and was not pushed"
            elif action == "switch":
                left = "nothing was left behind"
            else:
                left = roll_back(plan, added)
            result["left_behind"] = left
            return

        if action == "add":
            added = plan["add"]
        elif action == "commit":
            committed = True
        elif action == "push":
            pushed = True
        elif program == "gh":
            lines = done.stdout.strip().splitlines()
            result["pr_url"] = lines[-1] if lines else None

    result["outcome"] = "UPDATED" if plan["pr_exists"] else "OPENED"


def run(args: argparse.Namespace) -> dict[str, Any]:
    """Gather, decide, and (with --apply) act; return the result record."""
    result = new_result()
    facts = gather(args)
    house = not args.no_house_rules
    mode = choose_mode(facts["current"], facts["default"])
    branch = target_branch(mode, facts["current"], args.branch)
    no_commit = args.no_commit
    extra_types = tuple(args.type)
    title = (args.title or "") if no_commit else None
    subject = commit_subject(title if no_commit else facts["message"] or "")
    result.update(
        branch=branch or args.branch,
        files=list(dict.fromkeys(entry["rel"] for entry in facts["files"])),
        subject=subject or None,
        pr_url=facts["pr_url"],
        reasons=[
            *option_reasons(no_commit, args.title, args.message_file, args.files, extra_types),
            *evaluate(facts, args.branch, house, title, extra_types),
        ],
        notes=build_notes(facts, mode, house, args.draft, no_commit),
    )
    if rest_mode():
        result["notes"].insert(0, REST_NOTE)
    if result["reasons"]:
        result["outcome"] = "BLOCKED"
        return result

    add = paths_to_add(facts["files"], facts["status"])
    pr_exists = facts["pr_url"] is not None
    commands = build_commands(
        mode,
        branch,
        add,
        subject,
        os.path.abspath(args.message_file or ""),  # noqa: PTH100 - collapses ".."
        os.path.abspath(args.pr_body_file),  # noqa: PTH100 - collapses ".."
        facts["repo_url"],
        args.draft,
        pr_exists,
        facts["default"],
        rest_mode(),
        not no_commit,
    )
    result["commands"] = [shlex.join(argv) for argv in commands]
    if not args.apply:
        result["outcome"] = "WOULD_UPDATE" if pr_exists else "WOULD_OPEN"
        return result

    signing = None if no_commit else preflight_signing(facts["root"])
    if signing is not None:
        result["outcome"] = "BLOCKED"
        result["reasons"] = [f"commit signing is configured but failed: {signing}"]
        return result
    plan = {
        "mode": mode,
        "root": facts["root"],
        "branch": branch,
        "default": facts["default"],
        "status": facts["status"],
        "add": add,
        "commands": commands,
        "pr_exists": pr_exists,
        "commit": not no_commit,
    }
    perform(plan, result)
    return result


# --- Reporting ------------------------------------------------------------


def format_report(result: dict[str, Any]) -> str:
    """Render the human-readable report."""
    outcome = result["outcome"]
    lines = [outcome]
    if result["pr_url"]:
        lines.append(f"  {result['pr_url']}")
    if outcome != "BLOCKED":
        lines.append(f"  branch: {result['branch']}")
        if result["files"]:
            lines.append(f"  files: {', '.join(result['files'])}")
        lines.append(f"  subject: {result['subject']}")
    lines.extend(f"  blocked: {reason}" for reason in result["reasons"])
    lines.extend(f"  note: {note}" for note in result["notes"])
    if outcome.startswith("WOULD_"):
        lines.extend(f"  would run: {command}" for command in result["commands"])
    if result["error"]:
        lines.append(f"  error: {result['error']}")
    if result["left_behind"]:
        lines.append(f"  left behind: {result['left_behind']}")
    return "\n".join(lines)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description=(
            "Commit named files, push them, and open a GitHub pull request; "
            "or, with --no-commit, push the commits already made and open it."
        ),
        epilog="Exit codes: 0 done or dry run, 2 BLOCKED, 1 FAILED.",
    )
    parser.add_argument(
        "files",
        nargs="*",
        metavar="FILE",
        help="Modified, new, or deleted files to commit; nothing else is staged.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Commit, push, and open the pull request (default: dry run).",
    )
    parser.add_argument(
        "--branch",
        metavar="NAME",
        help="New branch name; required on the default branch, else omit.",
    )
    parser.add_argument(
        "--message-file",
        metavar="PATH",
        help="Commit message: subject (also the PR title), blank line, body. "
        "Required unless --no-commit.",
    )
    parser.add_argument(
        "--no-commit",
        action="store_true",
        help="Make no commit: push the current branch's commits and open the pull request. "
        "Takes --title instead of FILE and --message-file.",
    )
    parser.add_argument(
        "--title",
        metavar="TEXT",
        help="Pull request title; only with --no-commit.",
    )
    parser.add_argument(
        "--pr-body-file",
        required=True,
        metavar="PATH",
        help="Pull request description in Markdown.",
    )
    parser.add_argument("--draft", action="store_true", help="Open the pull request as a draft.")
    parser.add_argument(
        "--no-house-rules",
        action="store_true",
        help="Skip the branch name and commit subject format checks.",
    )
    parser.add_argument(
        "--type",
        action="append",
        default=[],
        metavar="NAME",
        help="A commit type the repo's own rules add to the house list, such as 'post'; "
        "repeat for more.",
    )
    parser.add_argument(
        "--owner",
        default="ryanspletzer",
        help="Owner whose repos get the house-rule checks (default: ryanspletzer).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit one JSON object instead of a human-readable report.",
    )
    return parser.parse_intermixed_args(argv)


def main() -> None:
    """Entry point: run once and report."""
    args = parse_args()
    result = run(args)
    print(json.dumps(result, indent=2) if args.json else format_report(result))
    sys.exit(EXIT_CODES[result["outcome"]])


if __name__ == "__main__":
    main()
