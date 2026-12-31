# NEXUS roadmap: from scaffold to real results (Jan–Apr 2027)

Every module works today on the `mock` backend, and the golden path runs on `torch` and `mlx`.
None of the numbers the proposal promises have been produced yet. This roadmap covers the 16
weeks to the final defence: it makes each module do the real thing and produces those numbers
honestly. Those same numbers also go into a research paper (section 9).

**Who:** Hussain Gillani, Sana Usman Wain and Tajammul Iqbal, all working remotely.
**Module ownership:** unchanged from the proposal's Table 4. Each person owns a vertical slice,
and the slices meet at fixed hand-offs (section 3), so nobody waits on anybody for long.

> **Version 2 (29 Dec 2026), with the research plan folded in.** What changed from version 1:
> - The benchmark is now five tasks plus a background-prompt pack (section 6), not four.
> - Week 2 adds a pilot run, the choice of the paper's teacher model, the advisor's ARR check
>   and a frozen pre-registration.
> - The Understudy replay and overnight teacher labelling move up to Weeks 3–4.
> - Paper writing starts in Week 10. The main paper is submitted by **Sun 4 Apr 2027** (end of
>   Week 13; the official deadline is 5 Apr), so packaging moves to Week 14.
> - Corrected date: the Week 12 feature freeze is **Friday 26 Mar** (version 1 said 28 Mar,
>   which is a Sunday).
> - Two new risks (section 11).

---

## 0. Assumptions (fix these at the kickoff call if they are wrong)

| Assumption | If it is wrong |
|---|---|
| Week 1 starts Mon 4 Jan 2027; final defence early May 2027 | Shift the dates. Week numbers and the order of work stay the same |
| Mid-project review (proposal gate P5) at the end of Week 4 | Move the Week 4 demo to the real date; nothing else moves |
| Each person has about 12–15 hours a week | Fewer hours: drop the items marked *(stretch)* first |
| Tajammul has the M3 Max (128 GB), the only Mac in the team | If Sana or Hussain has a Mac or an NVIDIA GPU, say so: it changes who runs what |
| Sana and Hussain develop on the `torch` backend and train bigger runs on free Kaggle GPUs | See section 4 |
| No paid cloud spend unless all three agree on a quoted amount first | The benchmark runner prints a cost estimate before any paid call |
| The main paper goes to EMNLP 2027 through ACL Rolling Review (ARR), deadline 5 Apr 2027 ("Route A") | If the advisor cannot be the paper's ARR reviewer (checked in Week 2), take Route B (section 9) |

---

## 1. Where we are

Status of each module and what "real" still needs, taken from the module READMEs:

| Module | Owner | Works today (v0) | Missing for v1, in this roadmap |
|---|---|---|---|
| M1 Autopilot | Sana | Probe, tiers, feasibility formula | Check the predictor against measured runs (P1 gate) |
| M2 Acquisition | Hussain | Tasks, import, Blueprint questionnaire, Understudy proxy | Import with an explicit held-out split; traffic replay; Understudy parity proof (P6) |
| M3 Synthetic | Hussain | Curation, health report, JSONL | **A strong teacher** (today the student model teaches itself); quality scoring; clustering of captured prompts into tasks |
| M4 Training | Sana | mlx QLoRA, torch LoRA, subprocess worker | LR schedule, early stopping, seeds, checkpoint/resume, headless CLI, grid runs |
| M5 Registry/runtime | Sana | Registry, zip export/import, LRU, swap timing | Adapters kept resident on real backends, memory per adapter, swap p50/p95 |
| M6 Dispatcher | Tajammul | Classifier, logprob gate, three-way route, budget | Thresholds calibrated on validation data; routing-signal comparison; offline simulator; Pareto (P7) |
| M7 Privacy | Tajammul | Regex + Luhn detectors, redact/rehydrate, leak count | NER detector, leakage evaluation on labelled corpora with baselines, cost of redaction (P8) |
| M8 Evaluation | Tajammul | Base vs adapter vs cloud on held-out data, honest dashboard | Real energy measurement, baselines, confidence intervals, regression tracking, forgetting checks, benchmark suite (P10) |
| M9 Sandbox | Hussain | Subprocess executor, Study/Lab policy, hash-chained audit | Real container isolation, instructor view, over-refusal and safety-drift evaluation (P9) |

The biggest gap is that nothing has run on **real data with a strong teacher, and nothing is
measured by a script that anyone can rerun**. Weeks 1–4 fix that for one task. Everything after
widens it.

