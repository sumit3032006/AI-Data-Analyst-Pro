"""
AI Usage Monitor — Track token consumption, cost, and metrics for AI provider requests.

Features:
- Provider-aware token extraction from API responses
- Explicit ACTUAL vs ESTIMATED token accounting
- Cost calculation via model-specific pricing registry
- Persistent SQLite storage across app restarts
- Dashboard-ready data structures
- No logging of sensitive prompt/content
- Fail-safe: tracking failures don't crash AI operations
"""

import json
import sqlite3
import time
import os
import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Pricing registry — model-specific input/output token prices (USD)
# Update these values without touching the tracking engine.
# ---------------------------------------------------------------------------

# Prices are USD PER TOKEN (not per 1K tokens). Example: $0.15 / 1M tokens
# is 0.00000015 here. Static registry — no live lookup on request paths.
PRICING_REGISTRY: Dict[str, Dict[str, float]] = {
    # OpenAI models (published list prices, USD per token)
    "gpt-4o-mini": {"input_price": 0.00000015, "output_price": 0.00000060},
    "gpt-4o": {"input_price": 0.00000250, "output_price": 0.00001000},
    "gpt-4-turbo": {"input_price": 0.00001000, "output_price": 0.00003000},
    "gpt-4": {"input_price": 0.00003000, "output_price": 0.00006000},
    "gpt-3.5-turbo": {"input_price": 0.00000050, "output_price": 0.00000150},
    # OpenRouter models (APPROXIMATE — verify against provider before relying on cost)
    "aion-labs/aion-2.0": {"input_price": 0.00000050, "output_price": 0.00000050},
    "default": {"input_price": 0.00000100, "output_price": 0.00000200},
}

CURRENCY = "USD"
INR_PER_USD = 83.0  # Configurable; label as approximate

# Task types — keep stable strings so dashboard filters work.
TASK_PLANNING = "planning"
TASK_EXPLANATION = "explanation"
TASK_OTHER = "other"

# Pricing source metadata (stated explicitly; not a live lookup per request)
PRICING_SOURCE = "Static registry in usage_tracker.py (manual updates)."
PRICING_SOURCE_DATE = "2026-11-24"


def estimate_tokens(text: str) -> int:
    """Cheap, clearly-labelled ESTIMATE (~4 chars/token). Never reported as ACTUAL."""
    if not text:
        return 0
    return max(1, int(len(text) / 4))


def normalize_usage(raw: Any) -> Dict[str, Any]:
    """Normalize provider usage fields into {input_tokens, output_tokens, total_tokens, cost}."""
    out: Dict[str, Any] = {"input_tokens": None, "output_tokens": None,
                           "total_tokens": None, "cost": None, "available": False}
    if not isinstance(raw, dict):
        return out
    it = raw.get("prompt_tokens", raw.get("input_tokens"))
    ot = raw.get("completion_tokens", raw.get("output_tokens"))
    tt = raw.get("total_tokens")
    if it is None and ot is None and tt is None:
        return out
    def _as_int(v: Any) -> int:
        try:
            return max(0, int(v))
        except (TypeError, ValueError):
            return 0
    out["input_tokens"] = _as_int(it) if it is not None else None
    out["output_tokens"] = _as_int(ot) if ot is not None else None
    out["total_tokens"] = _as_int(tt) if tt is not None else (
        (out["input_tokens"] or 0) + (out["output_tokens"] or 0))
    cost = raw.get("cost")
    if isinstance(cost, (int, float)):
        out["cost"] = float(cost)
    out["available"] = True
    return out


# ---------------------------------------------------------------------------
# SQLite schema
# ---------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS ai_usage_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    task_type TEXT NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    estimated_cost_usd REAL NOT NULL DEFAULT 0.0,
    actual_cost_usd REAL NOT NULL DEFAULT 0.0,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    success INTEGER NOT NULL DEFAULT 1,
    error_category TEXT,
    streaming INTEGER NOT NULL DEFAULT 0,
    retry_count INTEGER NOT NULL DEFAULT 0,
    session_id TEXT,
    tokens_source TEXT NOT NULL DEFAULT 'estimated',
    finish_reason TEXT,
    configured_model TEXT,
    returned_model TEXT,
    model_source TEXT NOT NULL DEFAULT 'configured',
    notes TEXT  -- brief summary; no prompt/body content
);

