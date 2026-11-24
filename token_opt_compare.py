"""Before/after token comparison for Step 8 optimization.

IMPORTANT: No live provider is contacted. Token counts are ESTIMATED using the
~4 chars/token heuristic. Cost figures use the static registry and are also
ESTIMATED. They are not provider-reported ACTUAL values.
"""
import json
import numpy as np
import pandas as pd

import ai_data_analyst_pro as app


def est(text: str) -> int:
    return app.estimate_tokens(text)


def make_dataset(n: int = 5000) -> pd.DataFrame:
    rng = np.random.default_rng(42)
    dates = pd.date_range("2024-01-01", periods=n, freq="D")
    return pd.DataFrame({
        "order_id": [f"ORD-{i:05d}" for i in range(n)],
        "customer": rng.choice(["Acme Corp", "Globex", "Initech", "Umbrella", "Soylent", "Hooli", "Cyberdyne"], n),
        "region": rng.choice(["North", "South", "East", "West"], n),
        "product": rng.choice([f"SKU-{k}" for k in range(40)], n),
        "quantity": rng.integers(1, 100, n),
        "unit_price": rng.uniform(5, 500, n).round(2),
        "discount": rng.uniform(0, 0.3, n).round(3),
        "status": rng.choice(["shipped", "pending", "cancelled", "returned"], n),
        "channel": rng.choice(["web", "retail", "partner"], n),
        "sales_rep": rng.choice([f"Rep {k}" for k in range(25)], n),
        "order_date": dates,
        "notes": rng.choice(["standard", "priority", "gift wrap", "fragile"], n),
    })


def make_steps(df: pd.DataFrame):
    """Two representative StepResult-like objects."""
    class Step:
        op = "group_by"
    class R:
        def __init__(self, d):
            self.step = Step()
            self.calculation = "group_by customer: sum of revenue"
            self.df = d
    g = df.assign(revenue=df.quantity * df.unit_price).groupby("customer").revenue.sum().reset_index()
    g["revenue"] = g["revenue"].round(2)
    g = g.sort_values("revenue", ascending=False).head(30)
    t = df.assign(revenue=df.quantity * df.unit_price).groupby("region").revenue.sum().reset_index()
    t = t.sort_values("revenue", ascending=False).head(30)
    return [R(g), R(t)]


def main() -> None:
    df = make_dataset()
    steps = make_steps(df)
    question = "Which customers generated the most revenue, and how does revenue vary by region?"
    rels = []

    schema_old = app.schema_summary({"orders": df}, rels, sample_rows=5)
    schema_new = app.schema_summary({"orders": df}, rels, sample_rows=5)

    old_results = json.dumps([{
        "operation": r.step.op, "calculation": r.calculation, "rows_returned": len(r.df),
        "result": json.loads(r.df.head(30).to_json(orient="records", date_format="iso"))
    } for r in steps], default=str)[:12000]
    new_results = app.compact_results_json(steps)

    old_plan_msgs = app.CENTRAL_SYSTEM_PROMPT + f"SCHEMA:\n{schema_old}\n\nQUESTION: {question}"
    new_plan_msgs = app.system_prompt_for("planning") + f"SCHEMA:\n{schema_new}\n\nQUESTION: {question}"
    old_expl_msgs = app.CENTRAL_SYSTEM_PROMPT + f"QUESTION: {question}\nRESULTS: {old_results}"
    new_expl_msgs = app.system_prompt_for("explanation") + f"QUESTION: {question}\nRESULTS: {new_results}"

    rows = [
        ("Planning input (system+schema+question)", old_plan_msgs, new_plan_msgs),
        ("Explanation input (system+results)", old_expl_msgs, new_expl_msgs),
    ]
    print("=" * 78)
    print("BEFORE / AFTER ESTIMATED TOKEN COMPARISON (no live provider; ESTIMATED)")
    print("=" * 78)
    tot_old = tot_new = 0
    for label, old, new in rows:
        o, n = est(old), est(new)
        tot_old += o; tot_new += n
        print(f"{label}:")
        print(f"  OLD  chars={len(old):6d}  EST tokens={o:5d}")
        print(f"  NEW  chars={len(new):6d}  EST tokens={n:5d}")
        print(f"  delta={n - o:+d} EST tokens ({((n - o) / o * 100) if o else 0:+.1f}%)")

    print("-" * 78)
    print(f"TOTAL input tokens for 1 question (2 calls), ESTIMATED:")
    print(f"  OLD: {tot_old}    NEW: {tot_new}    saved: {tot_old - tot_new} ({((tot_old - tot_new) / tot_old * 100):.1f}%)")

    # Output limits (hard caps actually sent)
    old_out_cap = 1200 * 2
    new_out_cap = app.PLAN_MAX_TOKENS + app.EXPLANATION_MAX_TOKENS
    print(f"Output cap (2 calls): OLD={old_out_cap}  NEW={new_out_cap}  saved={old_out_cap - new_out_cap}")

    # Estimated cost at registry price for the configured OpenRouter model
    price = app.PRICING_REGISTRY["aion-labs/aion-2.0"]
    old_cost = tot_old * price["input_price"] + old_out_cap * price["output_price"]
    new_cost = tot_new * price["input_price"] + new_out_cap * price["output_price"]
    print(f"Worst-case ESTIMATED cost (input + full output cap, aion-labs/aion-2.0 registry price):")
    print(f"  OLD=${old_cost:.6f}  NEW=${new_cost:.6f}  saved=${old_cost - new_cost:.6f} ({((old_cost-new_cost)/old_cost*100):.1f}%)")

    print("-" * 78)
    print("API REQUESTS:")
    print("  OLD: 2 per question (plan + explanation); repeat question = 2 more")
    print("  NEW: 2 per question; identical repeat on unchanged data = 0 (served from cache)")
    print("  Diagnostics test completion is now tracked (was untracked).")
    print("-" * 78)
    print("NOTE: All token figures are ESTIMATED (chars/4), not provider-reported ACTUAL.")
    print("      Quality/completeness must be checked with real provider responses before")
    print("      treating these savings as verified.")


if __name__ == "__main__":
    main()
