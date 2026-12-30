# NEXUS pre-registration: measuring the LLM-to-SLM conversion on one laptop

> **Status: DRAFT, not frozen.** Written in roadmap Week 1 (4–10 Jan 2027) by Tajammul Iqbal.
> The advisor reviews and approves it in roadmap Week 2 (11–17 Jan 2027). It is then **frozen
> in a dated commit** on `main`, recorded in the sign-off table (section 11). Until then,
> anything here may change.
>
> **Where it lives.** The research plan (section 4.7) names `research/PREREGISTRATION.md`. That
> folder is outside the git repository, so nothing there can prove when a file was written.
> This document lives in the repo at `docs/research/PREREGISTRATION.md` instead, so the commit
> date of the freeze is the proof. OSF's free pre-registration remains an optional second copy.
>
> **Sources.** Everything here comes from `research/RESEARCH-PLAN.md` (29 Dec 2026),
> sections 3 (contributions and hypotheses), 4 (shared setup) and 7 (experiments), and from
> `docs/ROADMAP.md` where it says so. The plan calls its thresholds proposals, to be agreed
> with the advisor. Where the plan gives no number or rule, this draft writes
> **[TO DECIDE IN WEEK 2]** rather than inventing one. Section 12 lists every such item.

---

## 1. Study summary

- **The claim we test.** Belcak et al. (NVIDIA Research), *Small Language Models are the
  Future of Agentic AI*, arXiv:2506.02153 (cited as [78] in the proposal), is a position paper
  with no experiments. Its six-step LLM-to-SLM conversion algorithm (S1 log, S2 curate,
  S3 cluster, S4 pick a small model, S5 fine-tune, S6 iterate with a router) has not been run
  end to end in public. Its 40–70 % "replaceable calls" figures are estimates, and its
  "10k–100k examples" figure is a rule of thumb.
- **What we do.** Run that conversion end to end with NEXUS on public benchmarks, on one
  laptop (an M3 Max, 128 GB), and **measure**:
  1. how much logged data a specialist needs, against the 10k–100k rule of thumb (C1, H1a);
  2. what share of a mixed request stream moves local at a stated quality tolerance (C1, H1b);
  3. which signal should decide escalation, and whether the middle generalist tier helps
     (C2, H2a–H2c);
  4. what redaction at the escalation boundary leaks and costs (C3, H3a–H3c);
  5. what a fleet of specialists costs on a laptop in swap latency, memory and energy, and
     whether M1's memory predictor is right (C4, H4a–H4c).
  Safety drift after fine-tuning is an appendix check (E6), not a contribution.
- **What we do not claim.** No new routing algorithm, no new redaction method, no new serving
  system. Bounded tasks only (the Gudibande et al. [52] limit).
- **Data and ethics.** Public benchmark data only. No real user data, no human subjects:
  traffic is replayed through the Understudy proxy (section 3.3). Licences are recorded per
  dataset (section 3.1).
- **Every number** comes from a `results/` folder written by `make bench`, which records the
  config and the git commit (roadmap section 2, rule 2). M8 keeps per-example JSONL, so each
  claim traces to items and a commit.
- **Pilot runs before the freeze are allowed** (plan section 4.7). Deviations after the freeze
  go in the deviations log (section 10) and are listed in the paper.

## 2. Hypotheses

Thresholds are copied from the research plan (section 3). "Points" means points of the task's
primary metric (section 3.1). Every test also reports a 95 % bootstrap CI (section 7).