-- Schema version lives in its own single-row table. Marker rows in
-- ai_usage_log caused duplicates on every tracker instantiation; no new
-- markers are inserted, and any pre-existing marker rows are left intact.
CREATE TABLE IF NOT EXISTS ai_usage_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

# ---------------------------------------------------------------------------
# Helper: derive a session ID from the current Streamlit session if available
# ---------------------------------------------------------------------------

def _get_session_id() -> Optional[str]:
    """Try to retrieve the Streamlit session ID from the global session state."""
    try:
        import streamlit as st
        ss = st.session_state
        sid = ss.get("session_id", None)
        if sid:
            return str(sid)
    except Exception:
        pass
    return None


def _tracking_enabled() -> bool:
    """Honour the Settings toggle without hard-depending on Streamlit."""
    try:
        import streamlit as st
        return bool(st.session_state.get("ai_usage_tracking", True))
    except Exception:
        return True


# ---------------------------------------------------------------------------
# Core tracker class
# ---------------------------------------------------------------------------

class UsageTracker:
    """
    Centralized AI usage tracking service.

    Responsibilities:
    - Record every AI provider request with full metrics.
    - Distinguish provider-reported ACTUAL tokens from ESTIMATED tokens.
    - Calculate cost via a model-specific pricing registry.
    - Persist records to SQLite for across-restart visibility.
    - Provide summary statistics for dashboard rendering.
    - Never store prompt bodies, email contents, or API keys.
    """

    def __init__(self, db_path: Optional[str] = None) -> None:
        self.db_path = db_path or self._default_db_path()
        self._init_db()

    # -------------------------------------------------------------------
    # Database initialization
    # -------------------------------------------------------------------

    def _default_db_path(self) -> str:
        # Next to this module (project root when installed as a plain script).
        return os.path.join(os.path.dirname(os.path.abspath(__file__)), "ai_usage.db")

    def _init_db(self) -> None:
        os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)
        with sqlite3.connect(self.db_path, timeout=30) as conn:
            # CREATE IF NOT EXISTS + INSERT OR IGNORE on a real PRIMARY KEY is
            # idempotent and safe for concurrent initialization.
            conn.executescript(SCHEMA)
            conn.execute("INSERT OR IGNORE INTO ai_usage_meta (key, value) VALUES (?, ?)",
                         ("schema_version", "2"))
            # Lightweight, non-destructive migration for earlier databases.
            cols = {row[1] for row in conn.execute("PRAGMA table_info(ai_usage_log)")}
            if "tokens_source" not in cols:
                conn.execute("ALTER TABLE ai_usage_log ADD COLUMN tokens_source TEXT NOT NULL DEFAULT 'estimated'")
            if "finish_reason" not in cols:
                conn.execute("ALTER TABLE ai_usage_log ADD COLUMN finish_reason TEXT")
            if "configured_model" not in cols:
                conn.execute("ALTER TABLE ai_usage_log ADD COLUMN configured_model TEXT")
            if "returned_model" not in cols:
                conn.execute("ALTER TABLE ai_usage_log ADD COLUMN returned_model TEXT")
            if "model_source" not in cols:
                conn.execute("ALTER TABLE ai_usage_log ADD COLUMN model_source TEXT NOT NULL DEFAULT 'configured'")

    # -------------------------------------------------------------------
    # Public API
    # -------------------------------------------------------------------

    def record(
        self,
        *,
        provider: str,
        model: str,
        task_type: str,
        input_tokens: int,
        output_tokens: int,
        total_tokens: int,
        duration_ms: int,
        success: bool,
        error_category: Optional[str] = None,
        streaming: bool = False,
        retry_count: int = 0,
        session_id: Optional[str] = None,
        notes: Optional[str] = None,
        actual_cost_usd: float = 0.0,
        tokens_source: str = "estimated",
        finish_reason: Optional[str] = None,
        configured_model: Optional[str] = None,
        returned_model: Optional[str] = None,
        model_source: Optional[str] = None,
    ) -> str:
        """Record one AI provider request. Returns the assigned ``request_id``."""
        request_id = f"{int(time.time() * 1000)}-{id(self)}-{time.perf_counter_ns() % 100000}"
        timestamp = datetime.utcnow().isoformat(timespec="seconds")
        estimated_cost_usd = self._compute_cost(model, input_tokens, output_tokens)
        session_id = session_id or _get_session_id()
        cfg_model = configured_model or model
        ret_model = returned_model or ""
        source = model_source or ("provider" if ret_model else "configured")

        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """INSERT INTO ai_usage_log
                   (request_id, timestamp, provider, model, task_type, input_tokens,
                    output_tokens, total_tokens, estimated_cost_usd, actual_cost_usd,
                    duration_ms, success, error_category, streaming, retry_count,
                    session_id, tokens_source, finish_reason, configured_model,
                    returned_model, model_source, notes)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (request_id, timestamp, provider, model, task_type, input_tokens, output_tokens,
                 total_tokens, estimated_cost_usd, actual_cost_usd, duration_ms, 1 if success else 0,
                 error_category, 1 if streaming else 0, retry_count, session_id,
                 tokens_source if tokens_source in ("actual", "estimated") else "estimated",
                 finish_reason, cfg_model, ret_model, source, notes),
            )
        return request_id

    # -------------------------------------------------------------------
    # Cost calculation
    # -------------------------------------------------------------------

    def _compute_cost(self, model: str, input_tokens: int, output_tokens: int) -> float:
        """Return the estimated cost in USD for the given model and token counts."""
        pricing = PRICING_REGISTRY.get(model, PRICING_REGISTRY["default"])
        input_cost = input_tokens * pricing.get("input_price", 0.0)
        output_cost = output_tokens * pricing.get("output_price", 0.0)
        return round(input_cost + output_cost, 6)

    # -------------------------------------------------------------------
    # Query helpers for dashboard
    # -------------------------------------------------------------------

    def get_recent(
        self,
        limit: int = 100,
        provider: Optional[str] = None,
        model: Optional[str] = None,
        task_type: Optional[str] = None,
        status: Optional[str] = None,
        tokens_source: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Return a list of usage records, optionally filtered (schema row excluded)."""
        sql = """
            SELECT request_id, timestamp, provider, model, task_type,
                   input_tokens, output_tokens, total_tokens,
                   estimated_cost_usd, actual_cost_usd, duration_ms,
                   success, error_category, streaming, retry_count, session_id,
                   tokens_source, finish_reason, configured_model, returned_model,
                   model_source, notes
            FROM ai_usage_log
            WHERE request_id != '__schema__'
        """
        params: List[Any] = []
        if provider:
            sql += " AND provider = ?"; params.append(provider)
        if model:
            sql += " AND model = ?"; params.append(model)
        if task_type:
            sql += " AND task_type = ?"; params.append(task_type)
        if status in ("success", "failed"):
            sql += " AND success = ?"; params.append(1 if status == "success" else 0)
        if tokens_source in ("actual", "estimated"):
            sql += " AND tokens_source = ?"; params.append(tokens_source)
        if start_date:
            sql += " AND timestamp >= ?"; params.append(start_date)
        if end_date:
            sql += " AND timestamp <= ?"; params.append(end_date)
        sql += " ORDER BY timestamp DESC, id DESC LIMIT ?"
        params.append(limit)
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def get_summary(self) -> Dict[str, Any]:
        """Return aggregated summary stats (schema row excluded)."""
        with sqlite3.connect(self.db_path) as conn:
            total = conn.execute(
                "SELECT COUNT(*) FROM ai_usage_log WHERE request_id != '__schema__'").fetchone()[0]
            total_input = conn.execute(
                "SELECT COALESCE(SUM(input_tokens),0) FROM ai_usage_log WHERE request_id != '__schema__'").fetchone()[0]
            total_output = conn.execute(
                "SELECT COALESCE(SUM(output_tokens),0) FROM ai_usage_log WHERE request_id != '__schema__'").fetchone()[0]
            total_tokens = conn.execute(
                "SELECT COALESCE(SUM(total_tokens),0) FROM ai_usage_log WHERE request_id != '__schema__'").fetchone()[0]
            total_estimated = conn.execute(
                "SELECT COALESCE(SUM(estimated_cost_usd),0) FROM ai_usage_log WHERE request_id != '__schema__'").fetchone()[0]
            actual_cost = conn.execute(
                "SELECT COALESCE(SUM(actual_cost_usd),0) FROM ai_usage_log WHERE request_id != '__schema__'").fetchone()[0]
            avg_duration = conn.execute(
                "SELECT AVG(duration_ms) FROM ai_usage_log WHERE request_id != '__schema__' AND success = 1").fetchone()[0]
            succeeded = conn.execute(
                "SELECT COUNT(*) FROM ai_usage_log WHERE request_id != '__schema__' AND success = 1").fetchone()[0]
            truncated = conn.execute(
                "SELECT COUNT(*) FROM ai_usage_log WHERE request_id != '__schema__' AND finish_reason = 'length'").fetchone()[0]
            actual_rows = conn.execute(
                "SELECT COUNT(*) FROM ai_usage_log WHERE request_id != '__schema__' AND tokens_source = 'actual'").fetchone()[0]
            return {
                "total_requests": int(total),
                "total_input_tokens": int(total_input),
                "total_output_tokens": int(total_output),
                "total_tokens": int(total_tokens),
                "estimated_cost_usd": round(float(total_estimated), 6),
                "actual_cost_usd": round(float(actual_cost), 6),
                "average_response_time_ms": round(float(avg_duration), 2) if avg_duration else 0.0,
                "success_rate_percent": round((succeeded / total * 100) if total else 0.0, 2),
                "actual_token_records": int(actual_rows),
                "truncated_responses": int(truncated),
            }

    def get_task_breakdown(self) -> Dict[str, Dict[str, Any]]:
        """Return usage grouped by task type."""
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT task_type, COUNT(*), SUM(input_tokens), SUM(output_tokens), "
                "SUM(total_tokens), SUM(estimated_cost_usd) FROM ai_usage_log "
                "WHERE request_id != '__schema__' GROUP BY task_type").fetchall()
            return {
                r[0]: {"count": r[1], "total_input_tokens": int(r[2] or 0),
                       "total_output_tokens": int(r[3] or 0), "total_tokens": int(r[4] or 0),
                       "estimated_cost_usd": round(float(r[5] or 0), 6)}
                for r in rows
            }


