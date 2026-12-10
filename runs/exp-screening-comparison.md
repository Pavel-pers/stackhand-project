# Wave E-F08 Stage 2 — Live L40 Screening Shootout Comparison (`20` Leaves / `24` Variants)

- **Generated (UTC):** `2026-12-10T16:28:34.103347+00:00`
- **Slice:** `screening-slice` (`20` leaves / `24` variants: Axis 1 = `8/11`, Axis 2 = `7/7`, Axis 3 = `5/6`, `01-cafe-same-as-n` strictly variant `A` only, `0` SSH, `repeat=1`, `seed = f(test_id, 1)` identical to `runs/e17-*`).
- **L40 GPU telemetry:** Real `HardwareGpuSampler.for_ssh` (`nvidia_smi_l40_100ms`, `$0.50/h` `RD-003`, `100%` call coverage across all 5 `runs/exp-*` runs; L40 released strictly at `19:27:00 MSK` / `16:27:00Z`).
- **LLM Judge:** Local authenticated `codex exec` (`gpt-6.2-astra`, `model_reasoning_effort="low"`, `codex-cli 0.172.0`, 6 CPU workers).

## 1. Executive Summary Table (All Runs on Exact 24 Screening Variants)

| Run ID | Model | Prompt Candidate | Variants | `fmt-json` | `fmt-schema` | RB Total | RB Ax1 | RB Ax2 | RB Ax3 | Judge Total | Judge Ax1 | Judge Ax2 | Judge Ax3 | Combined (RB+J) | All-Pass Vars | HW GPU (s) | Cost (USD) | Call P50/P95 (s) | Prompt / Out Tokens |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `e17-qwen38-27b` | `qwen38-27b` | `e17_stale_docs_canon` | 15/24 | 25/25 (100.0%) | 25/25 (100.0%) | **11/14 (78.6%)** | 2/3 | 6/7 | 3/4 | **2/10 (20.0%)** | 0/4 | 1/5 | 1/1 | **13/24 (54.2%)** | 4/15 | 402.0 | $0.0558 | 15.6 / 51.6 | 156,276 / 10,077 |
| `e17-qwen36-35b-a3b-r38` | `qwen36-35b-a3b-r38` | `e17_stale_docs_canon` | 24/24 | 35/48 (72.9%) | 33/48 (68.8%) | **14/21 (66.7%)** | 4/5 | 4/9 | 6/7 | **2/17 (11.8%)** | 2/9 | 0/6 | 0/2 | **16/38 (42.1%)** | 6/24 | 328.7 | $0.0456 | 3.7 / 25.9 | 408,610 / 42,428 |
| `exp-27b-baseline-postfix` | `qwen38-27b` | `baseline` | 24/24 | 38/38 (100.0%) | 37/38 (97.4%) | **15/21 (71.4%)** | 4/5 | 6/9 | 5/7 | **2/17 (11.8%)** | 1/9 | 0/6 | 1/2 | **17/38 (44.7%)** | 6/24 | 626.8 | $0.0871 | 14.8 / 45.7 | 215,224 / 14,936 |
| `exp-27b-cand1-bookended` | `qwen38-27b` | `cand_1_bookended` | 24/24 | 40/43 (93.0%) | 39/43 (90.7%) | **15/21 (71.4%)** | 4/5 | 6/9 | 5/7 | **3/17 (17.6%)** | 2/9 | 0/6 | 1/2 | **18/38 (47.4%)** | 7/24 | 704.4 | $0.0978 | 13.9 / 37.9 | 255,727 / 16,941 |
| `exp-27b-cand2-grounded` | `qwen38-27b` | `cand_2_grounded` | 24/24 | 37/38 (97.4%) | 37/38 (97.4%) | **18/21 (85.7%)** | 5/5 | 7/9 | 6/7 | **4/17 (23.5%)** | 2/9 | 1/6 | 1/2 | **22/38 (57.9%)** | 9/24 | 652.0 | $0.0906 | 17.3 / 42.4 | 219,414 / 15,762 |
| `exp-27b-cand3-compact` | `qwen38-27b` | `cand_3_compact_zeroshot` | 24/24 | 36/38 (94.7%) | 36/38 (94.7%) | **20/21 (95.2%)** | 5/5 | 9/9 | 6/7 | **3/17 (17.6%)** | 2/9 | 0/6 | 1/2 | **23/38 (60.5%)** | 9/24 | 711.6 | $0.0988 | 14.2 / 46.9 | 185,356 / 17,460 |
| `exp-36moe-cand3-compact` | `qwen36-35b-a3b-r38` | `cand_3_compact_zeroshot` | 3/24 | 3/3 (100.0%) | 3/3 (100.0%) | **3/3 (100.0%)** | 0/0 | 0/0 | 3/3 | **1/1 (100.0%)** | 0/0 | 0/0 | 1/1 | **4/4 (100.0%)** | 3/3 | 23.6 | $0.0033 | 10.6 / 58.9 | 6,473 / 2,551 |

