# M3 Synthetic Data Engine

**Owner:** Hussain Gillani (secondary: Sana Usman Wain)
**Status:** v0 (Phase 3) plus the Week 2 endpoint teacher. Teachers: the mock's template
generator, the resident backend (`local`), or an external OpenAI-compatible server
(`endpoint`, e.g. `mlx_lm.server` on a bigger Mac) with retries, an up-front key check, M7
scrubbing of shots that leave this machine, and usage in the health report and the job log.
The Datasets page can pick the endpoint teacher and shows its host and usage. One shared loop
rotates the few-shot seeds across labels and parses real-model replies. Curation with a health
report, deterministic splits, JSONL in chat format.
**Missing for v1:** the recorded Banking77 run with the M3 Max teacher (the Week 2 Done-when,
at least 90 % format-valid; 23 of 24 blocks in the three recorded 7B replies parse as valid;
run it with the teacher on this machine, since a Tailscale address gets scrubbed shots, see
Privacy below);
teacher pricing in M3 (`teacher_cost_usd` is null, the bench runner prices the tokens); a
seeded teacher (`GenerateIn.seed` picks the shots but is not sent, so endpoint data is not
reproducible); `Retry-After` and jitter on 429; a health-report count of synthetic inputs that
copy an M7 placeholder such as `<NAME>` from scrubbed shots; the `cloud` teacher; quality
scoring of individual examples (AlpaGasus-style rating with the teacher); instruction
evolution for diversity (WizardLM); and the data-efficiency curve experiment.
**Proposal section:** "M3 - Synthetic Data Engine"

## What this module does

1. **Seeds** are the task's live examples that are *not* held out
   (`SyntheticService._seed_examples`; the query literally says `split != "held_out"`).
2. **Generation**: the teacher gets the spec's `generation_prompt` plus eight worked examples
   and is asked for batches of eight in `INPUT: / OUTPUT: / ---` format (`teacher.py`). For
   classification each call shows seeds of eight different labels, rotating through the label
   list so every label is shown within `ceil(labels / 8)` calls, and asks for one new example
   per shown label; other task types get eight random seeds. The choice is seeded by
   `GenerateIn.seed` and the call number. The parser is line-based and case-insensitive; it
   accepts `---` or blank-line separated blocks, `**INPUT:**`, numbered or bulleted lists,
   `### Example 2` titles between blocks, quoted labels and a full stop after a label, and
   multi-line outputs for non-classify tasks (a closing remark after the last block is cut when
   no other output in the reply spans paragraphs). Only format-valid candidates count toward the
   target; the loop stops there or after `max(2, ceil(wanted / 8) * 3)` calls, where
   `wanted = int(target_size * 1.25)`. The mock backend provides `synthesize_examples`, a
   template generator that varies the seeds.
3. **Curation** (`curation.py`), in order: PII scrub (M7 detectors), format validation
   (labels for classify, JSON fields for extract), exact and near-duplicate removal (token-sort
   ratio ≥ 90; token-set would flag every superset as a copy) including against the **held-out** inputs (a near copy of a test example is
   contamination), length outliers, and a per-label cap for balance.
4. **Freeze**: synthetic rows go into `task_examples` with `source=synthetic`; train/valid is
   decided by a hash of the input and the seed; `train.jsonl` and `valid.jsonl` are written to
   `data/datasets/<id>/` in the chat format both `mlx-lm` and our torch loop read; the
   `datasets` row stores the **health report**.

## The endpoint teacher

Set `NEXUS_TEACHER_BASE_URL` (for example `http://127.0.0.1:8080/v1`), `NEXUS_TEACHER_MODEL`
and, for a URL that is not on this machine, `NEXUS_TEACHER_API_KEY`, then start a job with
`"teacher": "endpoint"`. "On this machine" means the host is `localhost` or a loopback IP
(127.0.0.0/8, ::1); a Tailscale or LAN address is another machine.

- **Keys.** An off-machine URL without a key is refused by `start()` with a 422 naming
  `NEXUS_TEACHER_API_KEY`, before any request. A keyless `mlx_lm.server` over Tailscale or a
  LAN accepts any placeholder key. On loopback no key is needed (M3 sends the placeholder
  `not-needed-on-loopback`, which the server ignores). The key is never logged, returned or
  written to the dataset, health report or `meta.json`. A user or password inside the URL is
  refused (httpx would send it instead of the key and log it).
