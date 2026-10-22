# M3 Synthetic Data Engine

**Owner:** Hussain Gillani (secondary: Sana Usman Wain)
**Status:** v0 (Phase 3). Local teacher (the resident backend, or the mock's template
generator), curation with a health report, deterministic splits, JSONL in chat format.
**Missing for v1:** the cloud teacher (wired to the M6 cloud client in Phase 5, cost disclosed
per run), quality scoring of individual examples (AlpaGasus-style rating with the teacher),
instruction evolution for diversity (WizardLM), and the data-efficiency curve experiment.
**Proposal section:** "M3 - Synthetic Data Engine"

## What this module does

1. **Seeds** are the task's live examples that are *not* held out
   (`SyntheticService._seed_examples`; the query literally says `split != "held_out"`).
2. **Generation**: the teacher gets the spec's `generation_prompt` plus up to eight worked
   examples and is asked for batches in `INPUT: / OUTPUT: / ---` format. The mock backend
   provides `synthesize_examples`, a template generator that varies the seeds.
3. **Curation** (`curation.py`), in order: PII scrub (M7 detectors), format validation
   (labels for classify, JSON fields for extract), exact and near-duplicate removal (token-sort
   ratio ≥ 90; token-set would flag every superset as a copy) including against the **held-out** inputs (a near copy of a test example is
   contamination), length outliers, and a per-label cap for balance.
4. **Freeze**: synthetic rows go into `task_examples` with `source=synthetic`; train/valid is
   decided by a hash of the input and the seed; `train.jsonl` and `valid.jsonl` are written to
   `data/datasets/<id>/` in the chat format both `mlx-lm` and our torch loop read; the
   `datasets` row stores the **health report**.

## Health report fields

`generated`, `kept`, `removed.{exact_duplicates, near_duplicates, held_out_near_duplicates,
format_invalid, length_outliers, label_cap}`, `pii.{entities_scrubbed, examples_affected}`,
`label_counts`, `label_balance_ratio`, `length.{input_chars, output_chars}`, `warnings`,
`seeds_used`, `held_out_excluded`, `split`, `teacher`, `backend`, `duration_s`.

## Files

| File | Role |
|---|---|
| `schemas.py` | `GenerateIn`, `DatasetOut`, `DatasetRecordOut` |
| `curation.py` | Pure curation steps and `CurationReport` |
| `service.py` | `SyntheticService`: start job, generate, freeze, read datasets |
| `router.py` | `POST /api/v1/datasets/generate`, `GET /api/v1/datasets[/{id}[/records]]` |
| `tests/` | Curation steps, a full mock run, and the proof that held-out inputs are absent from `train.jsonl` |

## Learning notes

- **Why hold out before generating.** If the teacher sees a test example it may paraphrase it
  into the training set, and the evaluation then measures memorisation. Reserving the split
  first, and dropping near copies of held-out inputs, keeps the evaluation honest.
- **Why curate instead of generating more.** AlpaGasus showed a filtered subset beats the full
  synthetic set. Duplicates teach nothing new and skew the label balance.
- **Why the chat JSONL format.** `{"messages": [system, user, assistant]}` is what `mlx-lm`'s
  LoRA trainer accepts directly, and a tokenizer chat template turns it into text for torch.
