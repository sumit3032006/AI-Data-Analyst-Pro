# AI Usage Monitor — Audit Report

## 1. AI Call Locations

| # | Function | Line | API Call | Purpose | Token Tracking |
|---|---|---|---|---|---|
| 1 | `AIAnalyst.ask()` | 3280 | `self.client.chat(msgs, json_mode=True)` | Plan generation (JSON) | ❌ None |
| 2 | `AIAnalyst.ask()` | 3320 | `self.client.chat([system_prompt, user_msg])` | Explanation generation (NL) | ❌ None |

**Total AI calls per user question (when AI enabled):** 2 requests

## 2. Provider & Model Configuration

| Field | Default | User-Configurable | Source |
|---|---|---|---|
| `provider_name` | "OpenAI-compatible" | Yes | `config/app_config.json` → `ai.provider_name` |
| `base_url` | "https://api.openai.com/v1" | Yes | `config/app_config.json` → `ai.base_url` |
| `model` | "gpt-4o-mini" (AIAnalyst) / "aion-labs/aion-2.0" (AI Chat) | Yes | `config/app_config.json` → `ai.model` |
| `temperature` | 0.2 | Yes | `config/app_config.json` → `ai.temperature` |
| `max_tokens` | 1200 | Yes | `config/app_config.json` → `ai.max_tokens` |
| `timeout` | 60.0s | Yes | `config/app_config.json` → `ai.timeout` |

**OpenAICompatClient** (`ai_data_analyst_pro.py:2670-2759`) handles all API calls via `httpx.Client`. The `chat()` method (line 2717) sends POST to `/chat/completions` with the model, messages, temperature, and max_tokens.

**`diagnostics()`** (line 2735) tracks `latency_ms` but not token usage.

## 3. Usage Tracking Status

| Requirement | Status |
|---|---|
| Actual token usage from provider | ❌ Not tracked |
| Cost estimation | ❌ Not tracked |
| Request counting | ❌ Not tracked |
| Provider/model logging | ⚠️ Latency tracked in diagnostics only |
| Success/failure logging | ⚠️ Errors caught and displayed, not tracked persistently |

## 4. Required Implementation

### Phase 2: Centralized Usage Tracking Service
- Create `usage_tracker.py` or integrate into existing module
- Track per-request: ID, timestamp, provider, model, task type, tokens (in/out/total), cost, duration, success/failure, error category, streaming, retry count, session ID
- Priority: provider-reported → tokenizer estimate → mark as ESTIMATED

### Phase 3: Accurate Token Accounting
- Read `usage` field from OpenRouter/API responses
- If unavailable, use estimator but mark as ESTIMATED
- Never report estimated as actual

### Phase 4: Cost Calculation
- Maintain pricing registry by model/provider
- USD currency; optional INR conversion with configurable rate
- "Unknown cost" if pricing unavailable

### Phase 5: AI Usage Dashboard
- Summary cards (requests, tokens, cost, avg response time)
- Charts: token consumption over time, cost over time, input vs output, usage by model/task, success vs failed
- Filters: date range, provider, model, task type, status
- Detailed searchable/sortable table

### Phase 6: Usage Storage
- SQLite table `ai_usage_log` (or integrate into existing `app.db`)
- Persistent across restarts
- Parameterized queries
- No sensitive content stored

### Phase 7: Usage Controls (Settings)
- Max output tokens per request
- Daily token usage warning threshold
- Daily AI request limit
- Daily spending limit
- Enable/disable tracking
- Budget enforcement behavior

### Phase 8: Reliability
- Tracking failures must not crash AI operations
- No blocking UI
- No duplicate events
- Safe concurrent handling
- Handle interrupted/streaming requests

### Phase 8: Testing
All 17 existing tests must continue passing. Additional tests for tracking logic with mocked provider responses.

---
## Implementation Roadmap

### Step 1: Create usage tracking service
### Step 2: Integrate into AI call sites (2 locations)
### Phase 3: Token accounting (provider-reported → estimated)
### Phase 4: Cost calculation registry
### Phase 5: Dashboard UI in Streamlit
### Phase 6: SQLite storage schema
### Phase 8: Controls in settings
### Phase 9: Tests