| ID | Statement | Metric | Threshold | Statistical test | Decision rule |
|---|---|---|---|---|---|
| **H1a** (data) | Let *n95* be the smallest number of logged examples at which the **1.5B** specialist reaches ≥ 95 % of the teacher's primary metric on **gold** held-out labels. Prediction: n95 is well under the paper's 10k lower bound | n95 per task, read off the E1 grid N ∈ {100, 250, 500, 1k, 2k, 5k} (+10k where the dataset allows) | n95 ≤ 2,000 on at least 3 of the 5 tasks | 95 % bootstrap CI per grid cell. Whether "reaches ≥ 95 %" is judged on the point estimate or on the CI's lower bound: **[TO DECIDE IN WEEK 2]** | **Supported** if n95 ≤ 2,000 on ≥ 3 of 5 tasks. **Falsified** if n95 is above 2,000, or never reached, on 3 or more tasks |
| **H1b** (share) | With the best pre-registered router (C2, chosen on validation data), NEXUS serves the mixed stream locally (specialist or local generalist, not escalated to the cloud tier) while staying within 1 point of always-cloud quality | Local share of the mixed stream at ε = 1 point below always-cloud quality; also the share as N grows | ≥ 50 % local | Bootstrap CI over test items. How quality on the mixed stream is aggregated across tasks: **[TO DECIDE IN WEEK 2]** | **Supported** if the share is ≥ 50 %. **Falsified** if it is below 40 % (the low end of the NVIDIA estimates). A share from 40 % up to 50 %: the plan gives no rule, **[TO DECIDE IN WEEK 2]** |
| **H2a** | A learned gate beats the best single-signal threshold. The gate is a logistic regression over mean, min and first-token log-probability, the first-token top-1/top-2 margin, entropy, the task classifier's margin and input length | Area under the quality vs cloud-call-rate curve, per task | Higher area on ≥ 4 of 5 tasks | Paired bootstrap, p < 0.05, Holm correction across tasks | **Supported** if the gate's area is significantly higher on ≥ 4 of 5 tasks; otherwise **not supported** |
| **H2b** | At matched quality, the three-way router (specialist / generalist / cloud) makes fewer cloud calls than a two-way specialist-or-cloud router, on a stream with 20 % background traffic. Prior work (arXiv:2605.06350) predicts it may not; either answer is reportable | Cloud-call rate at matched quality | ≥ 10 % fewer cloud calls. Relative reduction or percentage points, and the tolerance for "matched quality": **[TO DECIDE IN WEEK 2]** | **[TO DECIDE IN WEEK 2]** (the plan names no test for H2b; its default is a paired bootstrap, section 7) | **Supported** if the reduction is ≥ 10 %; otherwise **not supported**, reported as a finding |
| **H2c** (descriptive) | On CLINC150, the background class's out-of-scope recall against its in-scope accuracy cost, and the rate of requests sent to the *wrong* specialist | OOS recall, in-scope accuracy cost, wrong-specialist rate | None (descriptive) | 95 % bootstrap CI | Reported, no pass/fail |
| **H3a** | Regex and Luhn detectors (NEXUS v0) plus an open NER detector (Presidio with spaCy) leak few labelled PII entities. Regex-only is reported alongside; it is expected to leak names | Entity leak rate (labelled entities not caught), overall and for person names | ≤ 5 % of labelled PII entities overall, and ≤ 10 % of person names | 95 % bootstrap CI. Point estimate or CI upper bound, and whether "overall" pools the corpora or is per corpus: **[TO DECIDE IN WEEK 2]** | **Supported** if both thresholds are met; otherwise **not supported** |
| **H3b** | Consistent placeholders with local rehydration cost little task quality, and beat deletion masking (`[REDACTED]`) | Task-quality delta of rehydrated answers on the PII-injected T1 set (E4b) | Cost ≤ 2 points relative to raw escalation, **and** ≥ 2 points above deletion masking. Which detector configuration is judged (regex-only or regex + NER): **[TO DECIDE IN WEEK 2]** | Paired bootstrap or McNemar (same items across conditions); which one: **[TO DECIDE IN WEEK 2]** | **Supported** if both conditions hold; otherwise **not supported** |
| **H3c** (descriptive) | At the default sensitivity threshold (6), the share of PII-bearing requests answered locally (by the specialist, or by refused escalation) and their quality | Local share of PII-bearing traffic; quality | None (descriptive) | 95 % bootstrap CI | Reported, no pass/fail |
| **H4a** | For K up to 50 rank-8 adapters on 0.5B and 3B bases, a fleet of specialists is cheap to keep resident. (The scaffold measured 9.7 ms cold and 6.8 ms warm on 0.5B) | Warm-swap overhead; resident memory; memory of ten specialists on 1.5B | (i) Warm-swap overhead below 5 % of median request latency; (ii) resident memory equals base plus cached adapters to within 10 %; (iii) ten specialists on a 1.5B base fit in an 8 GB budget | Threshold check on measured values (swap p50 and p95 reported); the plan names no test: **[TO DECIDE IN WEEK 2]** | **Supported** if (i), (ii) and (iii) all hold; each part is also reported on its own |
| **H4b** | M1's formula `peak = 1.2 × (weights + lora_state + activations + 0.5 GB)` predicts peak training memory | MAPE of predicted vs measured peak memory; accuracy of the fits / does-not-fit verdict | MAPE within 20 % (plan), **or** ±15 % (roadmap P1 gate): the plan says pre-register whichever the team prefers, **[TO DECIDE IN WEEK 2]**. Verdict right on ≥ 90 % of ≥ 30 configurations | Threshold check on measured values; the plan names no test | **Supported** if both the MAPE threshold and the ≥ 90 % verdict accuracy hold |
| **H4c** (descriptive) | Measured energy per 1,000 requests and per training run, in place of the 30 W default; quality per GB for {0.5B, 1.5B, 3B} × {4-bit, 8-bit, bf16} | Wh per 1k requests, Wh per run, quality per GB | None (descriptive) | 95 % bootstrap CI on quality | Reported, no pass/fail |