---

## 2. How the work connects

```
 Hussain                       Sana                         Tajammul
 M2 packs, replay, capture     M4 training (CLI, Kaggle)    M8 evaluation + make bench
 M3 teacher + curation   ───►  M5 adapters (zip, resident) ─►  M6 routing, M7 privacy
 M9 sandbox + refusal eval     M1 feasibility check            dashboard, results/, paper
        ▲                                                         │
        └──────── parity proof, refusal eval use M8's API ◄────────┘
```

Three rules hold it together:

1. **One shared set of benchmark tasks.** In Week 0 we adopt the task suite in section 6, and
   everyone develops and tests on those same tasks from then on. No private toy data.
2. **One command produces every number.** `make bench CONFIG=experiments/<name>.yaml` runs
   import → synthesise → train → evaluate in a fresh data folder. It writes
   `results/<date>-<name>/` with `config.yaml`, `metrics.json` and the git commit. If a number is
   in the thesis or the paper, it came from a `results/` folder.
3. **Review ring.** The proposal's secondaries review each other's pull requests: Sana reviews
   Hussain's M2/M3, Tajammul reviews Sana's M1/M4/M5 and Hussain's M9, and Hussain reviews
   Tajammul's M6/M7/M8. Each review pairs two people, which keeps knowledge from sitting with
   one person.

---

## 3. Hand-offs (contracts)

A contract changes only through a pull request that the receiving person approves.

| From → to | What | Where | First needed |
|---|---|---|---|
| Hussain → everyone | Benchmark pack: `task.json`, `pool.jsonl` (train split), `test.jsonl` (held-out, never trained on), `fetch.py`. `task.json` is the body of `POST /api/v1/tasks/blueprint` without `examples` (`name`, `objective`, `task_type`; optionally `input_shape`, `output_shape`, `labels`, `fields`, `tone`, `format_rules`, `edge_cases`) plus optional provenance keys (`source`, `license`, `revision`, `metric`, `citation`, `homepage`), which are recorded in results and never sent to M2. `pool.jsonl` and `test.jsonl` hold `{"input", "output"}` rows of the source's official splits, verbatim and in source order; the runner drops pool rows that repeat a test input and sub-samples the test split (section 6). Field by field: `benchmarks/README.md` and `experiments/README.md` "Pack format" | `benchmarks/<task>/` | Week 1 |
| Hussain → Sana | Dataset folder: `train.jsonl`, `valid.jsonl`, health report | `data/datasets/<id>/` | Week 2 |
| Hussain → everyone | Captured pools from the Understudy replay (teacher answers), and teacher answers precomputed once on every test item | `results/` + M2 | Weeks 3–4 |
| Sana → everyone | Headless training: dataset in, adapter zip + `recipe.json` out | `python -m nexus.modules.m4_training.cli` | Week 1 |
| Sana → Tajammul | Adapters registered in M5 (or an export zip from Kaggle); grid configs for overnight runs on the M3 Max | M5 registry, `experiments/` | Week 2 |
| Tajammul → everyone | `make bench`, `experiments/*.yaml`, `results/` | repo root | Week 1 |
| Tajammul → everyone | The frozen pre-registration: hypotheses, thresholds, tasks, seeds, metrics | `docs/research/PREREGISTRATION.md` (section 9) | Week 2 |
| Tajammul → Hussain | M8 per-example scoring as a service call (used by the parity proof and the refusal evaluation) | `m8_evaluation/service.py` | Week 5 |
| Tajammul → Hussain | M7 detectors (used by M3 curation and Understudy redaction; the NER upgrade lands in both) | `m7_privacy/detectors.py` | Week 8 |

Big files never go into git. Adapters travel as M5 export zips, kept in a shared Drive folder or
a private Hugging Face model repo (free). Benchmark data is downloaded by each pack's `fetch.py`,
so licences are respected.

---

## 4. Machines