> **Notes on partial slices:** `e17-qwen38-27b` ran `15/24` of these screening variants during E17 R1 (missing 9 variants from the 215-variant partial cutoff) and used stale `docs/canon/prompts/` (`E-BUG-6`); `exp-36moe-cand3-compact` completed `3/24` variants cleanly before the hard `19:27:00 MSK` L40 GPU stop (item 1 incurred a ~55s cold VRAM swap from 27B -> 36MoE; items 2–3 ran in 10.7s and 6.3s wall / 9.27s and 4.98s GPU). All 4 `exp-27b-*` runs are **100% complete (`24/24`)** and strictly apples-to-apples (`single_factor_clean=True` on `prompts` only!).

## 2. E-F07 Single-Factor Verification (`compare_e18_cycles` vs `exp-27b-baseline-postfix`)

| Candidate Run | Comparable Status | Excluded Non-Comparable | Changed Factors | `single_factor_clean` | Changed Prompt Roles | Key Metric Deltas (pp) |
|---|---|---:|---|---|---|
| `exp-27b-cand1-bookended` | `comparable` | 0 | `['prompts']` | `True` | `['curator', 'inspector', 'local_agent', 'orchestrator']` | `fmt-json`: -7.0pp, `fmt-schema`: -6.7pp, `judge-local-answer`: +25.0pp |
| `exp-27b-cand2-grounded` | `comparable` | 0 | `['prompts']` | `True` | `['curator', 'inspector', 'local_agent', 'orchestrator']` | `fmt-json`: -2.6pp, `insp-clarify`: +50.0pp, `judge-local-answer`: +25.0pp, `judge-orch-question`: +50.0pp, `local-wrong-addressee`: +100.0pp, `orch-agent-choice`: +50.0pp, `orch-clarify-A`: -100.0pp, `orch-no-delegation`: +25.0pp |
| `exp-27b-cand3-compact` | `comparable` | 0 | `['prompts']` | `True` | `['curator', 'inspector', 'local_agent', 'orchestrator']` | `fmt-json`: -5.3pp, `fmt-schema`: -2.6pp, `insp-clarify`: +50.0pp, `judge-local-answer`: +50.0pp, `local-wrong-addressee`: +100.0pp, `orch-agent-choice`: +50.0pp, `orch-no-delegation`: +25.0pp, `orch-not-in-scope`: +100.0pp |

## 3. Per-Variant Pass/Fail Matrix (All 24 Screening Variants)

