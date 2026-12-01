"use strict";

const byId = (id) => document.getElementById(id);
const form = byId("ask-form");
const question = byId("question");
const result = byId("result");
const trace = byId("trace");
const exampleButtons = Array.from(document.querySelectorAll("[data-example]"));

const statuses = {
  answered: "Verified", clarification: "Needs clarification", refused: "Unsupported",
  undefined: "Undefined", timeout: "Timed out", stopped: "Stopped"
};
const eventNames = {
  request: "Request received", planner: "Planner decision", query_call: "DuckDB query",
  query_result: "Query evidence", verifier_call: "Independent CSV check",
  verifier_result: "Verification result", terminal: "Final response",
  query_error: "Query error", verifier_error: "Verifier error", retry: "Retry scheduled"
};
const integer = new Intl.NumberFormat("en-US");
const currency = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
let meta;

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

async function request(path, options) {
  const response = await fetch(path, options);
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error || "The dashboard request failed.");
  return payload;
}

function formatBucket(bucket) {
  if (!bucket) return "Total";
  return bucket[0].toUpperCase() + bucket.slice(1);
}

function scopeLabel(plan) {
  const { month, region, channel } = plan.scope;
  return [month || "2025", region ? formatBucket(region) : "All regions",
    channel ? formatBucket(channel) : "All channels"].join(" · ");
}

function showAnswer(answer) {
  const status = byId("answer-status");
  status.className = "status " + answer.status;
  status.textContent = statuses[answer.status];
  result.replaceChildren();
  if (answer.plan) {
    const label = meta.catalog.metrics[answer.plan.metric].label;
    result.append(element("h3", label, "metric-title"), element("p", scopeLabel(answer.plan), "scope"));
  }
  result.append(element("p", answer.message, "message"));
  if (answer.status === "answered" && !answer.values.length) {
    result.append(element("p", "No orders match these filters.", "scope"));
  }
  if (answer.values.length) {
    const table = element("table");
    const head = table.createTHead().insertRow();
    const group = answer.plan.group_by ? formatBucket(answer.plan.group_by) : "Scope";
    for (const label of [group, "Value", "Orders in scope"]) {
      const cell = element("th", label);
      cell.scope = "col";
      head.append(cell);
    }
    const body = table.createTBody();
    for (const row of answer.values) {
      const value = row.value === null ? "—" :
        (answer.unit === "USD" ? currency.format(Number(row.value)) : integer.format(Number(row.value)));
      const tableRow = body.insertRow();
      for (const text of [formatBucket(row.bucket), value, integer.format(row.orders)]) {
        tableRow.append(element("td", text));
      }
    }
    result.append(table);
  }
}

function note(event) {
  const info = event.detail;
  switch (event.phase) {
    case "request": return info.catalog_version + " · synthetic sales fixture";
    case "planner": return info.plan ? meta.catalog.metrics[info.plan.metric].label + " · " + scopeLabel(info.plan) : info.reason.replaceAll("_", " ");
    case "query_call": return info.template_id + (info.parameters.length ? " · " + info.parameters.join(", ") : " · no filters");
    case "query_result": return info.aggregates.length + " result buckets";
    case "verifier_call": return info.reference;
    case "verifier_result": return (info.matches ? "Agreed" : "Disagreed") + " · " + integer.format(info.order_count) + " source orders";
    case "terminal": return statuses[info.status] + " · " + info.attempts + (info.attempts === 1 ? " query attempt" : " query attempts");
    default: return (info.reason || "").replaceAll("_", " ");
  }
}

function showTrace(payload) {
  const id = element("p", "Correlation ID ", "trace-meta");
  id.append(element("code", payload.correlation_id));
  trace.replaceChildren(id);
  byId("event-count").textContent = payload.events.length + " events";
  for (const event of payload.events) {
    const detail = element("details", undefined, "event");
    const summary = element("summary");
    summary.append(element("span", eventNames[event.phase] || event.phase, "event-name"),
      element("span", note(event), "event-note"));
    detail.append(summary, element("pre", JSON.stringify(event, null, 2)));
    trace.append(detail);
  }
}

async function ask(text) {
  byId("submit").disabled = true;
  for (const button of exampleButtons) button.disabled = true;
  byId("answer-status").className = "status";
  byId("answer-status").textContent = "Running";
  result.setAttribute("aria-busy", "true");
  result.replaceChildren(element("p", "Running the question…", "empty"));
  trace.replaceChildren();
  byId("event-count").textContent = "";
  try {
    const answer = await request("/api/ask", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question: text })
    });
    showAnswer(answer);
    try {
      showTrace(await request("/api/trace/" + encodeURIComponent(answer.correlation_id)));
    } catch (error) {
      trace.replaceChildren(element("p", error.message, "empty"));
    }
  } catch (error) {
    byId("answer-status").textContent = "Error";
    result.replaceChildren(element("p", error.message, "message"));
  } finally {
    byId("submit").disabled = false;
    for (const button of exampleButtons) button.disabled = false;
    result.setAttribute("aria-busy", "false");
  }
}

function runExample(key) {
  if (!meta || !Object.hasOwn(meta.examples, key)) return;
  question.value = meta.examples[key];
  void ask(question.value);
}

async function init() {
  byId("submit").disabled = true;
  for (const button of exampleButtons) button.disabled = true;
  try {
    meta = await request("/api/meta");
    byId("dataset-rows").textContent = integer.format(meta.rows) + " completed orders";
    byId("dataset-catalog").textContent = "2025 · " + meta.catalog.version;
    const catalog = byId("catalog");
    for (const metric of Object.values(meta.catalog.metrics)) {
      catalog.append(element("p", metric.label + " — " + metric.rule));
    }
    const dimensions = meta.catalog.dimensions;
    catalog.append(element("p", "Group by region, channel, or month. Filters include one month in 2025, " +
      "regions (" + dimensions.region.join(", ") + "), and channels (" + dimensions.channel.join(", ") + ")."));
    byId("submit").disabled = false;
    for (const button of exampleButtons) {
      button.disabled = false;
      button.addEventListener("click", () => runExample(button.dataset.example));
    }
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      if (!byId("submit").disabled) void ask(question.value);
    });
    const preset = new URLSearchParams(location.search).get("example");
    if (preset) runExample(preset);
  } catch (error) {
    byId("dataset-catalog").textContent = "Catalog unavailable";
    result.replaceChildren(element("p", error.message, "empty"));
  }
}

void init();
