import math
import time
from pathlib import Path
from uuid import uuid4

from .audit import AuditLog
from .contracts import Answer, Status
from .fixture import Fixture
from .planner import Planner
from .query import DeadlineExceeded, QueryAgent, QueryFailure, prepare, render
from .verifier import Verifier


class Orchestrator:
    def __init__(self, fixture: Fixture, audit_path: Path, timeout: float = 3.0, max_attempts: int = 2,
                 query: QueryAgent | None = None, verifier: Verifier | None = None):
        if not math.isfinite(timeout) or not 0 < timeout <= 30 or not 1 <= max_attempts <= 3:
            raise ValueError("Use a timeout in (0, 30] seconds and 1–3 attempts")
        if audit_path.resolve().is_relative_to(fixture.path):
            raise ValueError("Put the audit database outside the fixture directory")
        self.fixture = fixture
        self.audit = AuditLog(audit_path)
        self.planner = Planner(fixture.catalog)
        self.query = query or QueryAgent()
        self.verifier = verifier or Verifier()
        self.timeout = timeout
        self.max_attempts = max_attempts

    def ask(self, question: str) -> Answer:
        correlation_id = str(uuid4())
        deadline = time.monotonic() + self.timeout
        sequence = 0
        attempt = 0
        plan = None

        def record(phase: str, detail: dict) -> None:
            nonlocal sequence
            sequence += 1
            self.audit.append(correlation_id, sequence, phase, attempt, detail)

        def finish(status: Status, reason: str, message: str, **result) -> Answer:
            answer = Answer(correlation_id=correlation_id, status=status, reason=reason, message=message,
                            plan=plan, attempts=attempt, **result)
            record("terminal", answer.model_dump(mode="json"))
            return answer

        record("request", {
            "question": question[:300], "question_length": len(question),
            "fixture_id": self.fixture.manifest["fixture_id"],
            "catalog_version": self.fixture.manifest["catalog_version"],
            "input_sha256": self.fixture.manifest["sha256"],
            "timeout_seconds": self.timeout, "max_attempts": self.max_attempts,
        })
        decision = self.planner.plan(question)
        plan = decision.plan
        record("planner", decision.model_dump(mode="json"))
        if decision.status is not None:
            return finish(decision.status, decision.reason, decision.message)

        template = prepare(plan, self.fixture.catalog)
        for attempt in range(1, self.max_attempts + 1):
            phase = "query"
            try:
                record("query_call", template.model_dump(mode="json"))
                aggregates = self.query.execute(self.fixture.path / "sales.duckdb", template, deadline)
                record("query_result", {"aggregates": [row.model_dump() for row in aggregates]})
                results = render(plan, aggregates)
                phase = "verifier"
                record("verifier_call", {"reference": "Python CSV scan", "plan": plan.model_dump(mode="json")})
                verification = self.verifier.verify(self.fixture.path / "sales.csv", plan, aggregates, results, deadline)
                if time.monotonic() >= deadline:
                    raise DeadlineExceeded
            except DeadlineExceeded:
                record(f"{phase}_error", {"reason": "deadline_exceeded"})
                return finish("timeout", "deadline_exceeded", "The request ran out of time.")
            except (QueryFailure, OSError, ValueError) as exc:
                record(f"{phase}_error", {"reason": type(exc).__name__})
                return finish("stopped", f"{phase}_failure", "A tool failed before the result could be verified.")

            record("verifier_result", verification.model_dump())
            if verification.matches:
                unit = self.fixture.catalog["metrics"][plan.metric]["unit"]
                if any(row.value is None for row in results):
                    return finish("undefined", "zero_orders", "Average order value is undefined for zero orders.",
                                  values=results, unit=unit)
                return finish("answered", "verified", "Verified against the source facts.",
                              values=results, unit=unit)
            if attempt < self.max_attempts:
                record("retry", {"reason": verification.reason, "remaining_attempts": self.max_attempts - attempt})
        return finish("stopped", "retry_budget_exhausted", "The query and verifier disagreed on every allowed attempt.")
