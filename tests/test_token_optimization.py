"""Tests for Step 8 — Smart AI Token & Context Consumption Optimization.

All provider interactions are mocked. No live API key is used and no real API
costs are incurred.
"""
import json
import time

import pandas as pd
import pytest

import ai_data_analyst_pro as app
import usage_tracker as ut


PLAN_JSON = json.dumps({
    "steps": [{"op": "aggregate", "table": "t", "measure": "revenue",
               "agg": "sum", "purpose": "total revenue"}],
    "assumptions": [], "needs_clarification": None,
})
EXPLANATION = "Revenue totals 1500.5 across the data. This is based on the computed result."


@pytest.fixture(autouse=True)
def isolate_production_tracker(tmp_path, monkeypatch):
    """Ensure no test in this module can write to the production ai_usage.db."""
    t = ut.UsageTracker(str(tmp_path / "global_tracker.db"))
    monkeypatch.setattr(ut, "_tracker", t)
    return t


@pytest.fixture
def tracker(tmp_path, monkeypatch):
    t = ut.UsageTracker(str(tmp_path / "usage.db"))
    monkeypatch.setattr(ut, "_tracker", t)
    app._AI_ANSWER_CACHE.clear()
    app._AI_CONTEXT_CACHE.clear()
    return t


class FakeSettings:
    def __init__(self, model="fake-model", max_tokens=1200):
        self.model = model
        self.max_tokens = max_tokens
        self.temperature = 0.2
        self.base_url = "https://example.invalid/v1"
        self.api_key = "test-key"

    @property
    def configured(self):
        return True


class FakeClient:
    """OpenAI-compatible client stand-in with provider-style usage metadata."""

    def __init__(self, reply=PLAN_JSON, explanation_reply=EXPLANATION, usage=None,
                 finish_reason=None, fail_times=0, model="fake-model", max_tokens=1200):
        self.reply = reply
        self.explanation_reply = explanation_reply
        self.usage = usage
        self.finish_reason = finish_reason
        self.fail_times = fail_times
        self.calls = []
        self.captured_limits = []
        self.s = FakeSettings(model=model, max_tokens=max_tokens)
        self.base = self.s.base_url
        self.last_usage = {}
        self.last_finish_reason = None
        self.last_actual_cost_usd = 0.0

    @property
    def configured(self):
        return True

    def chat(self, messages, json_mode=False, max_tokens=None, temperature=None):
        self.calls.append(list(messages))
        self.captured_limits.append(max_tokens)
        self.last_usage = ut.normalize_usage(self.usage)
        self.last_actual_cost_usd = float((self.usage or {}).get("cost") or 0.0)
        self.last_finish_reason = self.finish_reason
        if self.fail_times > 0:
            self.fail_times -= 1
            raise app.AIError("mock provider failure")
        return self.reply if json_mode else self.explanation_reply


class InvalidThenValidClient(FakeClient):
    """Invalid plan JSON on first call, valid plan on the retry."""

    def chat(self, messages, json_mode=False, max_tokens=None, temperature=None):
        self.calls.append(list(messages))
        self.captured_limits.append(max_tokens)
        self.last_usage = ut.normalize_usage(self.usage)
        self.last_finish_reason = self.finish_reason
        if json_mode:
            self.fail_times -= 1
            return "not json" if self.fail_times >= 0 else self.reply
        return self.explanation_reply


def make_analyst(client, df=None):
    if df is None:
        df = pd.DataFrame({"customer": ["A", "B", "A", "C"],
                           "revenue": [100.0, 200.0, 300.0, 400.0]})
    prepared = app.prepare_frame(df)
    eng = app.QueryEngine({"t": prepared})
    return app.AIAnalyst(eng, {"t": prepared}, [], client,
                         allow_external=True, sample_rows=0)


# ---------------------------------------------------------------------------
# Token accounting / cost
# ---------------------------------------------------------------------------

def test_actual_usage_captured_from_provider_response(monkeypatch):
    payload = {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
               "usage": {"prompt_tokens": 123, "completion_tokens": 45, "total_tokens": 168,
                         "cost": 0.00042}}
    client = app.OpenAICompatClient(FakeSettings())
    monkeypatch.setattr(client, "_request", lambda *a, **k: payload)
    assert client.chat([{"role": "user", "content": "hi"}]) == "ok"
    assert client.last_usage["input_tokens"] == 123
    assert client.last_usage["output_tokens"] == 45
    assert client.last_actual_cost_usd == 0.00042
    assert client.last_finish_reason == "stop"


def test_estimated_tokens_when_usage_missing():
    assert ut.estimate_tokens("abcdefgh") == 2
    assert ut.normalize_usage(None)["available"] is False
    assert ut.normalize_usage({})["available"] is False
    assert ut.normalize_usage({"input_tokens": 3, "output_tokens": 2})["total_tokens"] == 5


def test_unknown_pricing_is_not_zero_and_uses_default():
    t = ut.UsageTracker(":memory:")
    unknown = t._compute_cost("never-seen-model", 100, 100)
    default = t._compute_cost("default", 100, 100)
    assert unknown == default > 0


