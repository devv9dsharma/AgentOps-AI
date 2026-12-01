import multiprocessing
import time
from pathlib import Path

import duckdb

from .contracts import Aggregate, Message, Plan, Value

GROUPS = {None: "NULL", "region": "region", "channel": "channel", "month": "month"}
FILTERS = ("region", "channel", "month")
SELECT = "SELECT {bucket} AS bucket, COALESCE(SUM(amount_cents), 0), COUNT(*) FROM sales WHERE {filters}"


class PreparedQuery(Message):
    template_id: str
    sql: str
    parameters: tuple[str, ...]


class QueryFailure(Exception):
    """The read-only worker could not return a complete result."""


class DeadlineExceeded(Exception):
    """A request ran out of time."""


def prepare(plan: Plan, catalog: dict) -> PreparedQuery:
    if plan.group_by is not None and plan.group_by not in catalog["metrics"][plan.metric]["dimensions"]:
        raise ValueError("Grouping is outside the metric allowlist")
    scope = plan.scope.model_dump(exclude_none=True)
    if not set(scope).issubset(catalog["filters"]):
        raise ValueError("Filters are outside the catalog allowlist")
    fields = [field for field in FILTERS if field in scope]
    clauses = " AND ".join(f"{field} = ?" for field in fields) or "TRUE"
    sql = SELECT.format(bucket=GROUPS[plan.group_by], filters=clauses)
    if plan.group_by:
        sql += " GROUP BY 1 ORDER BY 1"
    return PreparedQuery(template_id="/".join((plan.group_by or "total", "+".join(fields) or "all")),
                         sql=sql, parameters=tuple(scope[field] for field in fields))


def read_aggregates(path: Path, query: PreparedQuery) -> list[Aggregate]:
    config = {"threads": "1", "memory_limit": "128MB", "enable_external_access": "false",
              "autoload_known_extensions": "false", "autoinstall_known_extensions": "false",
              "max_temp_directory_size": "0B"}
    with duckdb.connect(str(path), read_only=True, config=config) as db:
        rows = db.execute(query.sql, query.parameters).fetchall()
    return [Aggregate(bucket=bucket, cents=cents, orders=orders) for bucket, cents, orders in rows]


def _query_worker(send, path: Path, query: PreparedQuery) -> None:
    with send:
        try:
            rows = read_aggregates(path, query)
        except (duckdb.Error, OSError, ValueError) as exc:
            send.send(("error", type(exc).__name__))
        else:
            send.send(("ok", rows))


class QueryAgent:
    def execute(self, path: Path, query: PreparedQuery, deadline: float) -> list[Aggregate]:
        if deadline <= time.monotonic():
            raise DeadlineExceeded
        context = multiprocessing.get_context("spawn")
        receive, send = context.Pipe(duplex=False)
        worker = context.Process(target=_query_worker, args=(send, path, query), daemon=True)
        with receive, send:
            try:
                worker.start()
                send.close()
                if not receive.poll(max(0, deadline - time.monotonic())):
                    raise DeadlineExceeded
                try:
                    state, result = receive.recv()
                except EOFError as exc:
                    raise QueryFailure("Worker exited without a result") from exc
                if state != "ok":
                    raise QueryFailure(result)
                return result
            except OSError as exc:
                raise QueryFailure(type(exc).__name__) from exc
            finally:
                if worker.pid is not None:
                    worker.join(0 if time.monotonic() >= deadline else 0.025)
                    if worker.is_alive():
                        worker.terminate()
                        worker.join(0.15)
                    if worker.is_alive():
                        worker.kill()
                        worker.join()
                worker.close()


def render(plan: Plan, aggregates: list[Aggregate]) -> list[Value]:
    output = []
    for row in aggregates:
        if plan.metric == "orders":
            value = str(row.orders)
        elif plan.metric == "aov" and row.orders == 0:
            value = None
        else:
            cents = row.cents
            if plan.metric == "aov":
                quotient, remainder = divmod(cents, row.orders)
                cents = quotient + int(2 * remainder >= row.orders)
            dollars, fractional = divmod(cents, 100)
            value = f"{dollars}.{fractional:02d}"
        output.append(Value(bucket=row.bucket, value=value, orders=row.orders))
    return output