- **Privacy.** Off this machine, every shot (input, and output unless it is one of the task's
  labels) goes through M7's `scrub` before it is sent, and the job is refused (403) while the
  `hard_local` setting is on. Loopback teachers are not scrubbed: the data stays on this
  machine. M7's name heuristic also replaces capitalised product and merchant names, so an
  off-machine teacher sees "I added my card to <NAME>" for "... to Apple Pay" and may copy
  `<NAME>` into synthetic inputs, which curation keeps. Record benchmark runs with the teacher
  on this machine (a Tailscale or LAN address is off it), or check
  `teacher_privacy.seed_entities_redacted`. The system message (the spec's `generation_prompt`,
  plus the label list when that prompt does not already name every label) is sent as written.
  Held-out rows are never sent.
- **Retries.** Transport errors, HTTP 408, 409, 429 and 5xx, and malformed 200 replies are
  retried 3 times after 1, 2 and 4 s. A bad key (401/403), a wrong path or model (404) or a
  configuration error fails at once. Cancellation is checked before each attempt and after
  each wait.
- **Timeout.** `NEXUS_TEACHER_TIMEOUT_S` (default 300 s) per reply: a non-streaming reply
  arrives only when generation ends, which takes minutes on a 70B teacher.
- **Cost.** M3 has no teacher prices, so it reports tokens (`teacher_usage`) and leaves
  `teacher_cost_usd` null; the bench runner prices the tokens. Each call's job-log line has its
  tokens, and the loop's last log line is `teacher usage: {...}` (the `teacher_usage` JSON),
  written even when a call fails for good or the job is cancelled. A final failure's error
  detail carries `teacher_usage` too, so a paid run that never freezes a dataset still records
  what it spent.

## Health report fields

`generated`, `kept`, `removed.{exact_duplicates, near_duplicates, held_out_near_duplicates,
format_invalid, length_outliers, label_cap}`, `pii.{entities_scrubbed, examples_affected}`,
`label_counts`, `label_balance_ratio`, `length.{input_chars, output_chars}`, `warnings`,
`seeds_used`, `held_out_excluded`, `split`, `teacher`, `backend` (`endpoint` for endpoint
runs), `duration_s`, and the teacher fields, which `meta.json` repeats:

| Field | Meaning |
|---|---|
| `teacher_usage` | `{calls, attempts, requested_blocks, parsed_blocks, tokens_in, tokens_out}` for every run; tokens are 0 when the teacher does not report them. Format-valid share = `(generated - removed.format_invalid) / requested_blocks`. |
| `teacher_model` | The configured `NEXUS_TEACHER_MODEL` |
| `teacher_model_served` | The model name the server reported (M6's client falls back to the configured name when a server omits it) |
| `teacher_host` | `scheme://host[:port]` only: no credentials, no path |
| `teacher_off_machine` | Whether the data left this machine |
| `teacher_seeded` | `false`: the job seed is not sent to the server |
| `teacher_privacy` | `{seed_entities_redacted, seeds_sent}` |
| `teacher_cost_usd`, `teacher_cost_note` | Null, and why |

For local and mock runs the endpoint fields (`teacher_model` to `teacher_cost_note`) are null.

## Files

| File | Role |
|---|---|
| `schemas.py` | `GenerateIn`, `DatasetOut`, `DatasetRecordOut` |
| `curation.py` | Pure curation steps and `CurationReport` |
| `teacher.py` | Per-call shot plan (label rotation) and the teacher reply parser |
| `service.py` | `SyntheticService`: start job, the shared teacher loop, the endpoint teacher (checks, retry, scrub), freeze, read datasets |
| `router.py` | `POST /api/v1/datasets/generate`, `GET /api/v1/datasets[/{id}[/records]]` |
| `tests/` | Curation steps, a full mock run, the proof that held-out inputs are absent from `train.jsonl`, the parser on recorded Qwen2.5-7B replies (`fixtures/`), shot rotation, and the endpoint teacher through the real M6 client with httpx mocked (keys, retries, privacy, a full job) |

## Learning notes

- **Why hold out before generating.** If the teacher sees a test example it may paraphrase it
  into the training set, and the evaluation then measures memorisation. Reserving the split
  first, and dropping near copies of held-out inputs, keeps the evaluation honest.
- **Why curate instead of generating more.** AlpaGasus showed a filtered subset beats the full
  synthetic set. Duplicates teach nothing new and skew the label balance.
- **Why rotate the shots.** A label-sorted pool's first eight seeds cover only a few labels;
  showing the same ones every call pulls the teacher toward them, and the per-label cap then
  throws most of its output away. Naming the eight target labels per batch spreads the
  output across all classes.
- **Why the chat JSONL format.** `{"messages": [system, user, assistant]}` is what `mlx-lm`'s
  LoRA trainer accepts directly, and a tokenizer chat template turns it into text for torch.