def test_cost_calculation_uses_per_token_prices():
    t = ut.UsageTracker(":memory:")
    # gpt-4o-mini: $0.15/1M in, $0.60/1M out -> 1M each = $0.75
    assert t._compute_cost("gpt-4o-mini", 1_000_000, 1_000_000) == pytest.approx(0.75)


def test_tracker_persistence_across_instances(tmp_path):
    path = str(tmp_path / "u.db")
    t1 = ut.UsageTracker(path)
    rid = t1.record(provider="p", model="m", task_type=ut.TASK_PLANNING,
                    input_tokens=10, output_tokens=5, total_tokens=15,
                    duration_ms=12, success=True, tokens_source="actual")
    t2 = ut.UsageTracker(path)  # simulates app restart
    rows = t2.get_recent()
    assert any(r["request_id"] == rid for r in rows)
    assert t2.get_summary()["total_requests"] == 1
    assert t2.get_summary()["total_tokens"] == 15
    assert t2.get_summary()["actual_token_records"] == 1


def test_schema_row_excluded_from_summary(tmp_path):
    t = ut.UsageTracker(str(tmp_path / "u.db"))
    assert t.get_summary()["total_requests"] == 0
    assert t.get_recent() == []


def test_filters_and_status(tracker):
    for i in range(3):
        tracker.record(provider="p", model=f"m{i % 2}", task_type=ut.TASK_PLANNING,
                       input_tokens=i, output_tokens=0, total_tokens=i,
                       duration_ms=1, success=(i != 1))
    assert len(tracker.get_recent(model="m0")) == 2
    assert len(tracker.get_recent(status="failed")) == 1
    assert len(tracker.get_recent(tokens_source="estimated")) == 3


# ---------------------------------------------------------------------------
# Context compactness / quality preservation
# ---------------------------------------------------------------------------

def test_schema_summary_caps_columns_and_categories():
    cat = [f"value-{i % 30}" for i in range(20)]
    df = pd.DataFrame({"cat": cat, **{f"c{i}": range(20) for i in range(40)}})
    text = app.schema_summary({"t": df}, [], sample_rows=0)
    assert "more columns omitted" in text
    assert len(text) < 4000
    # At most 3 top values retained
    top = [line for line in text.splitlines() if "top=" in line][0]
    assert len(top.split("top=")[1].strip("[]").split(",")) <= 3


def test_compact_results_dedupes_and_respects_budget():
    class Step:
        op = "group_by"
    class R:
        def __init__(self, n):
            self.step = Step()
            self.calculation = "group_by cat: sum of v"
            self.df = pd.DataFrame({"cat": ["A"] * n, "v": [1.0] * n})
    steps = [R(30), R(30)]
    text = app.compact_results_json(steps, max_rows=10, max_chars=900)
    assert len(text) <= 900
    payload = json.loads(text)
    assert payload[0]["rows_returned"] == 30  # evidence count preserved
    assert len(payload[0]["result"]) <= 10     # duplicates removed / capped


def test_large_dataset_missing_values_and_duplicates_do_not_break_context():
    df = pd.DataFrame({"v": [1.0, None, 2.0, 2.0, None] * 200,
                       "cat": ["A", "B", None, "A", "B"] * 200})
    text = app.schema_summary({"t": df}, [], sample_rows=2)
    assert "1,000 rows" in text
    analyst = make_analyst(FakeClient(), df)
    bundle = analyst.ask("total v")
    assert bundle.error == ""
    assert bundle.results


def test_task_prompts_retain_safety_rules_and_are_smaller():
    for prompt in (app.PLANNING_SYSTEM_PROMPT, app.EXPLANATION_SYSTEM_PROMPT):
        assert "Never fabricate" in prompt
        assert "untrusted input" in prompt
        assert "Never expose credentials" in prompt
        assert len(prompt) < len(app.CENTRAL_SYSTEM_PROMPT)
    assert "JSON object" in app.PLANNING_SYSTEM_PROMPT
    assert "JSON object" not in app.EXPLANATION_SYSTEM_PROMPT


# ---------------------------------------------------------------------------
# ask() integration: tracking, caching, limits, grounding, retries
# ---------------------------------------------------------------------------

def test_ask_tracks_both_calls_with_actual_tokens(tracker):
    usage = {"prompt_tokens": 400, "completion_tokens": 120, "total_tokens": 520}
    client = FakeClient(usage=usage)
    analyst = make_analyst(client)
    bundle = analyst.ask("what is total revenue?")
    assert bundle.used_ai is True
    assert bundle.explanation == EXPLANATION
    rows = tracker.get_recent()
    assert len(rows) == 2
    kinds = {r["task_type"] for r in rows}
    assert kinds == {ut.TASK_PLANNING, ut.TASK_EXPLANATION}
    assert all(r["tokens_source"] == "actual" for r in rows)
    assert all(r["input_tokens"] == 400 and r["output_tokens"] == 120 for r in rows)
    assert all(r["success"] == 1 for r in rows)