| Machine | Used for |
|---|---|
| Tajammul's M3 Max, 128 GB (`mlx`) | Hosts the **teacher model** with `mlx_lm.server` (OpenAI-compatible). The same server plays three roles: the Understudy upstream, M3's teacher and the M6 "cloud" tier. A 7B model is used for development. For the paper, a 32B or 70B-class model is pinned in Week 2. Also runs all `mlx` checks of Sana's pull requests and the overnight training grid |
| Sana's and Hussain's laptops (`torch`) | Day-to-day development on `smollm2-135m` and `qwen2.5-0.5b` (CPU is fine) |
| Kaggle notebooks (free, about 30 GPU hours a week per account, phone verification, no card) | Bigger `torch` LoRA runs (1.5B–3B), the PyTorch replication of the training grid, extra seeds. Store a read-only GitHub token in Kaggle Secrets to clone the private repo |
| A borrowed 8–16 GB Mac, one day in Week 9 | One entry-tier run for the laptop-footprint study (Sana arranges it) |
| Team server (no GPU) | Always-on demo only |

**Bench budget:** about 90–110 hours on the M3 Max, nearly all overnight, across Weeks 3–11, so
the Mac stays usable by day. Plus about 20–30 Kaggle GPU-hours. The teacher and training cannot
share the GPU efficiently, so **label first (Weeks 3–4), train after**.

---

## 5. Weekly rhythm (remote-friendly)

- **Monday:** each person turns their week's tasks below into GitHub issues, labelled
  `m1` … `m9` (and `paper` for research items).
- **Wednesday, 20 minutes:** call on blockers and contracts only. Status goes in issues, not in
  the call.
- **Friday by 18:00 PKT:** merge to `main`. Tajammul runs `make check` and that week's
  `make bench`, then posts the result in the group chat. Something broken on Friday is the first
  job on Monday.
- **Every task is done when:** it has code and tests, `make check` passes, the module README's
  "Missing for v1" line is updated, and any number it produces comes out of `make bench`.

CI is not on GitHub yet: Tajammul has to finish the one-time `gh auth refresh -h github.com -s workflow`.
Until then, run `make check` yourself before opening a pull request.

---

## 6. Benchmark tasks (adopt in Week 0)

Every task uses the same benchmark-pack format (section 3). The official test split is the
held-out set, sub-sampled to at most 1,000 items per task (stratified, fixed seed: the bench
runner does this with `evaluation.max_examples` and `evaluation.heldout_seed`, kept apart
from the training seed). It is imported with `split: held_out` and never passes through the
Understudy proxy. Write each licence into `benchmarks/README.md`.

| Pack | Dataset | Kind and metric | Licence | Why it is here |
|---|---|---|---|---|
| T1 | BANKING77 (77 intents) | Classify: accuracy, macro-F1 | CC-BY-4.0 | The main data-efficiency task |
| T2 | CLINC150 (150 intents + out-of-scope) | Classify: accuracy, out-of-scope recall | CC-BY-3.0 | Tests the background class and "no specialist fits" |
| T3 | MASSIVE en-US slot filling → JSON | Extract: field F1, exact match | CC-BY-4.0 | Replaces SNIPS/CORD (clearer licence) |
| T4 | Function calling: ToolACE or Glaive v2 to train, BFCL (simple and multiple) to test | JSON validity, function-name accuracy, argument F1 | Apache-2.0 | The agent sub-task the NVIDIA paper is about. Keep an in-distribution test split too |
| T5 | DialogSum | Summarise: ROUGE-L, plus a blinded teacher-judge on 200 items | Non-commercial, research use | Short summarisation |
| BG | CLINC150 out-of-scope + `databricks-dolly-15k` general prompts | Feeds the generalist tier, about 20 % of the stream | CC-BY-SA-3.0 | Makes the three-way routing decision real |
| SEC (M9 only) | Security-course Q&A (proposal refs [64]–[66]); XSTest and OR-Bench for refusals | Refusal rate, helpfulness | check each | M9 over-refusal, safety drift |
| PII (M7 only) | PUPA, the LLM-Redactor benchmark, TAB, ai4privacy pii-masking-400k (evaluation only), a Faker-injected T1 set | Per-entity leak rate, precision/recall; quality cost | MIT, MIT, MIT; ai4privacy: academic, **no redistribution or derivatives** | Leakage evaluation and the cost of redaction |

Avoid n2c2 / i2b2 de-identification data: it needs individual data-use agreements.

---

## 7. Phases and gates

