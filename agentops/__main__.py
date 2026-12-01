import argparse
import json
from pathlib import Path

from .audit import AuditLog
from .contracts import Plan, Scope
from .fixture import Fixture, create_fixture
from .oracle import scan, values
from .orchestrator import Orchestrator
from .planner import EXAMPLES


def fixture_arg(command: argparse.ArgumentParser) -> None:
    command.add_argument("--fixture", type=Path, required=True)


def service_args(command: argparse.ArgumentParser) -> None:
    fixture_arg(command)
    command.add_argument("--audit", type=Path, required=True)
    command.add_argument("--timeout", type=float, default=3.0)
    command.add_argument("--max-attempts", type=int, default=2)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m agentops")
    commands = parser.add_subparsers(dest="command", required=True)
    fixture = commands.add_parser("fixture", help="Generate a deterministic sales fixture")
    fixture.add_argument("--output", type=Path, required=True)
    fixture.add_argument("--rows", type=int, default=24_000)
    fixture.add_argument("--seed", type=int, default=1729)
    fixture.add_argument("--tiny", action="store_true")

    baseline = commands.add_parser("baseline", help="Compute a result directly from the CSV")
    fixture_arg(baseline)
    baseline.add_argument("--metric", choices=["revenue", "orders", "aov"], required=True)
    baseline.add_argument("--group-by", choices=["region", "channel", "month"])
    baseline.add_argument("--month")
    baseline.add_argument("--region")
    baseline.add_argument("--channel")

    ask = commands.add_parser("ask", help="Ask a supported metric question")
    service_args(ask)
    ask.add_argument("question")
    demo = commands.add_parser("demo", help="Show a KPI, its trace, and a clarification")
    service_args(demo)
    trace = commands.add_parser("trace", help="Read a persisted audit trace")
    trace.add_argument("--audit", type=Path, required=True)
    trace.add_argument("correlation_id")

    evaluate = commands.add_parser("evaluate", help="Run the annotated evaluation suite")
    fixture_arg(evaluate)
    evaluate.add_argument("--output", type=Path, required=True)

    compare = commands.add_parser("compare-runs", help="Compare canonical outputs from two runs")
    compare.add_argument("first", type=Path)
    compare.add_argument("second", type=Path)

    serve = commands.add_parser("serve", help="Start the local dashboard and API")
    service_args(serve)
    serve.add_argument("--port", type=int, default=8765)

    args = parser.parse_args()
    try:
        output = run(args)
    except (ValueError, OSError, KeyError) as exc:
        parser.exit(2, f"agentops: {exc}\n")
    if output is not None:
        print(json.dumps(output, indent=2))


def run(args: argparse.Namespace):
    if args.command == "fixture":
        return create_fixture(args.output, args.seed, args.rows, args.tiny).manifest
    if args.command == "trace":
        if not args.audit.is_file():
            raise ValueError("Audit database does not exist")
        events = AuditLog(args.audit).trace(args.correlation_id)
        if not events:
            raise ValueError("No events found for that correlation ID")
        return events

    if args.command == "compare-runs":
        from .evaluation import compare_runs
        result = compare_runs(args.first, args.second)
        if not result["equal"]:
            print(json.dumps(result, indent=2))
            raise SystemExit(1)
        return result

    fixture = Fixture.load(args.fixture)
    if args.command == "baseline":
        plan = Plan(metric=args.metric, group_by=args.group_by,
                    scope=Scope(month=args.month, region=args.region, channel=args.channel))
        return [row.model_dump() for row in values(plan, scan(fixture.path / "sales.csv", plan))]
    if args.command == "evaluate":
        from .evaluation import evaluate
        return evaluate(fixture, args.output)

    service = Orchestrator(fixture, args.audit, args.timeout, args.max_attempts)
    if args.command == "ask":
        return service.ask(args.question).model_dump()
    if args.command == "serve":
        from .server import serve
        serve(service, args.port)
        return None

    examples = []
    for name in ("kpi", "clarify"):
        question = EXAMPLES[name]
        answer = service.ask(question)
        examples.append({"question": question, "answer": answer.model_dump(),
                         "trace": service.audit.trace(answer.correlation_id)})
    return examples


if __name__ == "__main__":
    main()
