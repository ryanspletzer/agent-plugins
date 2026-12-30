"""Property tests for check-dependabot-prs: reading a PR body and deciding its verdict."""

import importlib.util
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "plugins/dep-hygiene/skills/check-dependabot-prs/scripts/check_dependabot_prs.py"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_dependabot_prs_props", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check = load()

# --- parse_updates ------------------------------------------------------------

OWNERS = st.from_regex(r"[A-Za-z0-9][A-Za-z0-9-]{0,8}", fullmatch=True)
NAMES = st.from_regex(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,10}", fullmatch=True)
SUBPATHS = st.sampled_from(["", "/init", "/upload-sarif", "/.github/workflows/ci.yml"])
VERSIONS = st.one_of(
    st.sampled_from(["4", "v5", "4.1.0", "v4.2.1", "v2.0.0-rc.1", "2026.11.3"]),
    st.from_regex(r"[0-9a-f]{40}", fullmatch=True),
    st.from_regex(r"[0-9a-f]{7}", fullmatch=True),
)
# Lines that mention an update without being one Dependabot wrote at the start of a line.
NOISE = st.sampled_from(
    [
        "",
        "Release notes",
        "Bumps the actions group with 2 updates:",
        "<li>Updates `other/quoted` from 1 to 2</li>",
        "<p>Bumps [other/quoted](https://github.com/other/quoted) from 1 to 2.</p>",
        "    Updates `other/indented` from 1 to 2",
        "> Bumps `other/replied` from 1 to 2",
        "Updates other/unquoted from 1 to 2",
        "Dependabot will resolve any conflicts with this PR.",
    ]
)


@st.composite
def update_lines(draw: st.DrawFn) -> tuple[str, tuple[str, str]]:
    """A line Dependabot writes for one update, and the (repo, version) it bumps to."""
    repo = f"{draw(OWNERS)}/{draw(NAMES)}"
    name = repo + draw(SUBPATHS)
    old, new = draw(VERSIONS), draw(VERSIONS)
    line = draw(
        st.sampled_from(
            [
                f"Updates `{name}` from {old} to {new}",
                f"Bumps `{name}` from {old} to {new}.",
                f"Bumps [{name}](https://github.com/{repo}) from {old} to {new}.",
                f"Updates [{name}](https://github.com/{repo}) from {old} to {new}",
            ]
        )
    )
    return line, (repo, new)


@given(
    st.lists(st.one_of(update_lines(), NOISE), max_size=10),
    st.sampled_from(["\n", "\r\n", "\n\n"]),
)
def test_parse_updates_finds_dependabots_own_lines_and_nothing_else(
    lines: list[tuple[str, tuple[str, str]] | str], newline: str
) -> None:
    body = newline.join(line if isinstance(line, str) else line[0] for line in lines)
    expected: list[tuple[str, str]] = []
    for line in lines:
        if not isinstance(line, str) and line[1] not in expected:
            expected.append(line[1])
    assert check.parse_updates(body) == expected


@given(st.one_of(st.none(), st.text(max_size=120)))
def test_parse_updates_never_raises(body: str | None) -> None:
    for repo, version in check.parse_updates(body):
        assert repo.count("/") == 1
        assert version


# --- verdict ------------------------------------------------------------------

CHECK_RUNS = st.fixed_dictionaries(
    {
        "__typename": st.just("CheckRun"),
        "name": st.sampled_from(["ci", "lint", "test (3.14)"]),
        "conclusion": st.sampled_from(
            [
                None,
                "SUCCESS",
                "NEUTRAL",
                "SKIPPED",
                "FAILURE",
                "TIMED_OUT",
                "CANCELLED",
                "ACTION_REQUIRED",
                "STARTUP_FAILURE",
            ]
        ),
    }
)
STATUS_CONTEXTS = st.fixed_dictionaries(
    {
        "__typename": st.just("StatusContext"),
        "context": st.sampled_from(["codecov/patch", "deploy"]),
        "state": st.sampled_from(["SUCCESS", "PENDING", "EXPECTED", "FAILURE", "ERROR"]),
    }
)
ROLLUPS = st.one_of(
    st.none(),
    st.fixed_dictionaries(
        {
            "state": st.sampled_from(["SUCCESS", "PENDING", "EXPECTED", "FAILURE", "ERROR"]),
            "contexts": st.fixed_dictionaries(
                {"nodes": st.lists(st.one_of(CHECK_RUNS, STATUS_CONTEXTS), max_size=4)}
            ),
        }
    ),
)
PULLS = st.fixed_dictionaries(
    {
        "isDraft": st.booleans(),
        "mergeable": st.sampled_from(["MERGEABLE", "CONFLICTING", "UNKNOWN"]),
        "mergeStateStatus": st.sampled_from(
            ["CLEAN", "DIRTY", "BEHIND", "BLOCKED", "UNSTABLE", "HAS_HOOKS", "UNKNOWN"]
        ),
        "reviewDecision": st.sampled_from(
            [None, "APPROVED", "CHANGES_REQUESTED", "REVIEW_REQUIRED"]
        ),
        "commits": st.one_of(
            st.just({"nodes": []}),
            ROLLUPS.map(lambda rollup: {"nodes": [{"commit": {"statusCheckRollup": rollup}}]}),
        ),
    }
)
BLOCKER = {
    "dependency": "a/b",
    "version": "1",
    "released_at": None,
    "eligible_at": None,
    "reason": "release date unknown",
}
BLOCKERS = st.sampled_from([(), (BLOCKER,), (BLOCKER, BLOCKER)])

