# M3 teacher check: Banking77, 3 seeds per label (Week 2 M3 Done-when)

`make bench CONFIG=experiments/banking77-teacher-check.yaml`, run on 2027-01-01 at about 02:14 PKT.
The folder date is UTC.

## What was measured

The roadmap's Week 2 M3 target: Banking77, given 3 seeds per label, yields at least 90 %
format-valid examples from the M3 Max teacher.

## Result: met

| | Value |
|---|---|
| Teacher calls (attempts) | 77 (77, no retries) |
| Examples asked for (8 per call) | 616 |
| Examples parsed | 630 (some replies held more than 8) |
| Format-invalid | **0**, so 630 of 630 parsed are format-valid (**100 %**) |
| Intents covered | 77 of 77 |
| Kept after curation | 592 (removed: 10 exact and 11 near duplicates, 14 near copies of held-out test rows, 3 over the label cap) |
| Seeds | 227 reached M3 (231 imported, 4 of the Blueprint's rows reserved by M2); 219 different seeds were shown as shots |
| Tokens | 60,071 in, 15,785 out |
| Synthesis time | 282 s |
| Spend | USD 0 (teacher on this machine) |

These numbers come from `metrics.json`, under `dataset.health_report`: `teacher_usage` and
`removed`. The format-valid share is (parsed − format_invalid) / parsed. Against the examples
asked for it is 630 / 616 ≥ 100 %.

Before the fixes, PR #3 as first pushed (9e6021c) ran the same check and got 18 usable of
600 asked for (3 %). Its parser needed `---` between blocks, and every call showed the
teacher the same 3 of the 77 intents.

## Setup

- **Teacher:** `mlx-community/Qwen2.5-7B-Instruct-4bit` (snapshot c26a38f), served by
  `mlx_lm.server` on 127.0.0.1:8080. This is loopback, so M7 does not scrub the shots and no
  key is needed. The 7B is the development teacher; the Week 2 pinned teacher (32B or 70B
  class) has not been downloaded.
- **Pool:** `pool.per_label: 3`, which gives 231 rows, seed 42.
- **Pack:** PolyAI/banking77 at revision 1846984189f2bc0ac51c6fc3a600fa9e1714e0c6. The
  official test split (3,079 rows after dedup) is imported as held-out. M3 drops near
  copies of it.
- **Training and evaluation:** mock. Their numbers in `metrics.json` mean nothing for this
  check.
- **Code:** commit 58f2dbd on the local branch `integration/week1-2-v2`, which merges:

  | PR | Branch | Head |
  |---|---|---|
  | #2 | m8/bench-and-real-evaluation | 4d7eaa9 |
  | #1 | m2-heldout-split | d6d5e22 |
  | #3 | m3-endpoint-teacher | 6c598d6 |
  | #4 | m9-container-sandbox | fd8423b |

  All four heads are pushed.
