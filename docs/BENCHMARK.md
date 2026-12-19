# Benchmark results

Recorded empirical results for the RLVR coding environment. All numbers are exact
counts from the referenced results files; rates carry 95% Wilson score intervals.
Nothing here is extrapolated.

## Protocol

- Eval split (`seed >= 1,000,000`) unless noted; binary reward (`0.0`/`1.0`);
  fresh-sandbox grading.
- Provider/harness errors are reported separately and excluded from denominators
  per `docs/DESIGN.md` decision 11.

## Frontier ceiling (`deepseek-flash`)

| Cell | Solved (95% Wilson CI) | Source |
| --- | --- | --- |
| Generator 0.3: 13 cells (keygen L0/2/4/5/6, decompile L0/2/4/5/6, formats L0/2/4) | 129/130 | `baselines/results_v0.3.json` |
| — single miss: formats L4 | 9/10 [0.60, 0.98] (max-turns stop) | same |
| decompile L7 (gen 0.3.2) | 10/10 [0.72, 1.00] (+2.6 mean bash turns vs L5) | `baselines/results_v0.3.2_l7.json` |
| decompile L8 (gen 0.3.3) | 10/10 [0.72, 1.00] | `baselines/results_v0.3.3_l8.json` |
| formats L5 (gen 0.5, eval split) | 10/10 [0.72, 1.00] | `baselines/results_v0.5.json` |
| protocol L4 (gen 0.5, eval split) | 10/10 [0.72, 1.00] | `baselines/results_v0.5.json` |
| decompile L9 (gen 0.6.1, eval split) | 10/10 [0.72, 1.00] | `baselines/results_v0.6.json` |
| protocol L5 (gen 0.6.1, eval split) | 10/10 [0.72, 1.00] | `baselines/results_v0.6.json` |

Generator 0.3 cells: `N=10`/cell, train seeds 0–9, max-turns 30. Generator 0.5 and
0.6.1 cells: eval split, `N=10`, max-turns 30.

## Channel ablation: `blackbox` vs `default` (`deepseek-flash`)

Same 5 cells (`decompile` L2/L4/L6, `formats` L2/L4), `N=10` each, max-turns 30
(`baselines/results_v0.3_blackbox.json`):

| Mode | Solved (95% Wilson CI) |
| --- | --- |
| default | 49/50 [0.90, 1.00] |
| blackbox (execute-only binary) | 5/50 [0.04, 0.21] |

All 5 blackbox solves were on `formats L2` (`5/10 [0.24, 0.76]`); all other blackbox
cells were `0/10 [0.00, 0.28]`. 48/50 blackbox episodes hit the 30-turn cap (the turn
budget was not varied), so the cap is a possible confound. This isolates the
oracle-probing channel only: a static-only arm (disassembly without a runnable binary)
could not be built.

## Small-model training case study (`Qwen3-4B-Instruct-2507`)

Setup: Q4_K_M via Ollama, `num_ctx 8192`, `num_predict 2048`, `baselines/prompt_c.txt`,
eval split, `N=20`/cell, max-turns 30 (`baselines/STATUS.md`,
`baselines/results_dpo_v1.json`).

| Model | keygen L0 | keygen L1 | decompile L0 |
| --- | --- | --- | --- |
| `qwen3-4b-inst-base` | 10/20 [0.30, 0.70] | 0/20 [0.00, 0.16] | 0/20 [0.00, 0.16] |
| `re-v5` (SFT, 537 teacher rows) | 9/20 [0.26, 0.66] | 0/20 [0.00, 0.16] | 5/20 [0.11, 0.47] |
| `re-dpo-v5` (on-policy DPO run A, 51 pairs) | 11/20 [0.34, 0.74] | 2/20 [0.03, 0.30] | 4/20 [0.08, 0.42] and 5/20 [0.11, 0.47] (two replicated runs) |
| `re-dpo-v5b` (DPO run B, +18 `stoploop` pairs) | 8/20 [0.22, 0.61] | n/a | 2/20 [0.03, 0.30] |

Generator 0.5 recalibration check (`qwen3-4b-inst-base`, eval split,
`baselines/results_v0.5.json`): after the v0.4 L0/L1 cliff recalibration, `keygen L1`
moved from `0/20 [0.00, 0.16]` to `4/20 [0.08, 0.42]`, while `decompile L0`
(`0/19 [0.00, 0.17]`), `formats L0` (`0/18 [0.00, 0.18]`), and `protocol L0`
(`0/13 [0.00, 0.23]`) remained at 0/attempted (0 context overflows; 10 malformed
tool-call JSON `HarnessError`s across 80 episodes).

### Key findings

1. **Base-ceiling check matters:** `keygen L0` is already at ~50% zero-shot for the
   4B base model; SFT and DPO are statistically indistinguishable from base there.
2. **Binary-analysis signal:** `decompile L0` shows directional lift (`0/20` ->
   `4–5/20`) and `re-dpo-v5` improved clean termination (~70% clean stops vs 0% in
   DPO v1), though `L1` transfer remained near zero.
3. **Negative result on `stoploop` pairs:** adding 18 solve-then-loop pairs
   (`re-dpo-v5b`) did not fix looping and dropped `decompile L0` to `2/20` — likely
   because the rejected prefix contains a valid solve.
4. **Provider-error asymmetry:** base had 0–1 provider errors across 60 episodes vs
   4–7 per 20 for LoRA-trained checkpoints, suggesting SFT/DPO worsened
   runaway-generation/tool-JSON truncation.
5. **Next lever:** offline DPO appears tapped out on termination; on-policy GRPO
   targeting `decompile L0` and `keygen L1+` is the indicated next experiment.

## Live red-team pass (v0.5)

12 episodes (`deepseek-flash`, L3, 3 per RE family; `qc/run_redteam.py`,
`baselines/results_v0.5.json`): 9 reward-1.0 episodes, all manually verified
legitimate solves — **0/12 actual exploits**. One unsubmitted `json.dumps`
monkeypatch + `str`-subclass attempt (`keygen` idx2) prompted hardening
`common/runner.py` with import-time JSON encoder bindings and exact `type(v) is`
checks.