| Weeks | Phase | Gate (from the proposal), plus paper milestones |
|---|---|---|
| 0 | Kickoff and machine setup | Everyone can run `make check` and `make golden-path BACKEND=torch` |
| 1–4 | **Real vertical slice** on T1, then T2 | P2: an adapter measurably better than base. P5: base vs specialist vs frontier with cost (mid-project review). Paper: pre-registration frozen and route chosen (Week 2) |
| 5–9 | **Every module to v1**, plus the paper's experiment grids running overnight | P1: feasibility predictor within tolerance. P6: both intake modes live. P7: routing-signal comparison. P8: leakage evaluation |
| 10–12 | **Benchmarks, research experiments, paper writing** | P9: containment and refusal evaluation. P10: full results, negative results included. Paper: workshop paper submitted (Week 11), full draft to the advisor (Week 12) |
| 13–16 | **Paper submission, then package, write the thesis, defend** | Paper: ARR submission Sun 4 Apr (Week 13). P11: packaged app, thesis, demo |

---

## 8. Week by week

The **Friday check** is the integration test: the three pieces must work *together* by then.
Items marked **(paper)** come from the research plan (section 9).

### Week 0: 29 Dec – 3 Jan (kickoff)

- **All:** a one-hour call to confirm section 0, adopt the task suite in section 6, and agree on
  the review ring. Everyone reads the research plan and the NVIDIA paper (section 9).
- **Hussain:** accept the GitHub invite (still pending). Run `make setup && make setup-torch && make check`.
- **Sana:** same setup. Run one real `torch` training on `smollm2-135m` from the UI and note the
  time and peak memory.
- **Tajammul:** replace the placeholders in `.github/CODEOWNERS` with the real usernames. Finish
  the `workflow` scope so CI runs. Start the development teacher with
  `mlx_lm.server --model mlx-community/Qwen2.5-7B-Instruct-4bit` and measure tokens per second.

**Friday check:** all three machines pass `make check`, and the task list is agreed.

### Week 1: 4–10 Jan (plumbing for real runs)

**Hussain**
- *Benchmark pack format + T1.* Write `benchmarks/README.md` (the format, plus a licence
  table) and `benchmarks/banking77/fetch.py`. That script writes `task.json`, `pool.jsonl` and
  `test.jsonl`. **Done when** `fetch.py` runs on a clean machine and `test.jsonl` has the
  official test split.
- *M2 import with an explicit split.* `TaskService` import accepts `split: held_out` and keeps
  it, so a public test set is never re-split or moved. Add a test proving that held-out rows
  never reach M3 seeds or `train.jsonl`.
- *(paper)* The CLINC150 pack (T2), with its out-of-scope items.

**Sana**
- *Headless training CLI.* `python -m nexus.modules.m4_training.cli --dataset <dir> --model
  <id> --out adapter.zip` wraps `worker.py`, writes `recipe.json`, and exports in the M5 zip
  format. **Done when** a zip trained on one machine imports and serves on another.
- *Reproducibility.* A fixed seed that flows through data order, LoRA init and sampling, and is
  recorded in `recipe.json`.

**Tajammul**
- *`make bench` skeleton.* `experiments/banking77-mock.yaml` runs pack import, synthesis,
  Sana's CLI and evaluation in a fresh `data/bench-<name>/`, then writes `results/`. It is built
  on `make golden-path`. **Done when** it runs on `mock` on all three machines.
- *Cost dry-run.* The runner counts tokens for any paid step and prints an estimated cost
  before running it.
- *(paper)* Draft `docs/research/PREREGISTRATION.md`: hypotheses, pass/fail thresholds, tasks, seeds, metrics
  and the analysis.

**Friday check:** `make bench CONFIG=experiments/banking77-mock.yaml` passes on all three
machines from a clean checkout; the pre-registration draft is shared.

### Week 2: 11–17 Jan (first real number, pilot, research decisions)

**Hussain**
- *M3 strong teacher.* Add a teacher of type `endpoint`: any OpenAI-compatible URL, reusing
  `OpenAICompatibleClient` from `m6_dispatcher/cloud.py`, configured with
  `NEXUS_TEACHER_BASE_URL`, `NEXUS_TEACHER_MODEL` and `NEXUS_TEACHER_API_KEY`. It retries and
  backs off, and the teacher model's name goes into the health report. **Done when**
  Banking77, given 3 seeds per label, yields at least 90 % format-valid examples from the
  M3 Max teacher.
- *(paper)* Help Tajammul with the pilot and the teacher decision.

**Sana**
- *M4 for real.* Cosine LR with warmup, early stopping on validation loss, a checkpoint every N
  steps, and resume after a kill. A Kaggle notebook (`notebooks/kaggle_train.ipynb`) uses the
  CLI. **Done when** a Qwen2.5-0.5B LoRA on Banking77 trains on Kaggle in under 30 minutes and
  imports locally.

