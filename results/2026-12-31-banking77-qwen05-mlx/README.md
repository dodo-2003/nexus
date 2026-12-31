# P2 run and pilot (P): Qwen2.5-0.5B base vs specialist on Banking77, mlx

`make bench CONFIG=experiments/banking77-qwen05-mlx.yaml`, run on 2027-01-01 at about 02:20 PKT
on the M3 Max (128 GB). The folder date is UTC. This is the roadmap's Week 2 Friday-check result
and the research plan's pilot (P). It is a **pilot**: one seed and one data sample, run before
the pre-registration freeze. Its numbers check the path end to end and the planning rates;
they are not paper results.

## Result

1,000 official test rows, the same rows for every candidate. They are a stratified sample of
the 3,079 deduplicated test rows, with every one of the 77 intents, chosen by held-out seed 0.
`heldout_source` is `official_test`.

| Candidate | Accuracy | Macro-F1 | Invalid answers | Latency p50 / p95 | Peak memory |
|---|---|---|---|---|---|
| Base: Qwen2.5-0.5B-Instruct 4-bit | 21.2 % | 0.185 | 19.1 % | 62 / 77 ms | 671 MB |
| **Specialist: base + LoRA adapter** | **44.1 %** | **0.402** | 6.6 % | 91 / 112 ms | 940 MB |
| Cloud stand-in: Qwen2.5-7B-Instruct 4-bit | 64.8 % | 0.628 | 1.3 % | 169 / 232 ms | (another process) |

- The specialist beats the base by **+22.9 points** of accuracy: 95 % bootstrap CI
  [+19.6, +26.0], exact McNemar p ≈ 1e-38 on the paired rows. The P2 gate needs "an adapter
  measurably better than base", so it is met.
- The specialist is still 20.7 points behind the 7B cloud stand-in. Most of that gap looks like
  under-training, not a ceiling:
  - The small preset runs 100 iterations at batch 4, which is 400 rows, less than one pass
    over the 926 training rows.
  - The validation loss was still falling at the last evaluation: 4.31, 0.99, 0.52, 0.33 and
    0.22 at steps 1, 25, 50, 75 and 100.
  - The 500-iteration variant (`results/2026-12-31-banking77-qwen05-mlx-iters500/`) measures
    this. Its specialist reaches 66.7 %, a statistical tie with the 7B (+1.9 points, CI
    [−1.5, +5.4]).
- An invalid answer is one that maps to no label, and it counts as wrong. `accuracy_exact`
  (no label mapping) is 18.4 %, 44.0 % and 64.8 %.

## Data and training

- **Pool:** N = 500 logged rows (`pool.max_rows`, stratified by label, seed 42). 496 train;
  the other 4 are Blueprint rows that M2's hash reserves. The 7 pool rows that repeat a test
  input were dropped before sampling.
- **Synthesis:** the 7B teacher at 127.0.0.1:8080.
  - 77 calls (no retries) asked for 616 examples and 625 were parsed. 0 were format-invalid.
  - Curation kept 594. It removed 7 exact and 6 near duplicates, and 18 near copies of
    held-out test rows.
  - Tokens: 60,321 in, 15,551 out. Time: 275 s.
- **Dataset:** 926 train, 164 valid. Held-out: 3,083 (3,079 official test rows plus 4
  reserved Blueprint rows). None of it is trained on.
- **Training:** mlx QLoRA on 4-bit weights.
  - Rank 8, alpha 16, learning rate 1e-4, batch 4, 100 iterations, 16 layers, seq_len 1024,
    seed 42.
  - It took 67.9 s, with 4.7 GB peak memory.
  - Final train loss 0.135, valid loss 0.224.

## Cost and energy

- **Spend:** USD 0. The teacher and the cloud stand-in both ran on this machine.
- **At the config's GPT-4o-class prices (USD 2.50 / 10.00 per 1M tokens),** recorded under
  `spend.as_if_paid`:
  - Synthesis would have cost USD 0.31.
  - The cloud candidate would have cost USD 1.18 per 1,000 queries.
  - The prices are the proposal's figure. Check the provider's page and date it before a
    paper run.
- **Energy is estimated, not measured.** It is the settings default of 30 W × wall time:
  0.55 Wh for base and 0.78 Wh for the specialist per 1,000 queries. `macmon` is not installed
  and `powermetrics` needs a sudoers rule, so every energy value is `estimated: true`.

## Planning rates measured (research plan section 7)

- **Training:** 100 iterations at 0.5B took 67.9 s, against the scaffold's 17 s. The
  difference is real data at seq_len 1024 with batch 4.
- **Teacher (7B, dev):** about 75k tokens in 275 s, for 77 calls of about 3.6 s each.
  `results/2027-01-01-teacher-speed-qwen2.5-7b/` measures it at 72.9 tok/s. The 32B and 70B
  teachers are not downloaded, so the paper's teacher is not pinned yet.
- **The whole path** (import, synthesis, training, three evaluations of 1,000 rows) took about
  11.5 min. The research plan estimated about 2 hours.

## Setup and caveats

- **Code:** commit 58f2dbd on the local branch `integration/week1-2-v2`, which merges:

  | PR | Branch | Head |
  |---|---|---|
  | #2 | m8/bench-and-real-evaluation | 4d7eaa9 |
  | #1 | m2-heldout-split | d6d5e22 |
  | #3 | m3-endpoint-teacher | 6c598d6 |
  | #4 | m9-container-sandbox | fd8423b |

  All four heads are pushed. `git.json` records the commit.
- **Pack:** PolyAI/banking77 at revision 1846984189f2bc0ac51c6fc3a600fa9e1714e0c6 (CC BY 4.0).
- **One model played two roles.** The 7B is both the teacher and the cloud stand-in, so
  "cloud" here means a 7B, not a frontier model. The research plan uses this setup for
  development (4.2).
- **The teacher is not seeded** (`teacher_seeded: false`). A re-run gives a different
  synthetic set.
- **Electricity** is priced at the settings placeholder of USD 0.25/kWh, which is not a
  stated tariff.