# ---------------------------------------------------------------------------
# Module-level convenience instance
# ---------------------------------------------------------------------------

_tracker: Optional[UsageTracker] = None


def get_tracker() -> UsageTracker:
    """Return the global ``UsageTracker`` instance, creating it if needed."""
    global _tracker
    if _tracker is None:
        _tracker = UsageTracker()
    return _tracker


def record_ai_call(
    *,
    provider: str,
    model: str,
    task_type: str,
    success: bool,
    duration_ms: int,
    input_tokens: Optional[int] = None,
    output_tokens: Optional[int] = None,
    streaming: bool = False,
    retry_count: int = 0,
    error_category: Optional[str] = None,
    notes: Optional[str] = None,
    tokens_source: str = "estimated",
    finish_reason: Optional[str] = None,
    actual_cost_usd: float = 0.0,
    configured_model: Optional[str] = None,
    returned_model: Optional[str] = None,
    model_source: Optional[str] = None,
) -> str:
    """Record one AI provider call. No-op when tracking is disabled in Settings."""
    if not _tracking_enabled():
        return ""
    try:
        tracker = get_tracker()
        return tracker.record(
            provider=provider, model=model, task_type=task_type,
            input_tokens=int(input_tokens or 0), output_tokens=int(output_tokens or 0),
            total_tokens=int(input_tokens or 0) + int(output_tokens or 0),
            duration_ms=int(duration_ms), success=success, error_category=error_category,
            streaming=streaming, retry_count=retry_count, session_id=None,
            notes=notes, tokens_source=tokens_source, finish_reason=finish_reason,
            actual_cost_usd=actual_cost_usd, configured_model=configured_model,
            returned_model=returned_model, model_source=model_source,
        )
    except Exception:
        # Usage tracking must never break an AI operation.
        return ""
