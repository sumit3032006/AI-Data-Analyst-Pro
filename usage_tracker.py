"""AI usage tracking for AI Data Analyst Pro.

Stores one row per AI provider request in a local SQLite database (``storage/ai_usage.db``).
Only metadata is stored: provider, model, token counts, cost, timing, status.
Prompts, answers, data and API keys are NEVER written here.

Public API (imported by ai_data_analyst_pro.py and the test-suite):
    get_tracker, record_ai_call, UsageTracker, normalize_usage, estimate_tokens,
    PRICING_REGISTRY, TASK_PLANNING, TASK_EXPLANATION, TASK_OTHER
"""
from __future__ import annotations

import math
import os
import sqlite3
import threading
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Optional

TASK_PLANNING = "planning"
TASK_EXPLANATION = "explanation"
TASK_OTHER = "other"

# USD per 1 million tokens (input, output). These are ESTIMATES used only when the provider
# does not report a cost itself. Unknown models fall back to "default" (never silently zero).
PRICING_REGISTRY: dict[str, dict[str, float]] = {
    "default": {"input": 1.00, "output": 3.00},
    "gpt-4o-mini": {"input": 0.15, "output": 0.60},
    "gpt-4o": {"input": 2.50, "output": 10.00},
    "gpt-4-turbo": {"input": 10.00, "output": 30.00},
    "gpt-4.1-mini": {"input": 0.40, "output": 1.60},
    "gpt-4.1": {"input": 2.00, "output": 8.00},
    "o3-mini": {"input": 1.10, "output": 4.40},
    "claude-3-5-haiku": {"input": 0.80, "output": 4.00},
    "claude-3-5-sonnet": {"input": 3.00, "output": 15.00},
    "claude-3-haiku": {"input": 0.25, "output": 1.25},
    "llama-3.1-8b": {"input": 0.05, "output": 0.08},
    "llama-3.3-70b": {"input": 0.60, "output": 0.80},
}

_CORE_COLUMNS = (
    "id INTEGER PRIMARY KEY AUTOINCREMENT, request_id TEXT NOT NULL, timestamp TEXT, provider TEXT, model TEXT, "
    "task_type TEXT, input_tokens INTEGER DEFAULT 0, output_tokens INTEGER DEFAULT 0, total_tokens INTEGER DEFAULT 0, "
    "estimated_cost_usd REAL DEFAULT 0, actual_cost_usd REAL DEFAULT 0, duration_ms INTEGER DEFAULT 0, "
    "success INTEGER DEFAULT 1, error_category TEXT, streaming INTEGER DEFAULT 0, retry_count INTEGER DEFAULT 0, "
    "session_id TEXT, notes TEXT"
)
# Columns added in later versions. Older databases are migrated in place (nothing is deleted).
_MIGRATIONS: dict[str, str] = {
    "tokens_source": "TEXT DEFAULT 'estimated'",
    "finish_reason": "TEXT",
    "configured_model": "TEXT",
    "returned_model": "TEXT DEFAULT ''",
    "model_source": "TEXT DEFAULT 'configured'",
}
_SCHEMA_MARKER = "__schema__"  # legacy marker rows from old versions: kept, but never counted
_INIT_LOCK = threading.RLock()


def estimate_tokens(text: Any) -> int:
    """Cheap, provider-independent estimate (~4 characters per token)."""
    s = "" if text is None else str(text)
    return (len(s) + 3) // 4


def _int(v: Any) -> int:
    try:
        return max(0, int(v))
    except (TypeError, ValueError):
        return 0