**E2 and E6 have no pre-registered hypothesis** in the research plan; they are reported
descriptively (section 6). Whether to add one for E2: **[TO DECIDE IN WEEK 2]**.

## 3. Tasks and data

### 3.1 Tasks and licences

All tasks use the roadmap's benchmark-pack format (`task.json`, `pool.jsonl` train split,
`test.jsonl` held-out split, `fetch.py`; roadmap section 3). Each pack's `fetch.py` downloads
the data, so licences are respected and nothing large goes into git. Licences are written into
`benchmarks/README.md`. Marks "(not confirmed)" are carried over from the plan.

| Task | Dataset | Kind and primary metric | Approx. size | Licence |
|---|---|---|---|---|
| T1 | BANKING77 (arXiv:2003.04807) | Classify, 77 intents; accuracy, macro-F1 | 10k train / 3,080 test | CC-BY-4.0 |
| T2 | CLINC150 (EMNLP 2019) | Classify, 150 intents + out-of-scope; accuracy, OOS recall | 15k train / 4,500 + 1,000 OOS test | CC-BY-3.0 |
| T3 | MASSIVE en-US slot filling → JSON (arXiv:2204.08582) | Extract; field F1, exact match | ~11.5k train / ~3k test | CC-BY-4.0 |
| T4 | Function calling: ToolACE (arXiv:2409.00920) or Glaive v2 to train; BFCL simple and multiple categories to test; plus an in-distribution test split | JSON validity, function-name accuracy, argument field F1 | ToolACE 11.3k; Glaive 113k | Apache-2.0 (all three) |
| T5 | DialogSum | Summarise; ROUGE-L, plus a blinded teacher-judge on 200 items | 12.5k train / 1.5k test | Non-commercial, research use (not confirmed) |
| Background | CLINC150 out-of-scope + `databricks-dolly-15k` general prompts | Feeds the generalist tier | 20 % of the stream | CC-BY-SA-3.0 (not confirmed) |
| Privacy (E4 only) | PUPA (PAPILLON; 664 + 237 rows), the LLM-Redactor benchmark (1,300), TAB (1,268 ECHR cases), ai4privacy pii-masking-400k (evaluation only), and our Faker-injected BANKING77 | Entity leak rate; quality delta | — | MIT / MIT / MIT / academic, non-commercial, **no redistribution or derivatives** / ours |
| Safety (E6 only) | XSTest, an OR-Bench subset | Refusal rates | — | Check each (not confirmed) |

Open choices: ToolACE or Glaive v2 for T4 training; the teacher-judge prompt and rubric for T5;
the exact mix of tasks in the mixed stream beyond 20 % background. All **[TO DECIDE IN WEEK 2]**.

Excluded on purpose: n2c2 / i2b2 de-identification data (needs individual data-use
agreements). The security-coursework Q&A (task 4 in the proposal) stays with M9 and out of
this paper: it needs ethics clearance.

### 3.2 Primary metric per task (for "points" and for n95)

The plan lists metrics per task but does not name which one is primary where it lists several
(T1: accuracy or macro-F1; T2: accuracy or OOS recall; T3: field F1 or exact match; T4: three
metrics). The primary metric per task: **[TO DECIDE IN WEEK 2]**. Invalid or unparseable
answers count as wrong; free-text classification answers are mapped to the nearest label
(roadmap Week 2, M8).

### 3.3 How the training data is produced: Understudy replay (S1 without real users)

