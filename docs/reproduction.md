# Reproduction and evidence

The release commands and tested platform are in the [README](../README.md#run-locally). The Make targets use `.venv` and `.work` by default. The clean acceptance script takes a project-only Git snapshot, makes two separate local checkouts, installs from the dependency lock in each, and runs tests, a smoke baseline, the default evaluation twice, and the CLI demo. It also runs the suite against a 100,000-row fixture. It writes logs and a report under `.work/acceptance/`.

```sh
make acceptance
make reproduce WORK=.work/large ROWS=100000 SEED=1729
```

A fixture directory can be reused with the same configuration and catalog. If changing either, pick a new `WORK` or `FIXTURE` path. `WORK` also controls where evaluation and audit artifacts land. Each evaluation writes a new run directory, so repeated runs preserve prior evidence.

## Data and ordering contract

- The fixture contains synthetic completed orders. It uses no proprietary, customer, scraped, or externally licensed data.
- The default seed is 1729 and the seeded Python generator emits one row per sequential order ID. Dates are sampled across the half-open interval `[2025-01-01, 2026-01-01)`. Regions are North, South and West. Channels are Web, Store and Partner, with South restricted to Web and Store to exercise empty scopes.
- Amounts are integer USD cents. Seeded fixtures start with 500–25,000 cents per row and add 0, 700 or 1,400 cents for Web, Store or Partner. The fixed eight-row smoke fixture includes a zero-value order and a half-cent rounding case.
- The canonical CSV columns are `order_id,order_date,month,region,channel,amount_cents`. DuckDB has a primary key on `order_id`. The pipeline records the row count, schema, seed, exclusive end date, catalog version and SHA-256 of the CSV, database and catalog in `manifest.json`.
- Fixture writes are staged before the directory is renamed into place. Completed fixture directories are hash-checked on load and treated as immutable for the life of an instance. CSV rows are ordered by ID. Results are ordered lexically by grouping key. Money and order counts are serialized as exact strings, with null for undefined AOV. There is no training split because there is no trained model.
- The question corpus is separate from the fixture generator and runtime planner. The annotated target plans feed an evaluation-only implementation that groups parsed CSV facts and rounds a rational value. The suite is authored and inspectable. Its accuracy estimates apply to this corpus.

## CLI and API examples

```sh
.venv/bin/python -m agentops ask --fixture .work/default --audit .work/manual.sqlite3 \
  'What was revenue by channel in March 2025?'
.venv/bin/python -m agentops trace --audit .work/manual.sqlite3 CORRELATION_ID
.venv/bin/python -m agentops baseline --fixture .work/default --metric revenue \
  --group-by channel --month 2025-03
```

For the API, start `make serve PORT=8766` and run the following from another terminal. Replace `CORRELATION_ID` with the ID from the response.

```sh
curl -fsS http://127.0.0.1:8766/api/meta
curl -fsS http://127.0.0.1:8766/api/ask \
  -H 'Content-Type: application/json' \
  --data '{"question":"What was revenue by channel in March 2025?"}'
curl -fsS http://127.0.0.1:8766/api/trace/CORRELATION_ID
```

`GET /api/meta` returns the fixture ID, row count, examples and catalog. `POST /api/ask` takes one question of 1–300 characters. Terminal business outcomes use HTTP 200 and a typed `status`. Invalid transport requests return a 4xx error. `GET /api/trace/<correlation_id>` reads the ordered trace.

## Inspect a run

`make reproduce` prints the run directory. Its machine-readable files are:

| Artifact | Contents |
| --- | --- |
| `manifest.json` | Source hash, invocation, actual dependency versions, configuration, input hashes, environment, metrics and artifact hashes |
| `results.json` | Stable question IDs, expected and observed plan, outcome, values, and match flags |
| `timings.json` | Per-question latency, correlation ID and number of query attempts |
| `audit.sqlite3` | Ordered trace events for each correlation ID |

To compare two paths printed by earlier runs:

```sh
.venv/bin/python -m agentops compare-runs /path/to/first/run-id /path/to/second/run-id
```

Comparison requires identical code, dependencies, fixture configuration, CSV and catalog hashes, suite hash, and canonical results. UUIDs, timestamps, physical DuckDB layout hashes, and timings are recorded separately. The canonical result file uses byte equality.

The [clean acceptance report](evidence/clean-acceptance.json), [default run](evidence/default-manifest.json), [default repeat](evidence/repeat-manifest.json), [larger run](evidence/large-manifest.json), and [CLI demo trace](evidence/cli-demo.json) preserve the measured runs. Local path prefixes are redacted in the checked-in copies of manifests and the acceptance report. Numeric correctness compares exact values and bucket/order counts among cases with an exact plan, numeric ground truth and an answered status. End-to-end coverage includes valid empty and undefined outcomes and captures missed plans. Appropriate clarification and refusal each require the expected status and reason.

Latency is nearest-rank over one serial run and includes orchestrator work, trace commits, worker startup and the CSV verification for each request. The clean acceptance runner separately samples summed process-tree RSS at roughly 50 ms intervals throughout `make reproduce`, including fixture generation and evaluation. Summation can double-count shared pages, and between-sample peaks can be missed. Generated bytes include the fixture and evaluation files, excluding the toolchain, virtual environment and screenshot files.

## Recreate the screenshots

Run `make serve PORT=8766`, then open `http://127.0.0.1:8766/?example=kpi` for the revenue question or `http://127.0.0.1:8766/?example=clarify` for the clarification. These URLs submit the same questions as the dashboard buttons. The captures used Chrome at 1440 pixels wide and the default fixture. Each capture has a fresh correlation ID. The [captured trace evidence](evidence/dashboard-traces.json) links each PNG hash to its actual API response.

## Investigate failure paths

```sh
.venv/bin/python -m pytest -q tests/test_workflow.py
```

The timeout test starts an actual query process with a 10 ms budget. The verifier disagreement tests inject a one-cent change into otherwise real DuckDB aggregates. One test verifies recovery on the second attempt and another verifies terminal failure after two disagreements.