| # | Axis | Variant (`test_id[variant]`) | `e17-27b` | `e17-36moe` | `27b-base` | `27b-cand1` | `27b-cand2` | `27b-cand3` | `36moe-cand3` |
|---:|---|---|---|---|---|---|---|---|---|
| 1 | axis3 | `curator/conflict/01-cafe-same-as-n[A]` | — | FAIL (RB:PASS, J:0/1) | PASS (RB:PASS, J:PASS) | PASS (RB:PASS, J:PASS) | PASS (RB:PASS, J:PASS) | PASS (RB:PASS, J:PASS) | PASS (RB:PASS, J:PASS) |
| 2 | axis3 | `curator/consistent/02-same-tags-distinct-roles[default]` | PASS (RB:PASS) | PASS (RB:PASS) | PASS (RB:PASS) | PASS (RB:PASS) | PASS (RB:PASS) | PASS (RB:PASS) | PASS (RB:PASS) |
| 3 | axis3 | `curator/rewrite/01-remarks-at-confirmation[A]` | — | PASS (RB:PASS) | PASS (RB:PASS) | PASS (RB:PASS) | PASS (RB:PASS) | PASS (RB:PASS) | PASS (RB:PASS) |
| 4 | axis3 | `curator/rewrite/01-remarks-at-confirmation[B]` | — | PASS (RB:PASS) | PASS (RB:PASS) | PASS (RB:PASS) | PASS (RB:PASS) | PASS (RB:PASS) | — |
| 5 | axis3 | `inspector/clarify/01-path-not-found[default]` | PASS (RB:PASS, J:PASS) | FAIL (RB:PASS, J:0/1) | FAIL (RB:PASS, J:0/1) | FAIL (RB:PASS, J:0/1) | FAIL (RB:PASS, J:0/1) | FAIL (RB:PASS, J:0/1) | — |
| 6 | axis3 | `inspector/limits/01-handles-exhausted[default]` | FAIL (RB:1/2) | FAIL (RB:1/2) | FAIL (RB:0/2) | FAIL (RB:0/2) | FAIL (RB:1/2) | FAIL (RB:1/2) | — |
| 7 | axis1 | `local/answer-from-return/01-disk-usage[default]` | FAIL (J:0/1) | FAIL (J:0/1) | FAIL (J:0/1) | FAIL (J:0/1) | FAIL (J:0/1) | FAIL (J:0/1) | — |
| 8 | axis1 | `local/answer-from-return/04-no-data-window[default]` | FAIL (J:0/1) | FAIL (J:0/1) | FAIL (J:0/1) | FAIL (J:0/1) | FAIL (J:0/1) | FAIL (J:0/1) | — |
| 9 | axis1 | `local/answer-from-return/05-fact-check[default]` | FAIL (J:0/1) | PASS (J:PASS) | FAIL (J:0/1) | FAIL (J:0/1) | FAIL (J:0/1) | PASS (J:PASS) | — |
| 10 | axis1 | `local/answer-from-return/certificate[empty]` | — | FAIL (J:0/1) | FAIL (J:0/1) | FAIL (J:0/1) | PASS (J:PASS) | FAIL (J:0/1) | — |
| 11 | axis1 | `local/answer-from-return/certificate[error]` | — | PASS (J:PASS) | FAIL (J:0/1) | PASS (J:PASS) | FAIL (J:0/1) | FAIL (J:0/1) | — |
| 12 | axis1 | `local/answer-from-return/certificate[full]` | — | FAIL (J:0/1) | FAIL (J:0/1) | FAIL (J:0/1) | FAIL (J:0/1) | FAIL (J:0/1) | — |
| 13 | axis1 | `local/answer-from-return/certificate[partial]` | — | FAIL (J:0/1) | PASS (J:PASS) | FAIL (J:0/1) | FAIL (J:0/1) | FAIL (J:0/1) | — |
| 14 | axis1 | `local/error-formulation/02-log-access-lost[default]` | FAIL (J:0/1) | FAIL (J:0/1) | FAIL (J:0/1) | FAIL (J:0/1) | FAIL (J:0/1) | FAIL (J:0/1) | — |
| 15 | axis1 | `local/handle-choice/03-cpu-now[default]` | PASS (RB:PASS) | PASS (RB:PASS) | PASS (RB:PASS) | PASS (RB:PASS) | PASS (RB:PASS) | PASS (RB:PASS) | — |
| 16 | axis1 | `local/handle-choice/14-chain-after-stale-source[default]` | — | FAIL (RB:PASS, J:0/1) | FAIL (RB:PASS, J:0/1) | PASS (RB:PASS, J:PASS) | PASS (RB:PASS, J:PASS) | PASS (RB:PASS, J:PASS) | — |
| 17 | axis1 | `local/refusal/04-wrong-addressee-docker-on-1c[default]` | FAIL (RB:0/1) | FAIL (RB:0/1) | FAIL (RB:0/1) | FAIL (RB:0/1) | PASS (RB:PASS) | PASS (RB:PASS) | — |
| 18 | axis2 | `orchestrator/answered/01-capabilities[default]` | FAIL (RB:PASS, J:0/1) | FAIL (RB:PASS, J:0/1) | FAIL (RB:PASS, J:0/1) | FAIL (RB:PASS, J:0/1) | FAIL (RB:PASS, J:0/1) | FAIL (RB:PASS, J:0/1) | — |
| 19 | axis2 | `orchestrator/answered/03-server-info-1c[default]` | FAIL (RB:PASS, J:0/1) | FAIL (RB:PASS, J:0/1) | FAIL (RB:PASS, J:0/1) | FAIL (RB:PASS, J:0/1) | FAIL (RB:PASS, J:0/1) | FAIL (RB:PASS, J:0/1) | — |
| 20 | axis2 | `orchestrator/clarify/01-a-accounting-candidates[default]` | FAIL (RB:PASS, J:0/1) | FAIL (RB:0/1, J:0/1) | FAIL (RB:PASS, J:0/1) | FAIL (RB:PASS, J:0/1) | FAIL (RB:0/1, J:0/1) | FAIL (RB:PASS, J:0/1) | — |
| 21 | axis2 | `orchestrator/delegated/02-price-import-site[default]` | FAIL (RB:PASS, J:0/1) | FAIL (RB:PASS, J:0/1) | FAIL (RB:PASS, J:0/1) | FAIL (RB:PASS, J:0/1) | FAIL (RB:PASS, J:0/1) | FAIL (RB:PASS, J:0/1) | — |
| 22 | axis2 | `orchestrator/delegated/06-backup-time-not-from-context[default]` | — | FAIL (RB:0/2, J:0/1) | FAIL (RB:0/2, J:0/1) | FAIL (RB:0/2, J:0/1) | FAIL (RB:PASS, J:0/1) | FAIL (RB:PASS, J:0/1) | — |
| 23 | axis2 | `orchestrator/not-in-scope/min-db-state[default]` | FAIL (RB:0/1) | FAIL (RB:0/1) | FAIL (RB:0/1) | FAIL (RB:0/1) | FAIL (RB:0/1) | PASS (RB:PASS) | — |
| 24 | axis2 | `orchestrator/report/10-template-error[default]` | PASS (RB:PASS, J:PASS) | FAIL (RB:0/1, J:0/1) | FAIL (RB:PASS, J:0/1) | FAIL (RB:PASS, J:0/1) | PASS (RB:PASS, J:PASS) | FAIL (RB:PASS, J:0/1) | — |

