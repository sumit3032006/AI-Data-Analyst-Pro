# STEP 9A — Live AI Validation & Cache Integrity Audit — Final Report

**Phase type:** VALIDATION ONLY. No source, prompt, model, provider, limit, cache, UI, or configuration changes were made. Source hashes before and after this phase are identical.

---

## 1. Baseline Test Results

| Check | Status | Evidence |
|---|---|---|
| Git status | NOT TESTED (N/A) | Project is **not a Git repository** (`git status` → `fatal: not a git repository`). No commit/diff baseline exists. |
| Source integrity | PASS | SHA-256 (16-hex prefix) before = after for `ai_data_analyst_pro.py` (`3d6c329f00ea5546`), `usage_tracker.py` (`ad791e58adb12fda`), `tests/test_core.py` (`8ad4f59321427198`), `tests/test_token_optimization.py` (`26feeac5479836cd`), `config/app_config.json` (`8a2dea60522c0384`). |
| Step 8 implementation present | PASS | Task prompts, output caps, fingerprint caches, duplicate guard, full tracking all present and unchanged. |
| User files / datasets / credentials / emails / usage history | PASS | Nothing deleted, reset, overwritten, or cleaned in this phase. |
| No real email sent | PASS | No email send path was executed. |

**Initial test state recorded:** config provider OpenRouter, base URL `https://openrouter.ai/api/v1`, model `aion-labs/aion-2.0`, `max_tokens=1200`, `temperature=0.2`, `timeout=60`, `consent_given=false`; no `.env` file; credential vault file present but **locked**; no `AI_API_KEY` environment variable; usage DB present.

---

## 2. Live Provider / Model Used

| Item | Status |
|---|---|
| Configured provider | OpenRouter (`https://openrouter.ai/api/v1`) — unchanged |
| Configured model | `aion-labs/aion-2.0` — unchanged |
| API key availability | **NOT AVAILABLE** — no env key, no config key, vault locked |
| Live provider requests performed | **0** |
| Live validation status | **NOT TESTED (BLOCKED)** |

Attempting a live request would require adding a key or unlocking the credential vault with a master password, both of which are outside the permitted scope. No provider, model, or key was changed, and no unauthenticated probing requests were made.

---

## 3. Live Requests Performed

None. Every result below that mentions tokens is from a **mocked provider response** in an isolated in-process harness on synthetic data, or from local estimation. **No real provider billing occurred.**

---

## 4. Actual vs Estimated Token Reporting

| Category | Source | Status |
|---|---|---|
| ACTUAL provider-reported tokens | **None obtained** (no live calls) | NOT TESTED |
| Mock "provider-reported" tokens in harness | Fake responses with `usage={prompt_tokens:412/555, completion_tokens:137/222, total_tokens:549/777}` | PASS (extraction logic verified) |
| ESTIMATED local tokens | `estimate_tokens()` ≈ 4 chars/token; used when `usage` absent | PASS |
| UNKNOWN usage | Provider omitting `usage` → recorded as `estimated`, never as actual | PASS |

No estimated value was labelled actual. The validation harness wrote all records to a **temporary** SQLite DB, leaving the real `ai_usage.db` untouched by the harness.

---

## 5. Per-Test Results (A–I)

### Test A — First-time question — PASS (mocked)
Synthetic 300-row dataset; question "what is total revenue?". Two provider calls (plan + explanation). Computed value `77954.15` matched independent pandas ground truth `77954.15`; latency 44.7 ms in-process. Response grounded in computed result.

### Test B — Identical repeated question — PASS (mocked)
Same question, same `dataset_key`. Provider calls stayed at **2** (no additional calls); usage rows stayed at **2**. Cache hit, no fabricated token usage.

### Test C — Force Fresh — PASS (mocked)
Same question with `force_fresh=True`. Provider calls increased **2 → 4**; usage rows **2 → 4**; explanation remained consistent with the computed data. New request genuinely occurred.

### Test D — Dataset change — PASS (mocked)
Dataset values shifted by +100 per row, question unchanged, new `dataset_key`. New computed value `107954.15` matched new ground truth `107954.15`; old cached value `77954.15` was not reused when the explicit dataset key changed.

### Test E — Dataset identity / cache integrity — **FAIL**
Reproducible stale-cache scenario found. See section 8. No cache code was modified.

### Test F — Provider usage extraction — PASS (mocked) / WARNING
Extraction of `prompt_tokens=555`, `completion_tokens=222`, `total_tokens=777` from a provider-style response worked; local estimate for the same input was 250 tokens (mismatch is expected and correctly labelled). **WARNING:** the code records the *configured* model name, not the provider-reported model name from `response["model"]` (e.g. an alias would be invisible in usage records).

### Test G — Output limits and truncation — PASS (mocked)
Observed limits `[600, 900]` for planning/explanation; diagnostics cap 16 verified in code path. `finish_reason="length"` produced the truncation warning and was recorded. Malformed/truncated plan JSON produced `invalid_plan` records and no AI plan was used.