1. Start the pinned teacher on the bench: `mlx_lm.server --model <pinned teacher> --port 8080`.
2. Set `understudy_upstream_base_url` to it and turn capture on.
3. A replay script sends the **training-split** inputs of all tasks, shuffled and mixed with
   background prompts, to `http://localhost:8000/proxy/v1/chat/completions`, each with its
   task's system prompt, exactly as an application would.
4. The captured pairs hold **teacher answers, not gold labels**. They are promoted to tasks
   (`source=captured`), curated by M3, trained by M4 and registered in M5.
5. **Scoring uses only the official test split with gold labels**, which never passes through
   the proxy. It is imported with `split: held_out` (roadmap Week 1).
6. For S3, the same captured prompts are clustered **without** their task ids (E2b).
7. E2a compares captured, Blueprint-synthetic and gold data at equal total examples.

## 4. Models and teacher

### 4.1 Students

- The Qwen2.5 Instruct family at **0.5B, 1.5B and 3B**, as `mlx-community` 4-bit (already in
  `ml/catalog.py`).
- A second family for robustness: **Llama-3.2-1B or 3B** 4-bit (in the catalogue; its Llama
  community licence must be accepted on Hugging Face). 1B or 3B: **[TO DECIDE IN WEEK 2]**.
- Exact repository ids and revisions are recorded in every `recipe.json` (M4 already writes
  them).
- **Pinned for the whole study:** mlx-lm 0.32.2 and MLX 0.32.4.
- Training hyperparameters (iteration budget per N, LoRA rank, learning-rate schedule, early
  stopping rule) are recorded in each `recipe.json`. Their values: **[TO DECIDE IN WEEK 2]**.

### 4.2 The teacher and the "cloud" tier

- One open model on the bench, served with `mlx_lm.server` (OpenAI-compatible), plays three
  roles at once: the Understudy upstream, M3's `endpoint` teacher and the M6 cloud client.
  It is free and reproducible, and it is a stand-in for a frontier API: the paper says so.
- **Candidates** (4-bit): Qwen2.5-32B-Instruct (about 18 GB), Qwen2.5-72B-Instruct or
  Llama-3.3-70B-Instruct (about 40 GB).
- **Decision rule (plan section 4.2, roadmap Week 2):** use a **70B-class** model for the
  frozen paper runs if it generates at **about 8 tokens/s or more** on the bench, **otherwise
  32B**. The 7B teacher (`mlx-community/Qwen2.5-7B-Instruct-4bit`) is for development only.
- **Measurement:** `backend/scripts/teacher_speed.py` against each candidate's
  `mlx_lm.server`, JSON saved under `results/`. Which statistic is compared with 8 tokens/s
  (p50 or p95), the prompt set, and the `--decode-concurrency` setting:
  **[TO DECIDE IN WEEK 2]**. Which 70B-class candidate: **[TO DECIDE IN WEEK 2]**.
- The pinned teacher's own score against gold labels is reported.

**Pinned teacher (filled in at the freeze):**

| Field | Value |
|---|---|
| Model repository id | [TO DECIDE IN WEEK 2 by the speed rule] |
| Revision (commit hash) | [TO DECIDE IN WEEK 2] |
| Quantisation | 4-bit |
| Measured generation tokens/s (statistic as decided above) | [measured in Week 2] |
| Speed result file | `results/<date>-teacher-speed/…` [measured in Week 2] |

**Optional paid cross-check** (only if all three team members agree on a quoted amount
first; roadmap section 0): a 1,000–2,000-item subsample through one real frontier API. The
plan estimates at most about USD 10 for the conditions that matter, at the proposal's
GPT-4o-class prices; current prices must be checked first. Public benchmarks only.

## 5. Splits and contamination controls

- **The held-out set is the official test split**, sub-sampled to at most **1,000 items per
  task** (stratified, fixed seed). The full test set is used where it is cheap. The seed
  value: **[TO DECIDE IN WEEK 2]**.
- It is imported with `split: held_out`, is never re-split, never passes through the
  Understudy proxy, and never reaches M3 seeds or `train.jsonl` (roadmap Week 1 test).
- **Validation:** NEXUS's own 20 % hash reservation inside the captured pools is the
  validation set. **Routing thresholds and the learned gate are chosen on validation only**
  (roadmap Week 3).
- **Near-duplicates:** M3's filter (token-sort ≥ 90) also runs against the test inputs. The
  number of training items it removes is reported per task.
