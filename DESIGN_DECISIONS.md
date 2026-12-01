# Design decisions

## Deterministic agents and a bounded grammar

The planner, query agent and verifier are deterministic Python components. Here, an agent is a component with a defined task, input and output. The runtime makes zero calls to language models and requires no trained model, inference service or model credentials.

The planner maps an explicit vocabulary to a versioned catalog and typed scope. This makes decisions reproducible and gives unsupported requests predictable outcomes. An intent classifier could recognize more phrasings while retaining the typed plan and allowlist as execution boundaries. Cases S25 and S26 show the current grammar limit. [Case-level results](docs/evidence/default-results.json)

## Independent execution checks and shared business assumptions

DuckDB computes a sum of integer cents and a count for each bucket. The verifier scans the source CSV independently and checks the raw aggregates and rendered answer. Agreement establishes consistency with the given plan and source facts. A mistaken interpretation or a shared definition error can survive both calculations. For example, if a revenue definition wrongly includes refunded orders, two correct implementations of that definition can agree on the wrong business figure. The synthetic schema contains completed orders and has no refund field.

An independently curated ledger reconciliation or stakeholder-approved examples would check the business rule itself. Annotated question-to-plan examples check intent in the current evaluation. [Architecture and trust boundaries](docs/architecture.md)

## Exact arithmetic and empty scopes

Cent sums and order counts are sufficient for revenue, orders and average order value (AOV). The query path rounds AOV by integer quotient and remainder. The verifier uses decimal arithmetic and the evaluation uses exact rational arithmetic. Rounding occurs once at the requested scope, preserving each order's weight. An empty total scope returns zero for revenue and orders and null for AOV. An empty grouping returns zero rows.

## Deadlines, retries and audit investigation

A request shares a monotonic compute deadline across attempts. A spawned child isolates the blocking DuckDB call. The parent reaps it on timeout, and the verifier checks the same deadline during the CSV scan. SQLite writes, queueing and cleanup can add elapsed time around the compute budget.

An investigation starts with the correlation ID and the recorded fixture and catalog hashes. Compare the planner scope to the question, then inspect the SQL, parameters and both execution witnesses. The disagreement test injects a one-cent aggregate error while leaving the displayed order count unchanged. The raw witness comparison catches the discrepancy. A second disagreement stops the request with `retry_budget_exhausted`. [Failure-path tests](tests/test_workflow.py)

## Evaluation and scaling limits

The evaluation computes values from the authored expected plans and raw CSV using its own reference. It reports both plan coverage and numeric correctness on answered numeric cases. Separate clarification and refusal counts account for intentional stops. Run comparison checks canonical result bytes and records timing and correlation IDs separately. The small authored suite and shared synthetic data constrain what the benchmark establishes. [Evaluation protocol](docs/reproduction.md#inspect-a-run)

One HTTP worker, a fresh SQL process per attempt and a full reference scan favor isolation and inspectability at laptop scale. A worker pool could amortize startup, while an independently derived partitioned reference could reduce scan cost if its lineage and completeness were verified. Concurrent service would also need admission control and audit retention. The measured workload is serial and does not establish concurrent throughput.