def normalize_usage(usage: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Normalise a provider 'usage' object (OpenAI style or input/output style)."""
    out: dict[str, Any] = {"available": False, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "cost": 0.0}
    if not isinstance(usage, dict) or not usage:
        return out
    has_in = any(k in usage for k in ("prompt_tokens", "input_tokens"))
    has_out = any(k in usage for k in ("completion_tokens", "output_tokens"))
    tin = _int(usage.get("prompt_tokens", usage.get("input_tokens")))
    tout = _int(usage.get("completion_tokens", usage.get("output_tokens")))
    total = _int(usage.get("total_tokens")) or (tin + tout)
    try:
        cost = float(usage.get("cost") or 0.0)
    except (TypeError, ValueError):
        cost = 0.0
    out.update({"available": bool(has_in or has_out or usage.get("total_tokens")),
                "input_tokens": tin, "output_tokens": tout, "total_tokens": total, "cost": cost})
    return out


def _tracking_enabled() -> bool:
    """User toggle (Settings → AI usage). Defaults to on; never raises."""
    try:
        import streamlit as st  # imported lazily so the module also works without Streamlit

        return bool(st.session_state.get("ai_usage_tracking", True))
    except Exception:  # noqa: BLE001
        return True


def _clean(v: Any, limit: int = 200) -> str:
    return "" if v is None else str(v).replace("\n", " ")[:limit]


def _day(v: Any) -> Optional[str]:
    if v in (None, ""):
        return None
    if isinstance(v, (datetime, date)):
        return v.strftime("%Y-%m-%d")
    return str(v)[:10]


class UsageTracker:
    """SQLite-backed usage log. Safe to create many times and from several threads."""

    def __init__(self, db_path: str | os.PathLike[str] = ":memory:") -> None:
        self.db_path = str(db_path)
        self._lock = threading.RLock()
        self._memory = self.db_path == ":memory:"
        self._mem_conn: Optional[sqlite3.Connection] = None
        if not self._memory:
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    # ---- connection helpers -------------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        if self._memory:
            if self._mem_conn is None:
                self._mem_conn = sqlite3.connect(":memory:", check_same_thread=False)
                self._mem_conn.row_factory = sqlite3.Row
            return self._mem_conn
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    def _run(self, sql: str, params: tuple = (), *, write: bool = False) -> list[sqlite3.Row]:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(sql, params)
                rows = cur.fetchall() if not write else []
                if write:
                    conn.commit()
                return rows
            finally:
                if not self._memory:
                    conn.close()

    def _init_schema(self) -> None:
        with _INIT_LOCK, self._lock:
            conn = self._connect()
            try:
                conn.execute(f"CREATE TABLE IF NOT EXISTS ai_usage_log ({_CORE_COLUMNS})")
                have = {r["name"] for r in conn.execute("PRAGMA table_info(ai_usage_log)").fetchall()}
                for col, ddl in _MIGRATIONS.items():
                    if col not in have:
                        try:
                            conn.execute(f"ALTER TABLE ai_usage_log ADD COLUMN {col} {ddl}")
                        except sqlite3.OperationalError as exc:  # another process added it first
                            if "duplicate column" not in str(exc).lower():
                                raise
                conn.execute("CREATE INDEX IF NOT EXISTS idx_ai_usage_ts ON ai_usage_log(timestamp)")
                conn.commit()
            finally:
                if not self._memory:
                    conn.close()

    # ---- pricing --------------------------------------------------------------------------
    @staticmethod
    def _price_for(model: str) -> dict[str, float]:
        m = (model or "").lower()
        if m.endswith(":free"):
            return {"input": 0.0, "output": 0.0}
        if m in PRICING_REGISTRY:
            return PRICING_REGISTRY[m]
        bare = m.split("/")[-1]
        best = None
        for key in PRICING_REGISTRY:
            if key != "default" and key in bare and (best is None or len(key) > len(best)):
                best = key  # longest match wins: "gpt-4o-mini" beats "gpt-4o"
        return PRICING_REGISTRY[best or "default"]

    def _compute_cost(self, model: str, input_tokens: int, output_tokens: int) -> float:
        p = self._price_for(model)
        return (_int(input_tokens) * p["input"] + _int(output_tokens) * p["output"]) / 1_000_000

    # ---- write ----------------------------------------------------------------------------
    def record(self, *, provider: str, model: str, task_type: str = TASK_OTHER, input_tokens: int = 0,
               output_tokens: int = 0, total_tokens: Optional[int] = None, duration_ms: int = 0, success: bool = True,
               error_category: str = "", streaming: bool = False, retry_count: int = 0, session_id: str = "",
               notes: str = "", tokens_source: str = "estimated", finish_reason: Optional[str] = None,
               actual_cost_usd: float = 0.0, configured_model: Optional[str] = None, returned_model: str = "",
               model_source: Optional[str] = None, **_ignored: Any) -> str:
        tin, tout = _int(input_tokens), _int(output_tokens)
        total = _int(total_tokens) if total_tokens is not None else tin + tout
        rid = uuid.uuid4().hex
        model = _clean(model, 120) or "unknown"
        cfg_model = _clean(configured_model, 120) or model
        returned = _clean(returned_model, 120)
        src = model_source or ("provider" if returned else "configured")
        try:
            actual = float(actual_cost_usd or 0.0)
        except (TypeError, ValueError):
            actual = 0.0
        self._run(
            "INSERT INTO ai_usage_log (request_id, timestamp, provider, model, task_type, input_tokens, output_tokens, "
            "total_tokens, estimated_cost_usd, actual_cost_usd, duration_ms, success, error_category, streaming, "
            "retry_count, session_id, notes, tokens_source, finish_reason, configured_model, returned_model, model_source) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (rid, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"), _clean(provider, 200), model,
             _clean(task_type, 40) or TASK_OTHER, tin, tout, total, self._compute_cost(model, tin, tout), actual,
             _int(duration_ms), 1 if success else 0, _clean(error_category, 60), 1 if streaming else 0, _int(retry_count),
             _clean(session_id, 60), _clean(notes, 120), "actual" if tokens_source == "actual" else "estimated",
             _clean(finish_reason, 40) or None, cfg_model, returned, src),
            write=True)
        return rid

    # ---- read -----------------------------------------------------------------------------
    @staticmethod
    def _where(provider: Optional[str] = None, model: Optional[str] = None, task_type: Optional[str] = None,
               status: Optional[str] = None, tokens_source: Optional[str] = None, start_date: Any = None,
               end_date: Any = None) -> tuple[str, list[Any]]:
        clauses, params = ["request_id != ?"], [_SCHEMA_MARKER]
        if provider:
            clauses.append("provider LIKE ?"); params.append(f"%{provider}%")
        if model:
            clauses.append("(model = ? OR configured_model = ? OR returned_model = ?)"); params += [model, model, model]
        if task_type:
            clauses.append("task_type = ?"); params.append(task_type)
        if status in ("success", "failed"):
            clauses.append("success = ?"); params.append(1 if status == "success" else 0)
        if tokens_source:
            clauses.append("COALESCE(tokens_source,'estimated') = ?"); params.append(tokens_source)
        s, e = _day(start_date), _day(end_date)
        if s:
            clauses.append("substr(timestamp,1,10) >= ?"); params.append(s)
        if e:
            clauses.append("substr(timestamp,1,10) <= ?"); params.append(e)
        return " AND ".join(clauses), params

    def get_recent(self, limit: int = 200, **filters: Any) -> list[dict[str, Any]]:
        where, params = self._where(**filters)
        rows = self._run(f"SELECT * FROM ai_usage_log WHERE {where} ORDER BY id DESC LIMIT ?", (*params, max(1, int(limit))))
        out = []
        for r in rows:
            d = dict(r)
            for k in ("input_tokens", "output_tokens", "total_tokens", "duration_ms", "retry_count", "success"):
                d[k] = _int(d.get(k))
            d["estimated_cost_usd"] = float(d.get("estimated_cost_usd") or 0.0)
            d["actual_cost_usd"] = float(d.get("actual_cost_usd") or 0.0)
            d["tokens_source"] = d.get("tokens_source") or "estimated"
            d["model_source"] = d.get("model_source") or "configured"
            d["configured_model"] = d.get("configured_model") or d.get("model") or ""
            d["returned_model"] = d.get("returned_model") or ""
            out.append(d)
        return out

    def get_summary(self, **filters: Any) -> dict[str, Any]:
        where, params = self._where(**filters)
        r = self._run(
            "SELECT COUNT(*) n, COALESCE(SUM(input_tokens),0) i, COALESCE(SUM(output_tokens),0) o, "
            "COALESCE(SUM(total_tokens),0) t, "
            "COALESCE(SUM(CASE WHEN actual_cost_usd > 0 THEN actual_cost_usd ELSE estimated_cost_usd END),0) c, "
            "COALESCE(AVG(duration_ms),0) d, COALESCE(SUM(success),0) s, "
            "COALESCE(SUM(CASE WHEN COALESCE(tokens_source,'estimated')='actual' THEN 1 ELSE 0 END),0) a, "
            f"COALESCE(SUM(CASE WHEN finish_reason='length' THEN 1 ELSE 0 END),0) tr FROM ai_usage_log WHERE {where}",
            tuple(params))[0]
        n = int(r["n"])
        return {
            "total_requests": n, "total_input_tokens": int(r["i"]), "total_output_tokens": int(r["o"]),
            "total_tokens": int(r["t"]), "estimated_cost_usd": float(r["c"]),
            "average_response_time_ms": int(round(r["d"])), "successful_requests": int(r["s"]),
            "failed_requests": n - int(r["s"]), "success_rate_percent": round(100.0 * int(r["s"]) / n, 1) if n else 0.0,
            "actual_token_records": int(r["a"]), "estimated_token_records": n - int(r["a"]),
            "truncated_responses": int(r["tr"]),
        }

    def get_task_breakdown(self, **filters: Any) -> dict[str, dict[str, Any]]:
        where, params = self._where(**filters)
        rows = self._run(f"SELECT task_type, COUNT(*) n, COALESCE(SUM(total_tokens),0) t FROM ai_usage_log WHERE {where} "
                         "GROUP BY task_type", tuple(params))
        return {r["task_type"] or TASK_OTHER: {"requests": int(r["n"]), "total_tokens": int(r["t"])} for r in rows}

    def get_model_breakdown(self, **filters: Any) -> dict[str, dict[str, Any]]:
        where, params = self._where(**filters)
        rows = self._run(f"SELECT model, COUNT(*) n, COALESCE(SUM(total_tokens),0) t FROM ai_usage_log WHERE {where} "
                         "GROUP BY model", tuple(params))
        return {r["model"] or "unknown": {"requests": int(r["n"]), "total_tokens": int(r["t"])} for r in rows}

    def clear(self) -> None:
        self._run("DELETE FROM ai_usage_log", write=True)


# ---- module-level singleton ---------------------------------------------------------------
_tracker: Optional[UsageTracker] = None


def _default_db_path() -> str:
    override = os.environ.get("ADAP_USAGE_DB", "").strip()
    if override:
        return override
    root = Path(os.environ.get("ADAP_ROOT", Path(__file__).resolve().parent))
    return str(root / "storage" / "ai_usage.db")


def get_tracker() -> UsageTracker:
    global _tracker
    if _tracker is None:
        with _INIT_LOCK:
            if _tracker is None:
                _tracker = UsageTracker(_default_db_path())
    return _tracker


def record_ai_call(**kwargs: Any) -> Optional[str]:
    """Record one provider request. Never raises: usage tracking must not break an analysis."""
    if not _tracking_enabled():
        return None
    try:
        return get_tracker().record(**kwargs)
    except Exception:  # noqa: BLE001
        return None