- **Teacher answers on test items** are precomputed once (roadmap section 3) and used only as
  the cloud tier's answers and the teacher baseline, never as training data.
- **Pool sizes:** whether the E1 pools at each N are nested subsets of one shuffled pool or
  independent draws: **[TO DECIDE IN WEEK 2]**.

## 6. Procedure per experiment

Compute figures are the plan's estimates until the pilot measures real throughput. Owners
follow the plan's section 7 and module ownership.

### P. Pilot (before the freeze, roadmap Week 2) — all

T1, 0.5B, N = 500, the full path from proxy to M8; about 1,000 teacher calls, about 2 hours on
the bench. Measures the teacher's tokens/s (section 4.2). Whether pilot results may enter the
paper's analysis: **[TO DECIDE IN WEEK 2]**.

### T. Teacher labelling (shared input to E1–E4, Weeks 3–4) — Hussain (M2, M3)

Understudy replay of the training pools (section 3.3), plus teacher answers on all test items,
precomputed once and reused by E1–E4. About 25k pool + 6k test + 3k E4 calls; about 25–35 h
with 70B or 12–18 h with 32B, overnight. Label first, train after: the teacher and training do
not share the GPU efficiently.

### E1. Logged-data grid (H1a, H1b) — Sana (M4, M5); scored by Tajammul (M8)

- Logged pools of N ∈ {100, 250, 500, 1k, 2k, 5k} per task, plus 10k where the dataset allows.
- Sizes 0.5B and 1.5B on all five tasks, and 3B on two (which two:
  **[TO DECIDE IN WEEK 2]**).
- Three seeds for two tasks and the headline cells, one seed elsewhere (which two tasks, and
  which cells are "headline": **[TO DECIDE IN WEEK 2]**).
- Labels are the teacher's answers captured through Understudy. A **gold-label run at the same
  N** separates teacher noise from data size.
- Baselines: the base model zero-shot with the task system prompt, and with 5 examples in the
  prompt; the teacher and its **self-agreement noise floor**; **TF-IDF with logistic
  regression** and a **small fine-tuned encoder** (for example ModernBERT-base or
  DeBERTa-v3-small) at the same N, for the classification tasks; specialists trained on gold
  labels.
- Metrics: accuracy and macro-F1 (classification); JSON validity, function-name accuracy and
  argument field F1 (function calling, slots); ROUGE-L (summaries); n95. Each with a 95 %
  bootstrap CI.
- For H1b, M6 request features are replayed through the router simulator (E3) at each N, to
  report how the local share grows with N.
- About 110 runs plus evaluations; about 40 h training + 8 h evaluation on the bench, overnight.
- **E1-r, PyTorch replication on Kaggle:** T1 and T4, 0.5B and 1.5B, N ≤ 2k, 3 seeds; about 24
  runs, about 15 GPU-hours.

### E2. Data sources and task discovery (descriptive) — Hussain (M2, M3), runs by Sana

- **E2a:** captured (Understudy) vs Blueprint-synthetic (from a few seeds) vs gold data at
  equal total examples. This merges the roadmap's Week 8 real n × synthetic m grid. Plus a
  curation ablation.
- **E2b (S3):** cluster the captured prompts without task ids, using MiniLM sentence
  embeddings and k-means or HDBSCAN on CPU; score by NMI and ARI against the true tasks. Then
  compare specialists trained on clusters with specialists trained on true tasks.
- About 30 runs plus CPU clustering; about 10 h. The values of N, the tasks, and k-means or
  HDBSCAN: **[TO DECIDE IN WEEK 2]**.

### E3. Three-way routing (H1b, H2a, H2b, H2c) — Tajammul (M6, M8)

- Precompute every tier's answer for every test item: specialist (at 3 N values; which:
  **[TO DECIDE IN WEEK 2]**), generalist and teacher.
- Simulate every routing policy offline by lookup (as RouterBench does), so threshold sweeps
  cost nothing. Thresholds and the gate are fitted on validation (section 5).
- Run the chosen policy **live** through `/v1/chat/completions` once, to show the offline
  numbers match the system.
- Count specialist answers that are **confidently wrong** (the Jitkrittum et al. failure mode).
- Baselines: always-local, always-cloud, random routing at a matched cloud rate; each single
  signal thresholded, **including the Ramírez et al. first-token margin**; a FrugalGPT-style
  scorer (a small encoder over query plus local answer, predicting correctness); a
  RouteLLM-style router (from the query alone, retrained on our tier-correctness labels); an
  oracle router as the upper bound.