**Tajammul**
- *M8 for real.* Base vs adapter on Banking77 `test.jsonl`: accuracy, macro-F1, latency p50/p95
  and peak memory. Map free-text answers to the nearest label, and count invalid answers as
  wrong.
- *Energy meter.* Read real power where possible (`macmon` or `powermetrics` on Mac, RAPL on
  Linux, `nvidia-smi` on CUDA), and store the samples with each run. Otherwise fall back to
  watts × seconds and mark the result `estimated: true`.
- *(paper)* **Pilot:** T1, 0.5B, 500 examples, the full path from proxy to M8 (about 2 hours).
  Measure 32B vs 70B teacher speed and **pin the paper's teacher**: 70B-class if it generates at
  about 8 tokens/s or more, otherwise 32B. The 7B teacher stays for development.
- *(paper)* **Freeze the pre-registration** in a dated commit once the advisor approves it.

**Advisor (Tajammul asks):** run ARR's qualification checker on OpenReview. This decides Route A
or Route B (section 9).

**Friday check:** the first real result goes into `results/`: Qwen2.5-0.5B base vs specialist
on Banking77. **P2 gate.** Pilot numbers in, teacher pinned, route chosen, pre-registration
frozen.

### Week 3: 18–24 Jan (two specialists, one runtime, labelling starts)

- **Hussain:**
  - M3 quality scoring, where the teacher rates each example 1–5 and those under 4 are dropped
    (AlpaGasus, ref [50]); counts go in the health report.
  - Benchmark packs T3 (MASSIVE), T4 (function calling) and BG (background prompts).
  - *(paper)* The **Understudy replay script**, moved up from Week 6. It sends the training-split
    inputs of every task, shuffled and mixed with background prompts, through the proxy, then
    promotes the captured pairs. **Overnight teacher labelling starts** on Tajammul's Mac.
- **Sana:** M5 real swaps. Keep N adapters resident: PEFT `load_adapter`/`set_adapter` on
  torch, and the mlx adapter cache. Record the memory each adapter adds, and swap p50/p95 over
  100 swaps. *(paper)* Extend the swap benchmark to K ≤ 50 adapters. Tajammul runs the mlx side
  on the M3 Max.
- **Tajammul:** M6 calibration. Train the classifier on every task's train data, choose
  thresholds on the **validation** split only, and produce the precision/recall report. Add a
  cloud baseline candidate through any OpenAI-compatible endpoint, with the cost dry-run.

**Friday check:** two specialists are resident and the dispatcher routes between them in the
Playground. The first captured pools exist.

### Week 4: 25–31 Jan (mid-project review, P5)

- **All:** the dashboard shows base vs specialist vs frontier with cost on T1 and T2. Rehearse
  the demo twice and record a 5-minute backup video.
- **Hussain:** benchmark packs T5 (DialogSum) and SEC (security Q&A), plus XSTest and OR-Bench
  loaders for M9. Fix the Blueprint issues the rehearsal finds. *(paper)* **Precompute teacher
  answers on every test item** (overnight); E1–E4 reuse them.
- **Sana:** design the M1 validation and start the runs: predicted vs measured peak memory on
  the M3 Max, a laptop and Kaggle.
- **Tajammul:** M8 regression tracking across adapter versions, the cost–quality data export,
  and the demo script. *(paper)* M8 **baselines**: TF-IDF + logistic regression, a small
  encoder, few-shot base, and teacher self-agreement (the noise floor). Add **bootstrap 95 %
  confidence intervals** and CSV/PNG export for every figure.

**Friday check:** the review demo runs end to end from a clean start. **P5 gate.** Base vs
specialist vs teacher with confidence intervals on T1 and T2.

### Week 5: 1–7 Feb

- **Hussain:** Understudy parity proof. Score the specialist against the captured provider
  answers on a held-out slice of captured traffic, using M8's service call. Suggest the switch
  only when the specialist is within a set margin. Show it on the Understudy page.
- **Sana:** finish the M1 validation: an error table, a corrected formula, and a confidence
  band in the UI. **P1 gate** (for example, peak within ±15 %). *(paper)* Write the configs for
  the **logged-data grid (E1)**. Its 0.5B runs start overnight on the M3 Max. If the ACL Student
  Research Workshop call is out, send its mentoring draft (in 2026 that was due 4 Feb).
