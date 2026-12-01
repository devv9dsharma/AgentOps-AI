# AgentOps AI

AgentOps AI answers a bounded set of sales questions and records the evidence behind each answer. A versioned metric catalog defines the supported calculations and filters. A deterministic planner maps question text to a typed plan, a read-only DuckDB worker computes the aggregates, and a Python verifier checks the answer against the original sales rows.

![AgentOps AI showing March 2025 revenue by channel and its execution trace](docs/dashboard-kpi.png)

## Run locally

This project was tested on **macOS 26.4.1 (25E253), Apple Silicon arm64, Python 3.11.15**. Install Python 3.11 with `brew install python@3.11` if it is absent, then run these commands from the project root.

```sh
make setup
make smoke
make test
make reproduce
make demo
make serve PORT=0
```

Setup creates `.venv/`, installs every version in [requirements.lock](requirements.lock), and runs `pip check`. Installation needs PyPI or a local wheelhouse. Fixture generation, tests, evaluation and both demos run offline afterward. Open the loopback URL printed by `make serve`. `PORT=0` picks an available port. Use `Ctrl-C` to stop the server.

For offline installation on the tested platform, first download compatible wheels on a machine with PyPI access, then point setup at that wheelhouse.

```sh
python3.11 -m pip download -r requirements.lock -d .wheelhouse
make setup PIP_ARGS='--no-index --find-links .wheelhouse'
make acceptance WHEELHOUSE=.wheelhouse
```

[Reproduction guide](docs/reproduction.md) covers alternate fixture sizes and seeds, the API, evaluation output, and the clean-checkout acceptance run.

## Demo walkthrough

1. Select **Revenue by channel**. The dashboard runs “What was revenue by channel in March 2025?” and displays three channel totals.
2. Open **DuckDB query** to see the SQL and bound month. Open **Query evidence** and **Verification result** to see the aggregates, independent source count and verification fingerprint. The correlation ID links every event in SQLite.
3. Select **Ambiguous request**. The planner asks the user to choose a metric, and the trace ends after three events with zero query attempts.
4. Select **Zero-order example** to see undefined average order value for South via Partner. The sales generator deliberately leaves that combination empty.

[Clarification screenshot](docs/dashboard-clarification.png) · [Recorded demo traces](docs/evidence/dashboard-traces.json)

## Architecture

**The agents are deterministic Python components.** The runtime uses a fixed intent grammar, SQL templates and a source-data verifier. It makes zero LLM calls and requires no model or inference service. [Design decisions](DESIGN_DECISIONS.md)

```mermaid
flowchart LR
  U["Browser / local API / CLI"] --> O["Bounded orchestrator"]
  O --> P["Planner · typed intent and scope"]
  K["sales-v1 metric catalog"] --> P
  O --> Q["Query agent · prepared SQL"]
  Q --> D[("DuckDB · read-only facts")]
  O --> V["Verifier · independent Python scan"]
  V --> C[("Canonical sales CSV")]
  O --> A[("SQLite · ordered audit events")]
  O --> U
```

The orchestrator budgets a shared three-second compute deadline and up to two query attempts by default. Disagreement can trigger a retry. Timeouts, persistent mismatches, and tool failures terminate the request. Each normal result is released after matching both raw aggregates and rendered values. [Architecture and state transitions](docs/architecture.md)

## Supported questions

| Aspect | Accepted vocabulary |
| --- | --- |
| Metrics | Revenue, orders, and average order value, with aliases such as `gross sales`, `order count`, and `aov` |
| Grouping | One `by region`, `by channel`, or `by month` |
| Regions | North, South, West after `in` or `for` |
| Channels | Web, Store, Partner after `via`, `through`, `from`, or `for` |
| Dates | Full year `2025` or one month as `March 2025` or `2025-03`, after `in`, `during`, or `for` |
| Word order | Optional request prefix, metric phrase, then any order of grouping and supported filters |

“Sales” and “performance” without a metric trigger clarification. Unsupported metrics, dimensions, and filters are refused. See the [metric catalog](data/metric_catalog.json) for aggregation rules and [planner](agentops/planner.py) for the full vocabulary.

## Data and evaluation

The default dataset contains 24,000 synthetic completed orders dated from 2025-01-01 through 2025-12-31, generated with seed 1729. There are no external inputs or personal records. Fixture manifests identify the schema, row count, time window and SHA-256 checksums. [Data contract](docs/reproduction.md#data-and-ordering-contract)

The 40-question suite compares independently annotated intents and values calculated from CSV using a separate Python reference. It includes 26 semantically in-scope questions, six requests needing clarification, and eight requests that should be refused. [Case-level evidence](docs/evidence/default-results.json)

| Measure | Default workload |
| --- | ---: |
| Supported-intent coverage | 24 / 26 (92.3%) |
| Exact end-to-end supported outcomes | 24 / 26 (92.3%) |
| Numeric correctness on covered, answered numeric cases | 22 / 22 |
| Appropriate clarification | 6 / 6 |
| Appropriate refusal | 8 / 8 |

Two in-scope phrasings were refused. The failures are “How much revenue did we earn in March 2025?” and “For the North region, what's the order count?” The two other exact supported outcomes were an undefined average and an empty grouping. The suite is a small authored benchmark, so these rates describe these 40 questions.

### CPU measurements

| Run | Orders | Query-path p50 / p95 (24 requests) | Reproduce wall time | Sampled peak RSS | Generated files |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Default A](docs/evidence/default-manifest.json) | 24,000 | 117.3 / 125.3 ms | 3.32 s | 130.9 MiB | 1.86 MiB |
| [Default B](docs/evidence/repeat-manifest.json) | 24,000 | 115.9 / 118.6 ms | 3.84 s | 130.4 MiB | 1.86 MiB |
| [Larger](docs/evidence/large-manifest.json) | 100,000 | 180.5 / 190.2 ms | 5.53 s | 161.5 MiB | 5.90 MiB |

The default runs produced byte-identical canonical results from separate clean checkouts. Peak memory and generated files remained below the 2 GB and 1 GB design budgets at both fixture sizes. The measured timings are single-machine observations. [Clean acceptance report](docs/evidence/clean-acceptance.json)

The CPU-only design scans the CSV per verified request and starts one DuckDB worker for each attempt. This favors isolation and inspectability at laptop size and incurs a full scan plus worker startup on every query. The verifier detects divergent execution and presentation. A shared metric-policy mistake or an incorrect planner interpretation can still pass verification. Audit history is stored locally and includes question text.

## Project documentation

- [Architecture diagrams and failure paths](docs/architecture.md)
- [Reproduction and evidence guide](docs/reproduction.md)
- [Design decisions and tradeoffs](DESIGN_DECISIONS.md)
- [Licensing and provenance](THIRD_PARTY_NOTICES.md)