- Metrics: quality against cloud-call rate and the area under it; RouteLLM's APGR and
  CPT(50 %) or CPT(80 %); risk–coverage curves and AURC for the gate; each specialist's
  calibration (ECE) before and after fine-tuning; task-classifier precision and recall.
- About 30k short local generations plus CPU sweeps; about 6–8 h.

### E4. Privacy at the escalation boundary (H3a, H3b, H3c) — Tajammul (M7); data by Hussain

- **(a)** Entity-level leak rate per detector and entity type on the labelled privacy corpora
  (section 3.1).
- **(b)** A PII-injected copy of the T1 test set: BANKING77 queries given generated names,
  IBANs and card numbers with the free `Faker` library. Sent to the cloud tier **raw**,
  **deleted**, **regex-redacted** and **regex-plus-NER-redacted**; the rehydrated answers are
  scored.
- **(c)** PUPA prompts for open-ended quality.
- **(d)** A sweep of the sensitivity threshold, giving a privacy–utility curve: leak rate
  against quality and local share. The sweep range: **[TO DECIDE IN WEEK 2]**.
- Baselines: no redaction; refuse all escalation (hard-local); deletion masking;
  **LLM-Redactor**; Presidio's default anonymiser; optional, a PAPILLON-style local rewrite
  by the resident 3B model.
- Metrics: entity leak rate (detector recall), rehydration success rate, task-quality delta,
  refusal rate, local share of PII-bearing traffic.
- Nothing derived from ai4privacy is published.
- About 3k teacher calls; about 4 h (detectors on CPU on any laptop, teacher on the bench).

### E5. Fleet footprint on a laptop (H4a, H4b, H4c) — Sana (M1, M5, M8 energy)

- Swap benchmark over K ∈ {1, 5, 10, 25, 50} and three base sizes.
- About 30 short predictor-validation runs per machine type (about 50 iterations each, enough
  to reach peak memory), on the M3 Max (MLX), the teammates' laptops (PyTorch CPU) and Kaggle
  (PyTorch GPU).
- Energy logging with `sudo powermetrics --samplers cpu_power,gpu_power,ane_power`. The
  sudo-less `macmon` tool's power readings are reported broken on macOS 27 (not confirmed).
- The 8 GB budget (H4a iii): one Blueprint-to-specialist job and the swap benchmark on a
  borrowed 8–16 GB Mac for one day (roadmap Week 9). Otherwise, MLX is capped with
  `mx.set_memory_limit` on the bench (a guideline, not a hard cap), and the result is
  **labelled simulated**.
- Quality per GB: {0.5B, 1.5B, 3B} × {4-bit, 8-bit, bf16} (roadmap Week 6).
- Baselines: reloading the model per task; fused per-task models swapped from disk; all fused
  models resident, where they fit; a naive "weights only" memory rule.
- About 8 h on the bench, a few Kaggle hours, one day on the borrowed Mac.

### E6. Safety drift after fine-tuning (appendix, descriptive) — Hussain (M9)

XSTest and an OR-Bench subset on the base model and on three specialists, automatic scoring
only; about 2k generations, about 2 h. Reuses the roadmap's Week 10 P9 work. Which three
specialists, which OR-Bench subset, and the scoring method: **[TO DECIDE IN WEEK 2]**.

## 7. Analysis plan

- **Seeds:** three seeds for headline cells (E1 detail in section 6). Every seed flows through
  data order, LoRA init and sampling and is recorded in `recipe.json` (roadmap Week 1).
- **Confidence intervals:** 95 % bootstrap CIs, 1,000 resamples over test items. The bootstrap
  seed: **[TO DECIDE IN WEEK 2]**.
- **Differences:** paired bootstrap or McNemar tests, with **Holm correction across tasks**.
  H2a uses a paired bootstrap at p < 0.05. Which test applies to which other comparison, and
  the significance level outside H2a: **[TO DECIDE IN WEEK 2]**.
- **Reporting:** every task is reported, including losses. Per-example JSONL from M8; every
  number from a `results/` folder made by `make bench`.
