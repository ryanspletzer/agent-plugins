"""Property tests for the code scanning alert report script.

GitHub's alert objects are flattened, ranked, and ordered by pure functions;
these properties hold for every alert shape, including ones with fields
missing or null.
"""

import importlib.util
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

from hypothesis import given
from hypothesis import strategies as st

REPO = Path(__file__).resolve().parents[2]
SCRIPT = (
    REPO
    / "plugins/security-hygiene/skills/check-code-scanning-alerts/scripts"
    / "check_code_scanning_alerts.py"
)

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
SECURITY_LEVELS = ["critical", "high", "medium", "low"]
RULE_SEVERITIES = ["error", "warning", "note"]


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_code_scanning_alerts", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check = load()

text = st.text(max_size=20)
optional_text = st.none() | text
junk = st.none() | text | st.integers() | st.lists(text, max_size=2)


def maybe(strategy: st.SearchStrategy[Any]) -> st.SearchStrategy[Any]:
    """The value, or null, as GitHub sends for a field it has nothing for."""
    return st.none() | strategy


raw_alerts = st.fixed_dictionaries(
    {},
    optional={
        "number": maybe(st.integers(min_value=1, max_value=10_000)),
        "created_at": junk,
        "html_url": optional_text,
        "rule": maybe(
            st.fixed_dictionaries(
                {},
                optional={
                    "id": optional_text,
                    "description": optional_text,
                    "severity": maybe(st.sampled_from([*RULE_SEVERITIES, "none"]) | text),
                    "security_severity_level": maybe(st.sampled_from(SECURITY_LEVELS) | text),
                },
            )
        ),
        "tool": maybe(st.fixed_dictionaries({}, optional={"name": optional_text})),
        "most_recent_instance": maybe(
            st.fixed_dictionaries(
                {},
                optional={
                    "message": maybe(st.fixed_dictionaries({}, optional={"text": optional_text})),
                    "location": maybe(
                        st.fixed_dictionaries(
                            {},
                            optional={
                                "path": optional_text,
                                "start_line": maybe(st.integers(min_value=1)),
                            },
                        )
                    ),
                    "classifications": maybe(
                        st.lists(st.sampled_from(["test", "generated", "library"]), max_size=3)
                    ),
                },
            )
        ),
    },
)


@given(raw_alerts)
def test_any_alert_flattens_and_renders(alert: dict[str, Any]) -> None:
    record = check.normalize_alert("o/r", alert, NOW)

    assert record["severity"] in check.RANK
    assert record["age_days"] is None or record["age_days"] >= 0
    instance = alert.get("most_recent_instance") or {}
    assert record["in_tests"] == ("test" in (instance.get("classifications") or []))
    assert check.format_alert(record)[0].startswith(f"  #{record['number']}  {record['severity']}")


@given(st.sampled_from(SECURITY_LEVELS), maybe(st.sampled_from(RULE_SEVERITIES)))
def test_security_level_wins_over_rule_severity(level: str, severity: str | None) -> None:
    alert = {"rule": {"security_severity_level": level, "severity": severity}}
    assert check.severity_of(alert) == level


@given(st.sampled_from(SECURITY_LEVELS), st.sampled_from(RULE_SEVERITIES))
def test_every_security_level_outranks_every_rule_severity(level: str, severity: str) -> None:
    assert check.RANK[level] < check.RANK[severity] < check.RANK["unknown"]


@given(st.lists(raw_alerts, max_size=12))
def test_sort_keeps_every_alert_and_never_puts_a_lower_severity_first(
    alerts: list[dict[str, Any]],
) -> None:
    records = [check.normalize_alert("o/r", alert, NOW) for alert in alerts]

    ordered = check.sort_alerts(records)

    assert sorted(map(id, ordered)) == sorted(map(id, records))
    ranks = [check.RANK[record["severity"]] for record in ordered]
    assert ranks == sorted(ranks)


@given(st.lists(raw_alerts, max_size=12), st.sampled_from(check.SEVERITIES[:-1]))
def test_minimum_severity_keeps_exactly_the_alerts_at_or_above_it(
    alerts: list[dict[str, Any]], minimum: str
) -> None:
    records = [check.normalize_alert("o/r", alert, NOW) for alert in alerts]
    allowed = set(check.SEVERITIES[: check.SEVERITIES.index(minimum) + 1])

    kept = [record for record in records if check.keep(record, set(), minimum)]

    assert kept == [record for record in records if record["severity"] in allowed]