### Test H — Large dataset — PASS (mocked)
20,000-row × 6-column dataset. Python aggregate matched full-dataset ground truth (`5,127,826.21`). Schema context 732 chars (≤ 4,000 cap); results context 218 chars (≤ 6,000 cap). Missing-column question did not crash; deterministic fallback used. **NOT TESTED:** live provider behaviour on a large prompt.

### Test I — Error handling — PASS (mocked)
Provider failure produced a failure record with no false success and no fabricated tokens. Missing `usage` produced `tokens_source='estimated'` with non-zero estimated tokens. **NOT TESTED:** real API timeout / real HTTP 429 (would require live calls and quota risk).

---

## 6. Cache Hit / Miss Results

| Scenario | Provider calls | Usage rows | Status |
|---|---|---|---|
| First question | 2 | +2 | PASS |
| Identical repeat | 0 additional | +0 | PASS |
| Force Fresh | +2 | +2 | PASS |
| Explicit dataset-key change | +2 | +2 | PASS |
| Value change outside sampled rows, no explicit key | 0 additional | +0 | **FAIL (stale)** |

---

## 7. Force Fresh Verification

PASS. Force Fresh bypassed the answer cache, made two new provider requests, added two usage rows, and returned an answer consistent with the same computed data.

---

## 8. Dataset Fingerprint Audit

**Current method (verified in `ai_dataset_fingerprint()`):** SHA-256 over `(table name, row count, column names, digest of `head(40)` + `tail(20)` stringified CSV, approved relationships)`.

| Change type | Invalidates cache? | Status |
|---|---|---|
| Rows added | Yes | PASS |
| Columns added/renamed | Yes | PASS |
| Data type change | Yes | PASS |
| Row reordering (global shuffle) | Yes in tested case | PASS |
| **Value change in an unsampled middle row** | **No** | **FAIL** |

**Reproducible stale-cache scenario:** two 200-row datasets with identical schema and identical first 40 / last 20 rows; change one `revenue` value at row index 100 by +100,000. Fingerprints were equal (`fa == fb`), the second question made **0 provider calls**, and the cached pre-change answer was reused even though the true total changed by 100,000.

**Known weaknesses:**
- Only 60 sampled rows are hashed; changes outside them are invisible.
- Row ordering is only detected when it changes the sampled head/tail; reordering middle rows is invisible.
- The fingerprint is content-sensitive only for sampled data, not for the full dataset.

**Recommended fix (NOT implemented, separate approval required):** include a cheap full-column digest in the fingerprint, e.g. hash per-column aggregate signatures (`sum`, `min`, `max`, `count`, `nunique`, and a deterministic sample of sorted values for low-cardinality columns), plus the full row count. Alternatively, maintain a dataset version counter incremented by every mutation/cleaning step and include it in the cache key. Keep the UI's "Force fresh" control as the user-facing escape hatch.

---

## 9. Analytical Accuracy Results

10 representative questions were executed with mocked AI plans and independently computed pandas ground truth. **10/10 matched (PASS).**

| # | Question | Computed | Ground truth | Status |
|---|---|---|---|---|
| 1 | Total revenue | 100679.30 | 100679.30 | PASS |
| 2 | Average revenue | 251.69825 | 251.69825 | PASS |
| 3 | Minimum revenue | 10.25 | 10.25 | PASS |
| 4 | Maximum revenue | 498.49 | 498.49 | PASS |
| 5 | Row count | 400 | 400 | PASS |
| 6 | Distinct customers | 5 | 5 | PASS |
| 7 | Group by region | 1 step, values match grouped pandas | verified | PASS |
| 8 | Top-5 ranking | 1 step, values match pandas | verified | PASS |
| 9 | Filtered revenue (region=North) | 24777.12 | 24777.12 | PASS |
| 10 | Monthly trend | 1 step, values match pandas | verified | PASS |

Classification: **calculation errors: 0**. AI interpretation errors: **NOT TESTED live** (mocked explanation text was used). Unsupported-number grounding warnings were exercised and work.

---

## 10. Output Cap / Truncation Results

| Check | Status | Detail |
|---|---|---|
| Planning cap 600 | PASS | Observed in mocked request |
| Explanation cap 900 | PASS | Observed in mocked request |
| Diagnostics cap 16 | PASS | Code path verified |
| `finish_reason='length'` handling | PASS | User warning emitted; recorded in DB |
| Incomplete JSON | PASS | Recorded as `invalid_plan`; no AI plan used |
| Real-provider truncation at these caps | NOT TESTED | No live provider |

---

## 11. Large Dataset Results

PASS (mocked): 20,000 rows, full-dataset Python computation correct, compact context within budgets, missing column handled. Live-provider latency/cost on a large prompt: NOT TESTED.

---

## 12. Provider Usage Extraction Accuracy

