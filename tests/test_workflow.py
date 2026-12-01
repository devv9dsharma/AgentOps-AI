import json
import subprocess
import sys
import time

import pytest

from agentops.contracts import Plan, Scope
from agentops.fixture import create_fixture
from agentops.orchestrator import Orchestrator
from agentops.planner import Planner
from agentops.query import DeadlineExceeded, QueryAgent, QueryFailure, prepare, read_aggregates
from agentops.verifier import Verifier


@pytest.fixture
def tiny(tmp_path):
    return create_fixture(tmp_path / "tiny", 1729, 8, tiny=True)


@pytest.mark.parametrize(("question", "status", "reason"), [
    ("Show me sales", "clarification", "ambiguous_metric"),
    ("revenue by customer", "refused", "invalid_dimension"),
    ("revenue in 2024", "refused", "unsupported_scope"),
    ("profit", "refused", "unsupported_intent"),
    ("orders in north in south", "clarification", "multiple_scopes"),
    ("aov; select * from sales", "refused", "unsupported_intent"),
    ("revenue in north; drop table sales", "refused", "unsupported_scope"),
    (" " * 300 + "orders", "refused", "invalid_question"),
])
def test_planner_declines_with_specific_reason(tiny, question, status, reason):
    decision = Planner(tiny.catalog).plan(question)
    assert (decision.status, decision.reason, decision.plan) == (status, reason, None)


def test_typed_plan_and_bound_parameters(tiny):
    plan = Planner(tiny.catalog).plan("Please report the gross sales for north during January 2025 via web by month.").plan
    assert plan == Plan(metric="revenue", group_by="month", scope=Scope(region="north", month="2025-01", channel="web"))
    query = prepare(plan, tiny.catalog)
    assert query.parameters == ("north", "web", "2025-01")
    assert query.sql.count("?") == 3
    assert all(value not in query.sql for value in query.parameters)
    with pytest.raises(ValueError):
        Scope(region="north' OR TRUE")
    row, = read_aggregates(tiny.path / "sales.duckdb", query)
    assert (row.cents, row.orders) == (2001, 2)


def test_normal_cli_and_persisted_trace(tmp_path, tiny):
    audit = tmp_path / "audit.sqlite3"
    result = subprocess.check_output([
        sys.executable, "-m", "agentops", "ask", "--fixture", str(tiny.path), "--audit", str(audit),
        "What was average spend per order for north in January 2025?",
    ])
    answer = json.loads(result)
    assert answer["status"] == "answered"
    assert answer["values"] == [{"bucket": None, "value": "10.01", "orders": 2}]
    trace = json.loads(subprocess.check_output([
        sys.executable, "-m", "agentops", "trace", "--audit", str(audit), answer["correlation_id"],
    ]))
    assert [event["phase"] for event in trace] == [
        "request", "planner", "query_call", "query_result", "verifier_call", "verifier_result", "terminal",
    ]
    assert trace[0]["detail"]["input_sha256"] == tiny.manifest["sha256"]
    assert trace[-1]["detail"] == answer


def test_zero_denominator_and_grouped_no_rows(tmp_path, tiny):
    service = Orchestrator(tiny, tmp_path / "audit.sqlite3")
    answer = service.ask("aov for south via partner")
    assert answer.status == "undefined"
    assert answer.reason == "zero_orders"
    assert answer.values[0].value is None
    assert answer.values[0].orders == 0
    grouped = service.ask("orders by month for south via partner")
    assert grouped.status == "answered"
    assert grouped.values == []


class DriftQuery:
    def __init__(self, mismatches):
        self.mismatches = mismatches

    def execute(self, path, query, deadline):
        rows = read_aggregates(path, query)
        if self.mismatches:
            self.mismatches -= 1
            rows[0] = rows[0].model_copy(update={"cents": rows[0].cents + 1})
        return rows


@pytest.mark.parametrize(("mismatches", "status", "reason"), [
    (1, "answered", "verified"),
    (2, "stopped", "retry_budget_exhausted"),
])
def test_verifier_disagreement_and_retry_budget(tmp_path, tiny, mismatches, status, reason):
    service = Orchestrator(tiny, tmp_path / "audit.sqlite3", query=DriftQuery(mismatches))
    answer = service.ask("orders")
    assert (answer.status, answer.reason, answer.attempts) == (status, reason, 2)
    trace = service.audit.trace(answer.correlation_id)
    assert sum(event["phase"] == "query_call" for event in trace) == 2
    assert sum(event["phase"] == "retry" for event in trace) == 1
    disagreements = [e for e in trace if e["phase"] == "verifier_result" and not e["detail"]["matches"]]
    assert len(disagreements) == mismatches
    assert disagreements[0]["detail"]["reason"] == "aggregate_mismatch"
    if status == "stopped":
        assert answer.values == []


def test_live_worker_timeout_and_terminal_audit(tmp_path, tiny):
    query = prepare(Plan(metric="orders"), tiny.catalog)
    with pytest.raises(DeadlineExceeded):
        QueryAgent().execute(tiny.path / "sales.duckdb", query, time.monotonic() + 0.01)
    service = Orchestrator(tiny, tmp_path / "audit.sqlite3", timeout=0.01)
    answer = service.ask("orders")
    assert (answer.status, answer.reason, answer.attempts) == ("timeout", "deadline_exceeded", 1)
    assert service.audit.trace(answer.correlation_id)[-2]["phase"] == "query_error"


def test_missing_database_fails_in_worker(tiny):
    query = prepare(Plan(metric="orders"), tiny.catalog)
    with pytest.raises(QueryFailure):
        QueryAgent().execute(tiny.path / "missing.duckdb", query, time.monotonic() + 3)


def test_verifier_detects_a_corrupted_display_value(tiny):
    plan = Plan(metric="orders")
    raw = read_aggregates(tiny.path / "sales.duckdb", prepare(plan, tiny.catalog))
    result = Verifier().verify(tiny.path / "sales.csv", plan, raw, [], time.monotonic() + 3)
    assert (result.matches, result.reason) == (False, "presentation_mismatch")
