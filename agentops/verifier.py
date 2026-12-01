import hashlib
import json
import time
from pathlib import Path

from .contracts import Aggregate, Message, Plan, Value
from .oracle import scan, values
from .query import DeadlineExceeded


class Verification(Message):
    matches: bool
    reason: str
    reference_sha256: str
    bucket_count: int
    order_count: int


class Verifier:
    def verify(self, path: Path, plan: Plan, aggregates: list[Aggregate],
               rendered: list[Value], deadline: float) -> Verification:
        def check_deadline() -> None:
            if time.monotonic() >= deadline:
                raise DeadlineExceeded

        check_deadline()
        reference = scan(path, plan, check_deadline)
        reference_values = values(plan, reference)
        check_deadline()
        raw_agrees = reference == aggregates
        matches = raw_agrees and reference_values == rendered
        witness = {
            "aggregates": [row.model_dump() for row in reference],
            "values": [row.model_dump() for row in reference_values],
        }
        return Verification(
            matches=matches,
            reason="agreed" if matches else "presentation_mismatch" if raw_agrees else "aggregate_mismatch",
            reference_sha256=hashlib.sha256(json.dumps(witness, sort_keys=True).encode()).hexdigest(),
            bucket_count=len(reference), order_count=sum(row.orders for row in reference),
        )
