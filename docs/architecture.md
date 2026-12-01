# Architecture and failure semantics

The service evaluates a fixed catalog of business metrics over a locally generated sales snapshot. Planner, query and verifier are separate Python components connected through frozen Pydantic messages. A loopback HTTP server and the CLI call the same orchestrator.

| Component | Inputs | Outputs and boundary |
| --- | --- | --- |
| Planner | Question text and catalog | Typed metric, optional grouping, and one value per filter, or a clarification/refusal reason |
| Query agent | Prepared SQL, bound parameters, DuckDB file, deadline | Sorted bucket, cent sum and count witnesses. The child connects read-only with external access and extension loading disabled |
| Verifier | Typed plan, DuckDB witnesses, displayed values, canonical CSV, deadline | Agreement, reason, matched counts and a SHA-256 fingerprint of the reference witness |
| Orchestrator | Question, validated fixture, timeout and retry budget | Terminal typed answer and per-request events persisted in SQLite |
| Evaluation reference | Annotated intended plan and parsed CSV | Independent groups, counts and exact rational half-up rounding |

The metric key selects how to render the witness. Every SQL query deliberately returns both sum and count, including an order-count request. This makes verification sensitive to aggregate drift that would leave the displayed count unchanged. Integer arithmetic renders the SQL answer. The verifier derives the month from the source date and renders money independently using `Decimal`.

## Request sequence

```mermaid
sequenceDiagram
    actor User
    participant O as Orchestrator
    participant A as SQLite audit
    participant P as Planner
    participant Q as DuckDB worker
    participant V as CSV verifier
    User->>O: Ask a sales question
    O->>A: Record request, fixture hashes, budgets
    O->>P: Parse against catalog
    P-->>O: Plan or clarification/refusal
    O->>A: Record planner decision
    alt A supported plan
        loop At most two attempts within the shared deadline
            O->>A: Record SQL template and bound parameters
            O->>Q: Execute on read-only snapshot
            Q-->>O: Return raw aggregates or fail
            O->>A: Record aggregate evidence
            O->>V: Check aggregates and displayed values
            V-->>O: Agreement or mismatch with fingerprint
            O->>A: Record verdict and any retry
        end
    end
    O->>A: Commit terminal response
    O-->>User: Answer and correlation ID
```

The loop exits on agreement, tool failure, timeout, or exhaustion. Clarification and refusal skip the loop. A timed-out worker is reaped, and the verifier checks the shared deadline during its scan. Audit commits and process cleanup can add wall time around the compute deadline. One HTTP request is processed at a time.

## Terminal states

| State | Meaning |
| --- | --- |
| `answered` | The verifier agreed. An empty grouping yields an empty list. |
| `undefined` | Average order value has a zero denominator. The result includes a null value and count zero. |
| `clarification` | The language is ambiguous or supplies multiple values for a single scope slot. |
| `refused` | Question length, metric, dimension, or scope falls outside the supported contract. |
| `timeout` | Query or verification crossed the shared compute deadline. |
| `stopped` | A tool failed or verifier disagreement consumed the attempt budget. |

Each event is committed with its correlation ID, sequence, phase, attempt and UTC timestamp. An interrupted request can retain a prefix of its trace. A new request receives a new ID. Failed attempts remain inspectable. SQLite audit storage is useful for local inspection and does not provide tamper resistance or retention management.

## Trust and scaling

The fixture is hash-validated on open and treated as immutable while a service instance is running. SQL identifiers come from fixed sets, values are bound parameters, and raw question text never enters SQL. The standalone server expects a trusted local user. It listens on loopback and retains question text in the audit file.

The verifier can catch SQL behavior diverging from a given plan, such as wrong sums, incorrect grouping, or misrendered money. It cannot infer intent independently from the question, establish the business correctness of the catalog, or detect coordinated changes to the fact files after startup. The evaluation uses authored intent annotations to surface planner errors. Larger fixtures raise reference-scan cost proportionally, while simultaneous users queue behind the single server worker.
