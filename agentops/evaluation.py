import csv
import hashlib
import json
import math
import platform
import resource
import sys
import time
from collections import Counter
from datetime import date, datetime, timezone
from fractions import Fraction
from importlib.metadata import version
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from .contracts import Plan, Scope
from .fixture import ROOT, Fixture, file_hash, write_json
from .orchestrator import Orchestrator


def source_hash() -> str:
    inputs = [ROOT / "Makefile", ROOT / "requirements.lock"]
    inputs.extend(
        path for folder in ("agentops", "data", "scripts", "tests") for path in (ROOT / folder).rglob("*")
        if path.suffix in {".py", ".json", ".html", ".css", ".js"}
    )
    digest = hashlib.sha256()
    for path in sorted(inputs):
        digest.update(f"{path.relative_to(ROOT).as_posix()} {file_hash(path)}\n".encode())
    return digest.hexdigest()


def load_reference(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as stream:
        return [
            {"month": date.fromisoformat(row["order_date"]).isoformat()[:7], "region": row["region"],
             "channel": row["channel"], "cents": int(row["amount_cents"])}
            for row in csv.DictReader(stream)
        ]


def reference_values(facts: list[dict], plan: Plan) -> list[dict]:
    filters = plan.scope.model_dump(exclude_none=True)
    matches = [row for row in facts if all(row[key] == value for key, value in filters.items())]
    if plan.group_by:
        key = plan.group_by
        groups = groupby(sorted(matches, key=lambda row: row[key]), key=lambda row: row[key])
    else:
        groups = [(None, matches)]

    output = []
    for bucket, rows in groups:
        rows = list(rows)
        count = len(rows)
        cents = sum(row["cents"] for row in rows)
        if plan.metric == "orders":
            value = str(count)
        elif plan.metric == "aov":
            rounded = math.floor(Fraction(cents, count) + Fraction(1, 2)) if count else None
            value = f"{rounded // 100}.{rounded % 100:02d}" if rounded is not None else None
        else:
            value = f"{cents // 100}.{cents % 100:02d}"
        output.append({"bucket": bucket, "orders": count, "value": value})
    return output


def ratio(passed: int, total: int) -> dict:
    return {"passed": passed, "total": total, "fraction": round(passed / total, 6) if total else None}


def summarize(cases: list[dict]) -> dict:
    supported = [case for case in cases if case["expected"]["plan"]]
    covered = [case for case in supported if case["actual"]["plan"] == case["expected"]["plan"]]
    numeric = [
        case for case in covered
        if case["actual"]["status"] == "answered"
        and any(row["value"] is not None for row in case["expected"]["values"])
    ]
    summary = {
        "cases": len(cases),
        "supported_intent_coverage": ratio(len(covered), len(supported)),
        "numeric_correctness": ratio(sum(case["exact_match"] for case in numeric), len(numeric)),
        "supported_end_to_end": ratio(sum(case["exact_match"] for case in supported), len(supported)),
        "observed_status_counts": dict(Counter(case["actual"]["status"] for case in cases)),
        "failure_ids": [case["id"] for case in cases if not case["exact_match"]],
    }
    for status in ("clarification", "refused"):
        subset = [case for case in cases if case["expected"]["status"] == status]
        summary[f"appropriate_{status}"] = ratio(sum(case["exact_match"] for case in subset), len(subset))
    return summary


def latency(samples: list[float]) -> dict:
    samples = sorted(samples)

    def percentile(percent: float) -> float:
        return round(samples[math.ceil(percent * len(samples)) - 1], 3)

    return {"n": len(samples), "p50": percentile(0.5), "p95": percentile(0.95), "max": percentile(1)}


def assess(case: dict, service: Orchestrator, facts: list[dict]) -> tuple[dict, dict]:
    plan = None
    expected_values = []
    if "metric" in case:
        plan = Plan(metric=case["metric"], group_by=case.get("group_by"),
                    scope=Scope(**{key: case[key] for key in ("month", "region", "channel") if key in case}))
        expected_values = reference_values(facts, plan)

    default_status, default_reason = ("answered", "verified")
    if any(row["value"] is None for row in expected_values):
        default_status, default_reason = ("undefined", "zero_orders")
    expected = {"status": case.get("expected", default_status), "reason": case.get("reason", default_reason),
                "plan": plan.model_dump() if plan else None, "values": expected_values}
    start = time.perf_counter_ns()
    answer = service.ask(case["question"])
    elapsed = (time.perf_counter_ns() - start) / 1e6
    actual = answer.model_dump(include=set(expected))
    stable = {"id": case["id"], "question": case["question"], "expected": expected, "actual": actual,
              "exact_match": actual == expected}
    timing = {"id": case["id"], "correlation_id": answer.correlation_id,
              "latency_ms": round(elapsed, 6), "query_attempts": answer.attempts}
    return stable, timing


def evaluate(fixture: Fixture, output: Path) -> dict:
    start = time.perf_counter()
    started_at = datetime.now(timezone.utc)
    suite = ROOT / "data" / "evaluation_cases.json"
    examples = json.loads(suite.read_text(encoding="utf-8"))
    facts = load_reference(fixture.path / "sales.csv")
    if len(facts) != fixture.manifest["config"]["row_count"] or len({case["id"] for case in examples}) != len(examples):
        raise ValueError("Unexpected row count or duplicate evaluation case IDs")
    output.mkdir(parents=True, exist_ok=True)
    run_id = "run-" + uuid4().hex[:12]
    destination = output / run_id
    with TemporaryDirectory(prefix=".running-", dir=output) as temp:
        stage = Path(temp) / run_id
        stage.mkdir()
        service = Orchestrator(fixture, stage / "audit.sqlite3")
        stable, timings = zip(*(assess(case, service, facts) for case in examples))
        summary = summarize(list(stable))
        write_json(stage / "results.json", {"summary": summary, "cases": stable})
        write_json(stage / "timings.json", list(timings))
        children = resource.getrusage(resource.RUSAGE_CHILDREN)
        own = resource.getrusage(resource.RUSAGE_SELF)
        rss_unit = "bytes" if platform.system() == "Darwin" else "KiB"
        manifest = {
            "manifest_version": 1,
            "run_id": run_id,
            "started_utc": started_at.isoformat(),
            "source_sha256": source_hash(),
            "argv": sys.argv,
            "python": platform.python_version(),
            "macos": platform.mac_ver()[0],
            "machine": platform.machine(),
            "dependencies": {
                line.split("==")[0]: version(line.split("==")[0])
                for line in (ROOT / "requirements.lock").read_text().splitlines() if line
            },
            "configuration": {"timeout_seconds": service.timeout, "max_attempts": service.max_attempts,
                              "duckdb_threads": 1, "duckdb_memory_limit": "128MB", "query_workers": 1},
            "inputs": {"fixture": fixture.manifest, "evaluation_cases_sha256": file_hash(suite)},
            "reference": "Authored target plans with standalone Python grouping and Fraction rounding over immutable CSV",
            "summary": summary,
            "performance": {
                "latency_all_ms": latency([row["latency_ms"] for row in timings]),
                "latency_query_attempted_ms": latency([row["latency_ms"] for row in timings if row["query_attempts"]]),
                "evaluation_wall_seconds": round(time.perf_counter() - start, 4),
                "cpu_seconds_self_plus_children": round(own.ru_utime + own.ru_stime + children.ru_utime + children.ru_stime, 4),
                "peak_rss_self": own.ru_maxrss, "peak_rss_reaped_children": children.ru_maxrss, "rss_unit": rss_unit,
                "fixture_bytes": sum(path.stat().st_size for path in fixture.path.iterdir() if path.is_file()),
            },
            "artifacts": {
                name: {"sha256": file_hash(stage / name), "bytes": (stage / name).stat().st_size}
                for name in ("results.json", "timings.json", "audit.sqlite3")
            },
        }
        write_json(stage / "manifest.json", manifest)
        stage.rename(destination)
    return {"output": str(destination), **manifest}


def compare_runs(first: Path, second: Path) -> dict:
    runs = [json.loads((path / "manifest.json").read_text()) for path in (first, second)]
    left, right = runs
    canonical = ["sales.csv", "catalog.json"]
    equality = {
        "source": left["source_sha256"] == right["source_sha256"],
        "configuration": left["configuration"] == right["configuration"],
        "dependencies": left["dependencies"] == right["dependencies"],
        "fixture_config": left["inputs"]["fixture"]["config"] == right["inputs"]["fixture"]["config"],
        "evaluation_cases": left["inputs"]["evaluation_cases_sha256"] == right["inputs"]["evaluation_cases_sha256"],
    }
    for name in canonical:
        equality[name] = left["inputs"]["fixture"]["sha256"][name] == right["inputs"]["fixture"]["sha256"][name]
    hashes = [file_hash(path / "results.json") for path in (first, second)]
    equality["results_match_manifests"] = hashes == [run["artifacts"]["results.json"]["sha256"] for run in runs]
    equality["results.json"] = hashes[0] == hashes[1]
    return {"equal": all(equality.values()), "equality": equality, "run_ids": [run["run_id"] for run in runs],
            "results_sha256": hashes}