Pull = dict[str, Any]


def rollup_of(pr: Pull) -> dict[str, Any] | None:
    nodes = pr["commits"]["nodes"]
    return nodes[0]["commit"]["statusCheckRollup"] if nodes else None


def failed(pr: Pull) -> list[str]:
    """Names of the checks that failed, read off the generated pull request."""
    rollup = rollup_of(pr)
    names = []
    for node in rollup["contexts"]["nodes"] if rollup else []:
        if node["__typename"] == "CheckRun":
            if node["conclusion"] in {
                "FAILURE",
                "TIMED_OUT",
                "CANCELLED",
                "ACTION_REQUIRED",
                "STARTUP_FAILURE",
            }:
                names.append(node["name"])
        elif node["state"] in {"FAILURE", "ERROR"}:
            names.append(node["context"])
    return names


def state(pr: Pull) -> str | None:
    rollup = rollup_of(pr)
    return rollup["state"] if rollup else None


# What makes each verdict apply, on its own; the order they are tried in is
# the script's documented VERDICT_PRECEDENCE, not this table's.
APPLIES: dict[str, Callable[[Pull, bool], bool]] = {
    "READY": lambda pr, blocked: True,
    "COOLING_DOWN": lambda pr, blocked: blocked,
    "UNKNOWN": lambda pr, blocked: pr["mergeable"] == "UNKNOWN",
    "BEHIND_BASE": lambda pr, blocked: pr["mergeStateStatus"] == "BEHIND",
    "NEEDS_APPROVAL": lambda pr, blocked: pr["reviewDecision"] == "REVIEW_REQUIRED",
    "CHANGES_REQUESTED": lambda pr, blocked: pr["reviewDecision"] == "CHANGES_REQUESTED",
    "CHECKS_PENDING": lambda pr, blocked: state(pr) in {"PENDING", "EXPECTED"},
    "CHECKS_FAILING": lambda pr, blocked: state(pr) in {"FAILURE", "ERROR"} or bool(failed(pr)),
    "CONFLICTS": lambda pr, blocked: (
        pr["mergeable"] == "CONFLICTING" or pr["mergeStateStatus"] == "DIRTY"
    ),
    "DRAFT": lambda pr, blocked: pr["isDraft"],
}


@settings(max_examples=500)
@given(PULLS, BLOCKERS)
def test_the_verdict_is_the_first_in_the_documented_order_that_applies(
    pr: Pull, blockers: tuple[dict[str, Any], ...]
) -> None:
    assert set(APPLIES) == set(check.VERDICT_PRECEDENCE)
    expected = next(name for name in check.VERDICT_PRECEDENCE if APPLIES[name](pr, bool(blockers)))
    verdict, names = check.verdict(pr, blockers)
    assert verdict == expected
    assert names == (failed(pr) if verdict == "CHECKS_FAILING" else [])


@settings(max_examples=500)
@given(PULLS, BLOCKERS)
def test_ready_means_nothing_stands_in_the_way(
    pr: Pull, blockers: tuple[dict[str, Any], ...]
) -> None:
    """READY is what merge-dependabot-prs merges, so it is spelled out apart from the order."""
    verdict, _ = check.verdict(pr, blockers)
    clear = (
        not pr["isDraft"]
        and pr["mergeable"] == "MERGEABLE"
        and pr["mergeStateStatus"] not in {"DIRTY", "BEHIND"}
        and pr["reviewDecision"] in {None, "APPROVED"}
        and state(pr) in {None, "SUCCESS"}
        and not failed(pr)
        and not blockers
    )
    assert (verdict == "READY") == clear


@given(PULLS, BLOCKERS.filter(bool))
def test_a_cooldown_blocker_only_ever_holds_back_a_ready_pull_request(
    pr: Pull, blockers: tuple[dict[str, Any], ...]
) -> None:
    unblocked = check.verdict(pr)
    blocked = check.verdict(pr, blockers)
    assert blocked == (("COOLING_DOWN", []) if unblocked[0] == "READY" else unblocked)