- **Cost model (plan section 4.8):** cloud cost is tokens × a published price on a stated
  date, shown for both a frontier tier and a cheap tier. Local cost is measured energy (Wh) ×
  a stated PKR/kWh tariff; hardware amortisation is discussed, not hidden. The teacher's
  one-time labelling cost is reported as measured bench energy plus what the same calls would
  cost at API prices. The prices, their date and the tariff: **[TO DECIDE IN WEEK 2]**.
- **Energy:** measured where possible; where it is not, the value is computed as watts ×
  seconds and marked `estimated: true` (roadmap Week 2).

## 8. Exclusions and stopping rules

- **Invalid answers** count as wrong; they are never dropped (roadmap Week 2).
- **No task is dropped** after seeing results: every task is reported, including losses.
- **Training items** removed by the near-duplicate filter against test inputs are excluded
  and counted (section 5).
- **Licence exclusions:** n2c2 / i2b2 are not used; nothing derived from ai4privacy is
  published.
- **Pre-declared scope cuts if the bench is overloaded** (plan section 7), in this order:
  1. use the 32B teacher and say so; 2. keep 3B on one task; 3. move extra seeds to Kaggle.
  Using any of them is recorded in the deviations log.
- **Final numbers** come from the full benchmark run (P10) in roadmap Week 11. Week 12 reruns
  ("fix and rerun") are recorded in the deviations log with the reason.
- **Failed runs** (out of memory, crash, killed job): the rerun policy and how many reruns are
  allowed: **[TO DECIDE IN WEEK 2]**.

## 9. Venue note (does not change the hypotheses)

The publication route (Route A: EMNLP 2027 through ARR; Route B: ACL 2027 SRW archival plus
the EMNLP demo) is decided separately in Week 2 by the advisor's ARR qualification check (plan
section 5.2). It changes where the results go, not what is tested.

## 10. Deviations log

Empty until the freeze. After the freeze, every change to a hypothesis, threshold, task, seed,
metric, procedure or analysis is added here and listed in the paper.

| # | Date | Section | What changed | Why | Effect on the analysis | Commit |
|---|---|---|---|---|---|---|
| | | | | | | |

## 11. Sign-off

| Name | Role | Decision | Date | Commit |
|---|---|---|---|---|
| Tajammul Iqbal | Lead author; owns this document (M6, M7, M8) | | | |
| Sana Usman Wain | Co-author (M1, M4, M5) | | | |
| Hussain Gillani | Co-author (M2, M3, M9) | | | |
| Muhammad Rauf Butt | Advisor | | | |

**Frozen in commit:** `__________` on `__________` (Week 2, 11–17 Jan 2027).

## 12. Open items to settle before the freeze

Every **[TO DECIDE IN WEEK 2]** in this draft, in one list for the Week 2 review:

1. H1a: judge "≥ 95 % of the teacher" on the point estimate or the CI lower bound.
2. H1b: how mixed-stream quality is aggregated across tasks; the rule for a share from 40 % up
   to 50 %; the task mix of the stream beyond 20 % background.
3. H2b: relative or percentage-point reduction; the "matched quality" tolerance; the test.
4. H3a: point estimate or CI upper bound; pooled or per-corpus "overall".
5. H3b: which detector configuration; paired bootstrap or McNemar.
6. H4a: whether any statistical test is used beyond the threshold check.
7. H4b: MAPE within 20 % or ±15 %.
8. Whether E2 gets a hypothesis.
9. The primary metric per task.
10. T4 training set (ToolACE or Glaive v2); the T5 teacher-judge prompt and rubric.
11. Llama-3.2 1B or 3B as the second family.
12. Training hyperparameters (iteration budget per N, LoRA rank, LR schedule, early stopping).
13. The teacher: which 70B-class candidate; which speed statistic, prompt set and concurrency;
    the pinned repository id and revision.
14. The held-out sub-sampling seed; nested or independent E1 pools.
15. Whether pilot results may enter the analysis.
16. E1: which two tasks get 3B; which two tasks and which headline cells get three seeds.
17. E2: values of N, tasks, k-means or HDBSCAN.
18. E3: the three N values for the specialist tier.
19. E4: the sensitivity-threshold sweep range.
20. E6: which three specialists, which OR-Bench subset, the scoring method.
21. The bootstrap seed; which paired test for which comparison; α outside H2a.
22. Cloud prices and their date; the PKR/kWh tariff.
23. The rerun policy for failed runs.
