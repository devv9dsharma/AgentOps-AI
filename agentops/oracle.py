"""Independent row scan over the source facts. This module does not issue SQL."""
import csv
from collections import defaultdict
from collections.abc import Callable
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from .contracts import Aggregate, Plan, Value


def scan(path: Path, plan: Plan, check_deadline: Callable[[], None] | None = None) -> list[Aggregate]:
    totals = defaultdict(int)
    counts = defaultdict(int)
    if plan.group_by is None:
        counts[None] = 0

    with path.open(encoding="utf-8", newline="") as stream:
        for index, fact in enumerate(csv.DictReader(stream)):
            if check_deadline and index % 256 == 0:
                check_deadline()
            if plan.scope.month and not fact["order_date"].startswith(plan.scope.month):
                continue
            if plan.scope.region and fact["region"] != plan.scope.region:
                continue
            if plan.scope.channel and fact["channel"] != plan.scope.channel:
                continue
            bucket = (
                fact["order_date"][:7] if plan.group_by == "month"
                else fact[plan.group_by] if plan.group_by else None
            )
            totals[bucket] += int(fact["amount_cents"])
            counts[bucket] += 1

    return [Aggregate(bucket=key, cents=totals[key], orders=counts[key]) for key in sorted(counts)]


def values(plan: Plan, aggregates: list[Aggregate]) -> list[Value]:
    result = []
    for row in aggregates:
        if plan.metric == "orders":
            value = str(row.orders)
        elif plan.metric == "aov" and row.orders == 0:
            value = None
        else:
            divisor = row.orders * 100 if plan.metric == "aov" else 100
            decimal = (Decimal(row.cents) / divisor).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            value = format(decimal, ".2f")
        result.append(Value(bucket=row.bucket, value=value, orders=row.orders))
    return result
