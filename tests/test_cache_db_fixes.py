"""Step 9A.1 regression tests — fingerprint integrity, schema markers, model capture.

All databases are temporary. The production ai_usage.db is never opened here.
"""
import json
import os
import sqlite3
import tempfile
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd
import pytest

import ai_data_analyst_pro as app
import usage_tracker as ut


PLAN = json.dumps({"steps": [{"op": "aggregate", "table": "t", "measure": "v",
                             "agg": "sum", "purpose": "total"}],
                   "assumptions": [], "needs_clarification": None})


class Settings:
    configured = True

    def __init__(self, model="configured-model"):
        self.model = model
        self.base_url = "https://example.invalid/v1"
        self.api_key = "dummy"
        self.max_tokens = 1200
        self.temperature = 0.2


class Client:
    def __init__(self, returned_model=None, usage=None):
        self.s = Settings()
        self.base = self.s.base_url
        self.last_usage = ut.normalize_usage(usage)
        self.last_finish_reason = None
        self.last_actual_cost_usd = 0.0
        self.last_provider_model = returned_model
        self.calls = 0

    def chat(self, messages, json_mode=False, max_tokens=None, temperature=None):
        self.calls += 1
        return PLAN if json_mode else "Total is shown in the computed result."


def fingerprint(df):
    return app.ai_dataset_fingerprint({"t": df}, None, [])


def base_df(n=200, seed=5):
    rng = np.random.default_rng(seed)
    return pd.DataFrame({"v": rng.uniform(1, 100, n), "g": rng.choice(["a", "b", "c"], n)})


def analyst_for(client, df):
    prepared = app.prepare_frame(df)
    eng = app.QueryEngine({"t": prepared})
    return app.AIAnalyst(eng, {"t": prepared}, [], client, allow_external=True)


@pytest.fixture(autouse=True)
def isolate_global_tracker(tmp_path, monkeypatch):
    """Never let any test in this module reach the production ai_usage.db."""
    t = ut.UsageTracker(str(tmp_path / "global_tracker.db"))
    monkeypatch.setattr(ut, "_tracker", t)
    return t


@pytest.fixture
def clean_caches():
    app._AI_ANSWER_CACHE.clear()
    app._AI_CONTEXT_CACHE.clear()
    yield
    app._AI_ANSWER_CACHE.clear()
    app._AI_CONTEXT_CACHE.clear()


@pytest.fixture
def tmp_tracker(tmp_path, monkeypatch):
    t = ut.UsageTracker(str(tmp_path / "u.db"))
    monkeypatch.setattr(ut, "_tracker", t)
    return t


# ---------------------------------------------------------------------------
# FIX #1 — full-dataset fingerprint
# ---------------------------------------------------------------------------

def test_unchanged_dataset_same_fingerprint():
    a = base_df()
    assert fingerprint(a) == fingerprint(a.copy())


def test_first_row_change():
    a = base_df()
    b = a.copy(); b.loc[0, "v"] += 1000
    assert fingerprint(a) != fingerprint(b)


def test_last_row_change():
    a = base_df()
    b = a.copy(); b.iloc[-1, b.columns.get_loc("v")] += 1000
    assert fingerprint(a) != fingerprint(b)


def test_unsampled_middle_row_change():
    """The exact Step 9A stale-cache scenario."""
    a = base_df(n=200)
    b = a.copy(); b.loc[100, "v"] += 100000
    assert fingerprint(a) != fingerprint(b)


def test_column_name_change():
    a = base_df()
    assert fingerprint(a) != fingerprint(a.rename(columns={"v": "value"}))


def test_column_order_change():
    a = base_df()
    b = a[["g", "v"]]
    assert fingerprint(a) != fingerprint(b)


def test_dtype_change():
    a = base_df()
    b = a.copy(); b["v"] = b["v"].astype("float32")
    assert fingerprint(a) != fingerprint(b)


def test_dimension_change():
    a = base_df()
    assert fingerprint(a) != fingerprint(a.head(199))


def test_nan_and_none_values():
    a = pd.DataFrame({"v": [1.0, np.nan, None, 3.0], "g": ["a", None, "b", "c"]})
    b = a.copy(); b.loc[2, "v"] = 9.0
    assert fingerprint(a) == fingerprint(pd.DataFrame({"v": [1.0, np.nan, None, 3.0], "g": ["a", None, "b", "c"]}))
    assert fingerprint(a) != fingerprint(b)


def test_mixed_types():
    a = pd.DataFrame({"x": [1, "two", 3.0, True, None], "d": pd.to_datetime(["2024-01-01"] * 5)})
    assert isinstance(fingerprint(a), str) and len(fingerprint(a)) == 64