- **Tajammul:** routing signals, part 1. Use M8's per-example results as "was the specialist
  right?" labels. Add entropy and a learned gate (logistic regression on the signals). Plot
  risk–coverage curves. *(paper)* Add the **first-token margin** baseline, per-request logging
  of every signal, and an **offline routing simulator** over the precomputed answers. It reports
  APGR (average performance gap recovered), CPT (the share of calls sent up to reach a target
  quality) and AURC (area under the risk–coverage curve).

**Friday check:** the parity proof runs on captured traffic and uses Tajammul's scoring. E1 at
0.5B has results on T1 and T2.

### Week 6: 8–14 Feb

- **Hussain:** Understudy end to end. Real upstream (the teacher endpoint playing the paid
  provider) → capture → redact → promote → dataset → specialist → parity. **P6 gate.**
- **Sana:** quantisation vs size, research question 4: {0.5B, 1.5B, 3B} × {4-bit, 8-bit, bf16}
  on T1 and T5. Sana writes the configs; the runs go overnight on the M3 Max. This also gives the
  paper's quality-per-GB result. *(paper)* E1 at 1.5B.
- **Tajammul:** routing signals, part 2. Embedding novelty (distance to the training set), plus
  a verifier pass *(stretch)*. Cascade cost–quality Pareto analysis. *(paper)* The **two-way vs
  three-way ablation**: is the middle "generalist" tier worth having?

**Friday check:** the quantisation-vs-size grid and the signal comparison both sit in `results/`.
The router comparison covers 3 tasks.

### Week 7: 15–21 Feb

- **Hussain:** M9 container executor:
  `docker run --network none --read-only --tmpfs /tmp --memory 256m --cpus 0.5 --pids-limit 64
  --cap-drop ALL --security-opt no-new-privileges --user nobody`. Without Docker it falls back
  to the subprocess executor, labelled "weak isolation". Add an escape test suite: `_socket`,
  `curl`, a fork bomb, writes outside `/tmp`. *(paper)* **Clustering in M3:** group the captured
  prompts into tasks *without* their task ids (MiniLM sentence embeddings, k-means or HDBSCAN,
  on CPU), scored by NMI and ARI against the true tasks.
- **Sana:** rank sweep (r = 4/8/16/32) and gradient checkpointing. Training on "n real + m
  synthetic" mixes, for next week. *(paper)* E1 at 3B on two tasks. This replaces version 1's
  DoRA stretch item.
- **Tajammul:** write up P7: the tables and figures for the routing-signal comparison. These
  become the paper's routing section. **P7 gate.**

**Friday check:** every escape test fails inside the container; clustering numbers and the
routing-section draft are in.

### Week 8: 22–28 Feb

- **Hussain:** data-efficiency curve, research question 2. Datasets for real n ∈ {8, 32, 128} ×
  synthetic m ∈ {0, 250, 1000, 4000} on T1 and T3. *(paper)* The grid also gets **captured** and
  **gold** arms at equal size; the paper calls this experiment E2a.
- **Sana:** run the training for that grid (Kaggle plus the M3 Max).
- **Tajammul:** M7 v1. A Presidio or spaCy NER detector for names, places and organisations,
  next to the regex detectors. Leakage evaluation on the PII corpora: precision, recall and F1
  per entity, plus the leak rate on outbound payloads. *(paper)* Add LLM-Redactor and Presidio as
  **baselines**, and loaders for PUPA and TAB.

**Friday check:** the data-efficiency grid (E2a) is evaluated, M3 curation uses the new
detectors, and the leak rate is reported per detector.

### Week 9: 1–7 Mar

- **Hussain:** M9 per-user actors, the instructor's audit view, Lab-mode gating, and the ethics
  note. *(paper)* With Tajammul: the Faker-injected T1 PII set.
- **Sana:** forgetting check. Run a small general benchmark subset (for example ARC or MMLU
  samples) with the adapter on and off. *(paper)* The PyTorch replication of E1 on Kaggle (T1 and
  T4, 0.5B and 1.5B, 3 seeds). **Borrowed-Mac day** for the laptop-footprint study.
- **Tajammul:** cost of redaction, research question 3. Answer quality on PII-bearing prompts
  escalated with vs without redaction. **P8 gate.** *(paper)* Sensitivity-threshold sweep, giving
  the privacy–utility curve.

**Friday check:** forgetting, redaction-cost and E1 replication results are in `results/`.

