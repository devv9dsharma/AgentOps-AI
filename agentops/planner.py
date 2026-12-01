import re

from .contracts import Decision, Plan, Scope

EXAMPLES = {
    "kpi": "What was revenue by channel in March 2025?",
    "clarify": "How did we do in March 2025?",
    "undefined": "What was average order value for south via partner?",
}

ALIASES = {
    "revenue": ("total revenue", "gross sales", "sales revenue", "order revenue", "sales dollars", "revenue"),
    "orders": ("number of orders", "order volume", "order count", "completed orders", "orders"),
    "aov": ("average spend per order", "average order value", "avg order value", "mean order value", "aov"),
}
MONTHS = dict(zip(
    "january february march april may june july august september october november december".split(),
    (f"2025-{month:02d}" for month in range(1, 13)),
))
PREFIX = re.compile(
    r"^(?:please )?(?:(?:show me|give me|tell me|what is|what was|calculate|report|display|list) )?(?:the )?"
)
MONTH_PATTERN = r"2025-(?:0[1-9]|1[0-2])|" + "|".join(f"{month} 2025" for month in MONTHS)


class Planner:
    def __init__(self, catalog: dict):
        self.catalog = catalog
        dimensions = catalog["dimensions"]
        regions = "|".join(map(re.escape, dimensions["region"]))
        channels = "|".join(map(re.escape, dimensions["channel"]))
        self.clauses = {
            "group_by": re.compile(r"by ([a-z]+)(?: |$)"),
            "month": re.compile(rf"(?:in|during|for) ({MONTH_PATTERN}|2025)(?: |$)"),
            "region": re.compile(rf"(?:in|for) (?:the )?({regions})(?: region)?(?: |$)"),
            "channel": re.compile(rf"(?:via|from|through|for) ({channels})(?: channel)?(?: |$)"),
        }

    def plan(self, question: str) -> Decision:
        if not question.strip() or len(question) > 300:
            return Decision(status="refused", reason="invalid_question", message="Enter a question of 1–300 characters.")
        text = PREFIX.sub("", " ".join(question.casefold().split()).rstrip("?.!"))
        if re.match(r"^(?:sales|performance|how did we do)(?: |$)", text) and not text.startswith(
            ("sales revenue", "sales dollars")
        ):
            return Decision(status="clarification", reason="ambiguous_metric",
                            message="Which metric do you mean? Choose revenue, orders, or average order value.")

        for metric, aliases in ALIASES.items():
            for alias in aliases:
                if text == alias or text.startswith(alias + " "):
                    return self._scope(metric, text[len(alias):].lstrip())
        return Decision(status="refused", reason="unsupported_intent",
                        message="I can report revenue, orders, or average order value for completed 2025 orders.")

    def _scope(self, metric: str, text: str) -> Decision:
        parsed = {}
        definition = self.catalog["metrics"][metric]
        while text:
            for name, pattern in self.clauses.items():
                match = pattern.match(text)
                if not match:
                    continue
                if name == "group_by" and match[1] not in definition["dimensions"]:
                    return Decision(status="refused", reason="invalid_dimension",
                                    message="Group by region, channel, or month.")
                if name != "group_by" and name not in self.catalog["filters"]:
                    return Decision(status="refused", reason="unsupported_scope",
                                    message="That filter is unavailable for this catalog.")
                if name in parsed:
                    return Decision(status="clarification", reason="multiple_scopes",
                                    message="Use one grouping and one value per filter.")
                parsed[name] = match[1]
                text = text[match.end():]
                break
            else:
                return Decision(status="refused", reason="unsupported_scope",
                                message="Use a 2025 month, a listed region, or a listed channel.")
        group = parsed.pop("group_by", None)
        if "month" in parsed:
            month = parsed["month"]
            parsed["month"] = None if month == "2025" else MONTHS.get(month.split()[0], month)
        return Decision(plan=Plan(metric=metric, group_by=group, scope=Scope(**parsed)),
                        reason="supported_intent", message="Question mapped to the sales catalog.")