def test_large_dataset():
    a = base_df(n=25000)
    b = a.copy(); b.loc[12500, "v"] += 1.0
    assert fingerprint(a) != fingerprint(b)


def test_identical_datasets_loaded_separately():
    a = base_df(seed=42)
    b = base_df(seed=42)
    assert fingerprint(a) == fingerprint(b)


# ---------------------------------------------------------------------------
# FIX #1 — cache integration
# ---------------------------------------------------------------------------

def test_middle_row_change_invalidates_cached_answer(clean_caches):
    a = base_df(n=200, seed=9)
    b = a.copy(); b.loc[100, "v"] += 100000
    ca, cb = Client(), Client()
    ans_a = analyst_for(ca, a).ask("total v")
    ans_b = analyst_for(cb, b).ask("total v")
    va = float(ans_a.results[0].df["value"].iloc[0])
    vb = float(ans_b.results[0].df["value"].iloc[0])
    assert ca.calls == 2 and cb.calls == 2       # cache missed for changed data
    assert abs(vb - va - 100000) < 0.01          # new answer reflects changed data


def test_unchanged_data_reuses_cached_answer(clean_caches):
    a = base_df(n=200, seed=10)
    b = base_df(n=200, seed=10)
    ca, cb = Client(), Client()
    analyst_for(ca, a).ask("total v")
    analyst_for(cb, b).ask("total v")
    assert ca.calls == 2 and cb.calls == 0
    assert len(app._AI_CONTEXT_CACHE) == 1


def test_force_fresh_still_bypasses_cache(clean_caches):
    df = base_df(n=100, seed=12)
    c = Client()
    an = analyst_for(c, df)
    an.ask("total v")
    an.ask("total v", force_fresh=True)
    assert c.calls == 4


# ---------------------------------------------------------------------------
# FIX #2 — schema marker idempotency
# ---------------------------------------------------------------------------

def marker_count(path):
    conn = sqlite3.connect(path)
    n = conn.execute("SELECT COUNT(1) FROM ai_usage_log WHERE request_id = ?", ("__schema__",)).fetchone()[0]
    conn.close()
    return n


def test_no_marker_on_first_or_repeated_tracker_creation(tmp_path):
    db = str(tmp_path / "markers.db")
    ut.UsageTracker(db)
    assert marker_count(db) == 0
    ut.UsageTracker(db)
    ut.UsageTracker(db)
    assert marker_count(db) == 0


def test_ten_trackers_marker_count_stable(tmp_path):
    db = str(tmp_path / "many.db")
    for _ in range(10):
        ut.UsageTracker(db)
    assert marker_count(db) == 0


def test_reopen_does_not_duplicate(tmp_path):
    db = str(tmp_path / "reopen.db")
    t = ut.UsageTracker(db)
    t.record(provider="p", model="m", task_type="other", input_tokens=1,
             output_tokens=1, total_tokens=2, duration_ms=1, success=True)
    ut.UsageTracker(db)
    ut.UsageTracker(db)
    assert marker_count(db) == 0
    assert ut.UsageTracker(db).get_summary()["total_requests"] == 1


def test_existing_markers_and_records_preserved(tmp_path):
    db = str(tmp_path / "legacy.db")
    conn = sqlite3.connect(db)
    conn.execute("""CREATE TABLE ai_usage_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT, request_id TEXT NOT NULL, timestamp TEXT,
        provider TEXT, model TEXT, task_type TEXT, input_tokens INTEGER, output_tokens INTEGER,
        total_tokens INTEGER, estimated_cost_usd REAL, actual_cost_usd REAL, duration_ms INTEGER,
        success INTEGER, error_category TEXT, streaming INTEGER, retry_count INTEGER,
        session_id TEXT, notes TEXT)""")
    conn.execute("INSERT INTO ai_usage_log (request_id, timestamp, provider, model, task_type) "
                 "VALUES ('__schema__', 'old1', '', '', 'unknown')")
    conn.execute("INSERT INTO ai_usage_log (request_id, timestamp, provider, model, task_type) "
                 "VALUES ('__schema__', 'old2', '', '', 'unknown')")
    conn.execute("INSERT INTO ai_usage_log (request_id, timestamp, provider, model, task_type, input_tokens, output_tokens, total_tokens, success) "
                 "VALUES ('old-record', 'old3', 'p', 'm', 'planning', 10, 5, 15, 1)")
    conn.commit(); conn.close()

    t = ut.UsageTracker(db)  # migration must not fail on duplicates
    assert marker_count(db) == 2
    assert t.get_summary()["total_requests"] == 1
    assert t.get_recent()[0]["request_id"] == "old-record"


def test_concurrent_initialization_safe(tmp_path):
    db = str(tmp_path / "concurrent.db")
    with ThreadPoolExecutor(max_workers=5) as ex:
        list(ex.map(lambda _: ut.UsageTracker(db), range(10)))
    assert marker_count(db) == 0