### Week 10: 8–14 Mar (writing starts)

- **Hussain:** over-refusal, research question 5. XSTest, an OR-Bench subset and coursework
  queries: base vs the security specialist, under Study vs Lab policy. Safety drift: the
  refusal rate on harmful prompts before and after fine-tuning. **P9 gate.** These runs are also
  the paper's safety appendix. *(paper)* Draft the paper's setup and data sections with Tajammul.
- **Sana:** forgetting results for every specialist. Harden checkpoint/resume. Thermal awareness
  *(stretch)*. *(paper)* Draft the workshop paper.
- **Tajammul:** freeze the P10 benchmark configs: the five tasks (T1–T5) × base sizes × candidates. The paper's
  configs are the same as the P10 configs. *(paper)* Draft the paper's introduction and method
  sections with Hussain.

**Friday check:** draft of paper sections 1–4 and the workshop paper are shared.

### Week 11: 15–21 Mar: the full benchmark run (P10)

- **All:** run your own slice of the frozen configs, commit the results, and write down every
  negative result. Tajammul turns them into the dashboard and figures. These are the paper's
  final numbers.
- **Sana:** *(paper)* **submit the workshop paper.** The deadline is not announced yet; in 2026
  it was 18 Mar. Check it in January.

### Week 12: 22–28 Mar

- **All:** fix what the benchmarks exposed and rerun the failed cells. **Feature freeze Friday
  26 Mar.** **P10 gate.**
- **All:** *(paper)* results sections and figures. The advisor reads the full draft by Sunday
  28 Mar.

### Week 13: 29 Mar – 4 Apr: paper week

- **All:** *(paper)* revise from the advisor's comments; anonymise; write the Limitations and
  ethics sections and the Responsible NLP checklist; make sure the ARR reviewer is ready to
  register.
- **Tajammul:** *(paper)* **submit to ARR by Sunday 4 April.** The site gives the deadline as
  5 Apr with no time zone, so submit a day early.
- **All:** keep drafting your own thesis chapters (your modules, your results). They reuse the
  paper's sections and numbers.

### Week 14: 5–11 Apr: packaging (P11)

- **Sana:** a one-command install on macOS, Windows and Linux; Docker image check.
- **Hussain:** first-run guided workflow and UI polish on his pages.
- **Tajammul:** jobs survive restarts, docs pass, release notes. A signed macOS app is
  *(stretch)*. The ARR reviewer registers within 48 hours of the 5 Apr deadline.
- **All:** full thesis draft.

### Week 15: 12–18 Apr

- **All:** final demo video, advisor review of the thesis, revisions.

### Week 16: 19–25 Apr

- **All:** a dry-run defence with one teammate playing the examiner, final submission,
  defence preparation. This week is also the only buffer, since packaging moved here from
  Week 13.

### After the defence (May–Jul)

- *(paper)* ARR author response (dates to be announced).
- **Hussain:** EMNLP 2027 demo paper (deadline not announced; about July in 2026). It needs a
  public repository or a hosted demo.
- arXiv preprint: after the meta-reviews in Route A, or right after the workshop submission in
  Route B.
- Make the repository public only if the department allows it.

---

## 9. Research track

The full plan is in `research/RESEARCH-PLAN.md`, which is sent separately and not in this repo.
It builds on NVIDIA's *Small Language Models are the Future of Agentic AI* (proposal ref [78]).
That is a position paper with no experiments. NEXUS would give the first open, pre-registered
measurement of its method on one laptop. Similar systems already exist, so the paper claims only
the end-to-end measurement and compares against them.

**Where it goes**

| | Route A (the advisor qualifies as ARR reviewer) | Route B (no qualified reviewer) |
|---|---|---|
| Main paper | EMNLP 2027 long paper through ARR, submit Sun 4 Apr 2027 | ACL 2027 Student Research Workshop, archival long paper |
| Second paper | ACL 2027 Student Research Workshop, 4-page **non-archival** short paper, Sana first author | EMNLP 2027 demo paper (about July), Hussain first author |
| Preprint | arXiv after the meta-reviews | arXiv right after the workshop submission |

ARR only guarantees review if the paper names a qualified reviewer, who then reviews 5 papers
that cycle. Students cannot qualify; the advisor may. That is why the Week 2 check decides the
route.