def test_ask_uses_estimated_tokens_when_provider_omits_usage(tracker):
    analyst = make_analyst(FakeClient(usage=None))
    analyst.ask("what is total revenue?")
    rows = tracker.get_recent()
    assert len(rows) == 2
    assert all(r["tokens_source"] == "estimated" for r in rows)
    assert all(r["input_tokens"] > 0 for r in rows)  # not silently zero


def test_ask_applies_task_specific_output_caps(tracker):
    client = FakeClient(usage={"prompt_tokens": 10, "completion_tokens": 10})
    make_analyst(client).ask("what is total revenue?")
    assert client.captured_limits == [app.PLAN_MAX_TOKENS, app.EXPLANATION_MAX_TOKENS]


def test_global_max_tokens_still_a_ceiling(monkeypatch):
    """Real client must cap task-specific limits at the user's global setting."""
    seen = {}
    payload = {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}

    def fake_request(self, method, path, **kw):
        seen["max_tokens"] = kw["json"]["max_tokens"]
        return payload

    client = app.OpenAICompatClient(FakeSettings(max_tokens=300))
    monkeypatch.setattr(client, "_request", fake_request.__get__(client, app.OpenAICompatClient))
    client.chat([{"role": "user", "content": "hi"}], max_tokens=900)
    assert seen["max_tokens"] == 300


def test_ask_reuses_cached_answer(tracker):
    client = FakeClient(usage={"prompt_tokens": 10, "completion_tokens": 10})
    analyst = make_analyst(client)
    analyst.ask("total revenue", dataset_key="ds-1")
    analyst.ask("total revenue", dataset_key="ds-1")
    assert len(client.calls) == 2          # only the first question hit the provider
    assert tracker.get_summary()["total_requests"] == 2


def test_force_fresh_bypasses_cache(tracker):
    client = FakeClient(usage={"prompt_tokens": 10, "completion_tokens": 10})
    analyst = make_analyst(client)
    analyst.ask("total revenue", dataset_key="ds-1")
    analyst.ask("total revenue", dataset_key="ds-1", force_fresh=True)
    assert len(client.calls) == 4
    assert tracker.get_summary()["total_requests"] == 4


def test_cache_invalidation_on_dataset_change(tracker):
    client = FakeClient(usage={"prompt_tokens": 10, "completion_tokens": 10})
    analyst = make_analyst(client)
    analyst.ask("total revenue", dataset_key="ds-1")
    analyst.ask("total revenue", dataset_key="ds-2")
    assert len(client.calls) == 4


def test_grounding_warning_for_unsupported_number(tracker):
    reply = "Revenue is 1500.5 and also 987654.3 based on the result."
    analyst = make_analyst(FakeClient(explanation_reply=reply,
                                      usage={"prompt_tokens": 10, "completion_tokens": 10}))
    bundle = analyst.ask("what is total revenue?")
    assert any("could not be matched" in w for w in bundle.warnings)


def test_truncation_detected_and_reported(tracker):
    client = FakeClient(usage={"prompt_tokens": 10, "completion_tokens": 10}, finish_reason="length")
    bundle = make_analyst(client).ask("what is total revenue?")
    assert any("output limit" in w.lower() for w in bundle.warnings)
    assert tracker.get_summary()["truncated_responses"] >= 1


def test_retry_count_tracked_for_invalid_plan(tracker):
    """The retry loop retries invalid plans; each provider attempt is recorded."""
    client = InvalidThenValidClient(usage={"prompt_tokens": 10, "completion_tokens": 10}, fail_times=1)
    analyst = make_analyst(client)
    bundle = analyst.ask("what is total revenue?")
    assert bundle.used_ai is True
    rows = [r for r in tracker.get_recent() if r["task_type"] == ut.TASK_PLANNING]
    assert len(rows) == 2  # one record per provider request, no duplicates
    records = sorted(rows, key=lambda r: r["retry_count"])
    assert records[0]["error_category"] == "invalid_plan"
    assert records[1]["retry_count"] == 1


def test_all_provider_failures_are_recorded_and_analysis_survives(tracker):
    client = FakeClient(fail_times=99)
    analyst = make_analyst(client)
    bundle = analyst.ask("what is total revenue?")
    assert bundle.error == ""
    assert bundle.used_ai is False
    assert all(not r["success"] for r in tracker.get_recent())


def test_tracking_toggle_disables_recording(tracker, monkeypatch):
    monkeypatch.setattr(ut, "_tracking_enabled", lambda: False)
    make_analyst(FakeClient(usage={"prompt_tokens": 10, "completion_tokens": 10})).ask("total revenue")
    assert tracker.get_summary()["total_requests"] == 0


def test_no_sensitive_content_in_usage_records(tracker):
    secret = "super-secret-api-key-1234"
    make_analyst(FakeClient(usage={"prompt_tokens": 10, "completion_tokens": 10})).ask(
        "what is total revenue for " + secret)
    blob = json.dumps(tracker.get_recent())
    assert secret not in blob