def test_stats_exclude_any_legacy_markers(tmp_path):
    db = str(tmp_path / "stats.db")
    t = ut.UsageTracker(db)
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO ai_usage_log (request_id, timestamp, provider, model, task_type, input_tokens, output_tokens, total_tokens, success) "
                 "VALUES ('__schema__', 'x', '', '', 'unknown', 999, 999, 999, 1)")
    conn.commit(); conn.close()
    assert t.get_summary()["total_requests"] == 0
    assert all(r["request_id"] != "__schema__" for r in t.get_recent())


def test_dashboard_data_layer_loads(tmp_path):
    db = str(tmp_path / "dash.db")
    t = ut.UsageTracker(db)
    t.record(provider="p", model="m", task_type="planning", input_tokens=5,
             output_tokens=2, total_tokens=7, duration_ms=10, success=True)
    assert callable(app.render_usage_dashboard)
    assert len(t.get_recent()) == 1
    assert "total_requests" in t.get_summary()


# ---------------------------------------------------------------------------
# FIX #3 — provider-returned model name
# ---------------------------------------------------------------------------

def _chat_with_payload(monkeypatch, payload):
    client = app.OpenAICompatClient(Settings())
    monkeypatch.setattr(client, "_request", lambda *a, **k: payload)
    text = client.chat([{"role": "user", "content": "hi"}])
    return client, text


def test_same_model_reported(monkeypatch, tmp_tracker):
    payload = {"model": "configured-model", "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
               "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7}}
    client, _ = _chat_with_payload(monkeypatch, payload)
    assert client.last_provider_model == "configured-model"
    ut.record_ai_call(provider=client.base, model=client.s.model, task_type="planning",
                      success=True, duration_ms=1, input_tokens=5, output_tokens=2,
                      **app._model_meta(client))
    row = tmp_tracker.get_recent()[0]
    assert row["returned_model"] == "configured-model"
    assert row["model_source"] == "provider"
    client.close()


def test_different_model_alias_captured(monkeypatch, tmp_tracker):
    payload = {"model": "alias/router-v2", "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
               "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7}}
    client, _ = _chat_with_payload(monkeypatch, payload)
    assert client.last_provider_model == "alias/router-v2"
    ut.record_ai_call(provider=client.base, model=client.s.model, task_type="planning",
                      success=True, duration_ms=1, input_tokens=5, output_tokens=2,
                      **app._model_meta(client))
    row = tmp_tracker.get_recent()[0]
    assert row["configured_model"] == "configured-model"
    assert row["returned_model"] == "alias/router-v2"
    assert row["model"] == "configured-model"  # backwards-compatible filter field
    client.close()


def test_provider_omits_model_uses_configured(monkeypatch, tmp_tracker):
    payload = {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
               "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7}}
    client, _ = _chat_with_payload(monkeypatch, payload)
    assert client.last_provider_model is None
    ut.record_ai_call(provider=client.base, model=client.s.model, task_type="planning",
                      success=True, duration_ms=1, input_tokens=5, output_tokens=2,
                      **app._model_meta(client))
    row = tmp_tracker.get_recent()[0]
    assert row["returned_model"] == ""
    assert row["model_source"] == "configured"
    assert row["model"] == "configured-model"
    client.close()


def test_usage_omitted_stays_estimated(monkeypatch, tmp_tracker):
    payload = {"model": "configured-model", "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}
    client, _ = _chat_with_payload(monkeypatch, payload)
    assert client.last_usage["available"] is False
    ut.record_ai_call(provider=client.base, model=client.s.model, task_type="planning",
                      success=True, duration_ms=1,
                      input_tokens=app.estimate_tokens("hi"), output_tokens=1,
                      tokens_source="estimated", **app._model_meta(client))
    assert tmp_tracker.get_recent()[0]["tokens_source"] == "estimated"
    client.close()


def test_existing_rows_and_filters_still_work(tmp_tracker):
    tmp_tracker.record(provider="p", model="old-model", task_type="planning",
                       input_tokens=1, output_tokens=1, total_tokens=2,
                       duration_ms=1, success=True)  # no new kwargs
    tmp_tracker.record(provider="p", model="new-model", task_type="explanation",
                       input_tokens=2, output_tokens=1, total_tokens=3,
                       duration_ms=1, success=True, configured_model="new-model",
                       returned_model="alias", model_source="provider")
    assert len(tmp_tracker.get_recent()) == 2
    assert len(tmp_tracker.get_recent(model="old-model")) == 1
    assert set(tmp_tracker.get_task_breakdown()) == {"planning", "explanation"}
    assert tmp_tracker.get_recent()[0]["model_source"] in ("provider", "configured")