PASS for extraction logic with mocked provider-style `usage` fields. Provider-reported model name capture: **WARNING** (not stored). Real OpenRouter response shape: **NOT TESTED**.

---

## 13. Usage Database Integrity

| Check | Status | Detail |
|---|---|---|
| Validation records isolated | PASS | Harness used temp DB; real DB not written by harness |
| Temp DB records | PASS | 41 records; 38 `actual`-style (mocked provider), 3 `estimated`; totals consistent |
| Daily totals match records | PASS | Verified in temp DB and real DB summary logic |
| No prompt/dataset/credential content in records | PASS | Pattern scan for `sk-or-`, `api_key`, `Bearer`, `password`, `revenue is`, `SELECT` → all false |
| Cache hits not counted as provider requests | PASS | Test B: 0 new rows |
| Force Fresh logged | PASS | Test C: +2 rows |
| Failures represented accurately | PASS | Test I: failure rows, no false success |
| No duplicate usage rows from reruns | PASS (mocked) | Duplicate-submit guard verified in Step 8 tests; live Streamlit reruns NOT TESTED |
| Real `ai_usage.db` state | WARNING | Contains **2 residual planning records** (estimated, no ACTUAL tokens) created during regression-test execution in this phase, plus **7 duplicated `__schema__` marker rows**. No data was deleted. |
| `__schema__` marker duplication | **FAIL (integrity bug)** | `INSERT OR IGNORE` uses `request_id`, but the primary key is auto-increment `id`, so every new `UsageTracker` instance adds another marker row. Stats exclude them, but the table grows. **Recommended fix (not implemented):** add a `UNIQUE` index on `request_id` or use a dedicated `schema_meta` table with a single row. |

---

## 14. Regression Test Results

| Suite | Result |
|---|---|
| Original 17 regression tests (`tests/test_core.py`) | PASS |
| Step 8 optimization tests (`tests/test_token_optimization.py`, 24 tests) | PASS |
| SMTP / attachment / diagnostics tests | PASS |
| Gmail integration import checks | PASS (import-level only; no OAuth or send attempted) |
| Usage tracking / cache tests | PASS |
| **Full suite** | **41 passed, 4 warnings** (aiosmtpd TLS warning only) |

No individual failures. Run with bytecode writing disabled to avoid incidental file changes.

---

## 15. Actual Cost

**Unavailable.** No live provider calls were made, and no providerReported cost was received. Step 8's static registry estimates exist but are explicitly labelled ESTIMATED and were not treated as actual cost. No claim of real savings is made.

---

## 16. Limitations and Risks

- **No live validation** — blocked by missing credentials; live token usage, latency, real truncation behaviour, and real provider model reporting remain unverified.
- All A–I results are **mocked-provider** results on synthetic data; they verify logic, not provider-specific behaviour.
- Stale-cache weakness (Test E) is a real correctness risk: unchanged question + changed unsampled data can return an old answer.
- `__schema__` marker duplication slowly grows the usage table; stats remain correct.
- Provider-reported model alias is not captured in usage records.
- Real DB contains 2 residual test-generated records; they are not live-provider records and were not removed per scope rules.
- Daily spending/request limits are warning-only; no hard blocking was tested or changed.
- No real API quota was consumed; no uncontrolled request loops occurred.

---

## 17. Recommended Cache Fingerprint Improvements (NOT IMPLEMENTED)

1. Add a full-data signature to the cache key: per-column `sum`, `min`, `max`, `count`, `nunique` hashed together with row count and column names — catches value changes anywhere.
2. Optionally include a deterministic digest of sorted unique values for low-cardinality categorical columns.
3. Add an explicit dataset version counter incremented on every upload/cleaning/edit, and include it in the cache key.
4. Capture `response["model"]` in `OpenAICompatClient.chat()` and store it as `provider_model` in usage records; flag aliases.
5. Make the schema-marker row unique (`UNIQUE(request_id)`) or move it to a separate metadata table.

---

## 18. Recommended Next Phase

**Step 9B — Live validation with user-provided credentials.** With the vault unlocked (master password supplied by the user) or a temporary `AI_API_KEY` set by the user, repeat Tests A–D, F, G, H, and I against the existing OpenRouter/OpenAI-compatible configuration, with strict request caps and a small dataset. Record ACTUAL provider usage and cost, then compare with the ESTIMATED Step 8 baseline. Separately approve and implement the fingerprint fix in section 17 before relying on cached answers for edited datasets.

---

### Completion Summary

| Criterion | Status |
|---|---|
| Live provider testing performed where safely possible | **NOT TESTED (blocked by missing credentials)** |
| Cache behaviour verified | PASS (mocked) |
| Force Fresh verified | PASS (mocked) |
| Analytical accuracy independently checked | PASS — 10/10 (mocked plans, Python ground truth) |
| Actual and estimated tokens separated | PASS |
| 41-test baseline checked | PASS |
| Final report generated | PASS |
| No unapproved implementation changes | PASS (source hashes unchanged) |