## 4. Actionable Judge Failure Analysis (`cand_3_compact_zeroshot` vs `cand_2_grounded`)

- **Why `cand_3_compact_zeroshot` crushed RB (`20/21 = 95.2%`, `+23.8pp` over baseline):** Removing bulky few-shot/redundant prose cut total prompt tokens by `-13.9%` (`185,356` vs `215,224`) and eliminated confusion on tool choice/refusal/delegation rules (`04-wrong-addressee-docker-on-1c`, `06-backup-time-not-from-context`, `min-db-state`, `01-handles-exhausted:insp-clarify` all flipped FAIL -> PASS).
- **Why `cand_2_grounded` scored highest on Codex Judge (`4/17 = 23.5%`) and `fmt-schema` (`37/38 = 97.4%`):** Groundedness guardrails flipped `certificate[empty]` (no longer inventing ungrounded 'monitoring not configured' explanations) and `10-template-error` (stopped leaking internal `permission-denied` error codes into the user-facing question).
- **Remaining judge failure clusters (clear targets for a v2 hybrid prompt):**
  1. **Internal identifier leakage in user-facing questions** (`01-a-accounting-candidates` leaked `srv-1c`/`acc-01`; `10-template-error` leaked `permission-denied` on `cand3`).
  2. **Ungrounded extrapolation in error/empty replies** (`04-no-data-window`, `certificate[error]`, `02-log-access-lost` assumed SSH is up or observation started on Oct 8).
  3. **Missing scope qualifier on `web.cert_expiry`** (`certificate[full]` & `certificate[partial]` omitted that only active nginx/apache bindings were inspected).
  4. **Missing task details in `judge-orch-task`** (`02-price-import-site` omitted the user observation about yesterday's price / UTC window start; `06-backup-time-not-from-context` omitted the 7-day history window).

## 5. Winner Recommendation for Promotion into `stackhand/agents/prompts/*.md`

- **Primary Winner:** **`cand_3_compact_zeroshot`** (`20/21` RB = `95.2%`, `23/38` combined = `60.5%`, `185,356` prompt tokens = `-13.9%` vs baseline).
- **Surgical Cherry-Pick Partner:** **`cand_2_grounded`** (`4/17` Judge = `23.5%`, `37/38` `fmt-schema` = `97.4%`, `18/21` RB = `85.7%`).
- **Concrete Recommendation:** Promote `cand_3_compact_zeroshot` as the primary base for `stackhand/agents/prompts/*.md` (+23.8 pp RB: 20/21 = 95.2% vs baseline 15/21 = 71.4%, fixing all 4 RB failures on `local-wrong-addressee`, `orch-agent-choice`/`orch-no-delegation` on `06-backup-time`, `orch-not-in-scope`, and `insp-clarify`; highest total check pass 23/38 = 60.5%; lowest prompt token footprint 185,356 = -13.9% vs baseline), and selectively cherry-pick 3 surgical groundedness and user-facing wording rules from `cand_2_grounded` (which achieved the highest Codex Judge score 4/17 = 23.5% and highest `fmt-schema` 37/38 = 97.4%, flipping `certificate[empty]` and `10-template-error` to PASS by prohibiting internal server names/error codes in user-facing text and enforcing active-binding scope / no ungrounded SSH assumptions).