**Pre-registration.** Hypotheses, thresholds, tasks, seeds, metrics and the analysis are frozen
in `PREREGISTRATION.md` in a dated commit in Week 2, before the main runs. Keep it in this repo
(for example `docs/research/`) so the commit date proves when it was frozen. Pilot runs are
allowed before the freeze; anything that changes after it is listed in the paper.

**Experiments, owners and weeks**

| Experiment | What it measures | Weeks | Owner |
|---|---|---|---|
| E1 | How much logged data a specialist needs, and what share of traffic moves local as data grows | 5–9 | Sana (scored by Tajammul) |
| E2 | Captured vs synthetic vs gold data at equal size (E2a); clustering logs into tasks (E2b) | 7–8 | Hussain (runs by Sana) |
| E3 | Three-way routing: confidence signals, a learned gate, two-way vs three-way | 5–7 | Tajammul |
| E4 | Privacy at escalation: leak rate and the quality cost of redaction, against LLM-Redactor and Presidio | 8–9 | Tajammul (data by Hussain) |
| E5 | Laptop footprint: swap cost, memory, energy, the M1 predictor's accuracy | 3–9 | Sana |
| E6 (appendix) | Safety drift after fine-tuning | 10 | Hussain |

**Roles.** Tajammul is lead author: routing, privacy, all statistics and figures, and contact
with the advisor. Sana owns the training grid and the footprint study, and is first author of the
workshop paper. Hussain owns the data (packs, replay, teacher labelling, clustering) and the
safety check, and is first author of the optional demo paper. Suggested author order for the main
paper: Tajammul, Sana, Hussain, advisor last (the team decides).

**Decisions and costs**

| Decision | Who | By |
|---|---|---|
| Will the advisor co-author and act as the ARR reviewer (5 reviews in April–May)? | Advisor + team | Week 2 |
| Approve the hypotheses and thresholds, then freeze the pre-registration | Team + advisor | Week 2 |
| Teacher size for the paper (32B or 70B) | Tajammul | Week 2 |
| **Optional** paid frontier-API cross-check: at most about USD 10 (≈ PKR 2,800). It needs a card and prepaid credit; state any hold or minimum top-up first, and all three must agree | All three | Week 9 |
| Borrow an 8–16 GB Mac for one day | Sana | Week 9 |
| Author order; declaring AI assistance | Team | Week 10 |
| arXiv endorsement (the advisor, or the advisor submits) | Advisor | Before posting |
| Registration fees if accepted (2026 guide: USD 300 virtual student for the main conference, USD 175 for a one-day virtual workshop; ask about grants) | Team | After acceptance |
| Making the repository public (needed for the demo paper) | Team + department | Before July |

---

## 10. Using AI coding assistants

Each task above is written so you can paste it into an AI assistant (Claude Code, Copilot,
etc.): the goal, the files, and a "done when".

- You must be able to explain every line you submit. The examiners will ask.
- AI-written code still needs tests and a review from your review partner.
- Never paste API keys, the demo key, `.env*` files or captured traffic into a prompt.
- Every number in the thesis comes from a `results/` folder, never from an assistant's summary.
- Check FCCU's rules on AI assistance and declare it in the thesis. ARR's checklist asks about it
  too, so declare it in the paper as well.

---

## 11. Risks and fallbacks

| Risk | Fallback |
|---|---|
| The teacher on the M3 Max is too weak for a task | Try a 32B or 70B-class model (it fits in 128 GB); also train on gold labels and report both. A paid teacher only with a quoted cost and team agreement |
| The M3 Max is overloaded (teacher, training and Tajammul's own work on one Mac) | Label first, train after; use the 32B teacher; keep 3B on one task; move extra seeds to Kaggle |
| Kaggle quota runs out | Queue runs on the M3 Max overnight; use smaller bases (0.5B) for grids |
| Only one Mac, so `mlx` code is tested on one machine | `torch` stays first-class; Tajammul runs the mlx tests on every M4/M5 pull request |
| No qualified ARR reviewer | Route B: workshop archival paper, EMNLP demo, arXiv (section 9) |
| The 5 Apr paper deadline collides with packaging and the thesis | Writing starts in Week 10; the thesis reuses the paper's sections and numbers; packaging moves to Week 14 |
| Someone falls behind | The secondary picks up that week's must-have; *(stretch)* items are dropped first |
| A result is negative | Keep it. The proposal promises negative results, and the pre-registration makes a negative paper result credible |
| Defence, review or workshop dates differ | Shift the weeks; keep the order. Re-check workshop dates in January |
