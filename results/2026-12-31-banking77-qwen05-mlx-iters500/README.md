# Pilot variant: the P2 run with 500 training iterations instead of 100

`make bench CONFIG=experiments/banking77-qwen05-mlx-iters500.yaml`, run on 2027-01-01 at about
02:35 PKT on the M3 Max. The folder date is UTC. This is a **pilot**: one seed, run before the
pre-registration freeze (research plan 4.7).

## Why this run

In the first pilot (`results/2026-12-31-banking77-qwen05-mlx/`) the small preset trained for 100
iterations at batch 4. That is 400 rows, under one pass over the 926 training rows, and the
validation loss was still falling at the last step. This run changes `training.iters` to 500
(about 2 passes) and scores base and specialist only.

Everything else is the same config: pack and revision, N = 500 pool rows, seed 42, the 7B
teacher, and the 1,000 test rows (held-out seed 0).

Two changes from the first pilot, not one:
- **Iterations:** 500 instead of 100.
- **The synthetic set.** The teacher is not seeded, so it was generated again: 596 kept against
  594 before. With one run each, the effect of the iterations and of the new synthetic set cannot
  be separated.

## Result

1,000 official test rows, the same rows as the first pilot and covering all 77 intents.
`heldout_source` is `official_test`.

| Candidate | Accuracy | Macro-F1 | Invalid | Latency p50 / p95 | Peak memory |
|---|---|---|---|---|---|
| Base: Qwen2.5-0.5B-Instruct 4-bit | 21.2 % | 0.185 | 19.1 % | 62 / 75 ms | 671 MB |
| **Specialist, 500 iterations** | **66.7 %** | **0.665** | 1.7 % | 88 / 114 ms | 944 MB |
| *Specialist, 100 iterations (first pilot)* | *44.1 %* | *0.402* | *6.6 %* | *91 / 112 ms* | *940 MB* |
| *7B cloud stand-in (first pilot)* | *64.8 %* | *0.628* | *1.3 %* | *169 / 232 ms* | – |

The base model's answers match the first pilot row for row, because greedy decoding is
deterministic. The italic rows come from the first pilot's folder.

## Paired comparisons on the same 1,000 rows

The CI is a 95 % bootstrap over test rows (2,000 resamples). The p-value is an exact two-sided
McNemar test. Both are computed from the `per_example/*.jsonl` files of the two folders.

| Comparison | Accuracy difference | 95 % CI | McNemar (b / c) | p |
|---|---|---|---|---|
| Specialist 500 − base | +45.5 points | [+41.9, +49.0] | 490 / 35 | ≈ 1e-104 |
| Specialist 500 − specialist 100 | +22.6 points | [+19.1, +26.2] | 299 / 73 | ≈ 1e-33 |
| Specialist 100 − base | +22.9 points | [+19.6, +26.0] | 283 / 54 | ≈ 1e-38 |
| **Specialist 500 − 7B stand-in** | **+1.9 points** | **[−1.5, +5.4]** | 150 / 131 | **0.28** |

- After 500 iterations, the 0.5B specialist is **statistically tied** with a 7B general model
  prompted with the same label list. It is 14× smaller and about 2× faster per query at p50.
- It is not better: the CI includes 0.
- This is one pilot pair on one task. These are not paper numbers. The pre-registration
  decides the paper's seeds, tests and thresholds.

## Data and training

- **Synthesis:** 76 calls asked for 608 examples and 631 were parsed. 1 was format-invalid.
  Curation kept 596. It removed 3 exact and 9 near duplicates, 17 near copies of held-out rows,
  and 5 over the label cap. Tokens: 59,538 in, 15,878 out. Time: 266 s.
- **Dataset:** 928 train, 164 valid. Held-out: 3,083.
- **Training:** mlx QLoRA. Rank 8, alpha 16, learning rate 1e-4, batch 4, **500 iterations**,
  16 layers, seed 42. It took 294 s, with 5.0 GB peak memory.
  - Validation loss: 4.16, 0.57, 0.29, 0.20 and 0.18 at steps 1, 125, 250, 375 and 500.
  - The final training loss is 0.006, against 0.18 for validation. The specialist is starting
    to overfit, so more iterations alone would gain less from here.
- **Whole run:** about 12 min. Spend: USD 0. Energy is estimated (30 W × wall time), not
  measured.

## What this suggests for the Week 2 decisions

- **The small preset is too short for a 926-row classify set at 0.5B.** It stops before one
  pass. The pre-registration should fix the training budget as passes over the data (or
  validation-loss early stopping), not as a fixed 100 iterations.
- **Training rate:** at 0.5B, about 1.7 iterations/s at batch 4 and seq_len 1024 on the M3 Max.

## Setup

- **Code:** the same local merge as the first pilot, commit 58f2dbd on
  `integration/week1-2-v2`:

  | PR | Branch | Head |
  |---|---|---|
  | #2 | m8/bench-and-real-evaluation | 4d7eaa9 |
  | #1 | m2-heldout-split | d6d5e22 |
  | #3 | m3-endpoint-teacher | 6c598d6 |
  | #4 | m9-container-sandbox | fd8423b |

  The config file was added afterwards. `config.yaml` in this folder is the exact file that
  ran. The committed copy differs only in one comment, which corrects a section reference.
- **Pack:** PolyAI/banking77 at revision 1846984189f2bc0ac51c6fc3a600fa9e1714e0c6 (CC BY 4.0).
- **Teacher and cloud stand-in:** `mlx-community/Qwen2.5-7B-Instruct-4bit` through
  `mlx_lm.server` on loopback.
