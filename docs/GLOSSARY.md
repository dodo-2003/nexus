# Glossary

Two lines each, in the order a newcomer meets them. Terms in *italics* are defined elsewhere in
the list.

**Open-weight model.** A language model whose trained weights are published for download (Qwen2.5,
SmolLM2, Llama 3.2) so it can run on your own machine. The licence still matters; see `ml/catalog.py`.

**Base model.** The unmodified open-weight model that every specialist starts from. NEXUS keeps one
base resident in memory and layers *adapters* on top of it.

**Parameter.** One learned number inside the model. "0.5B" means half a billion of them; more
parameters means more capability and more memory.

**Quantisation.** Storing weights with fewer bits (4-bit instead of 16-bit) so the model needs
roughly a quarter of the memory, at a small quality cost. `-4bit` in a model id means this.

**Fine-tuning.** Continuing to train a model on your own examples so it gets better at your task.
Full fine-tuning updates every parameter and needs datacentre memory.

**LoRA (Low-Rank Adaptation).** Fine-tuning that freezes the base model and trains two small
matrices per layer whose product approximates the change. The result, the *adapter*, is tiny.

**Rank (LoRA rank, `r`).** The inner size of those two matrices. Rank 8 is a few megabytes and
usually enough for a narrow task; higher rank learns more and costs more memory.

**QLoRA.** LoRA trained on top of a *quantised* base model, so even training fits in laptop
memory. On Macs, `mlx-lm` does this with a `-4bit` base. On CPU the `torch` backend does plain LoRA.

**Adapter.** The output of a LoRA run: a small file (tens of MB) that turns the base model into a
specialist when loaded. Many adapters share one base.

**Hot-swap.** Switching which adapter is active without reloading the base model. Should take
milliseconds; NEXUS measures and reports the swap latency (M5).

**Specialist / generalist.** A specialist is the base plus a task adapter. The generalist is the
base with no adapter, used when no specialist fits (M6).

**Cold-start problem.** You cannot fine-tune without examples, and most users have none. M2's two
intake modes exist to solve this.

**Understudy Mode.** A local proxy records your traffic to the paid API you already use, building a
dataset from real work. Opt-in, visibly indicated, inspectable (M2).

**Blueprint Mode.** A questionnaire describes the task and gives 5 to 20 examples; a *teacher*
generates the rest (M2 + M3).

**Teacher model.** A stronger model that writes synthetic training examples from the spec. Local on
big machines, remote as a disclosed one-time cost on small ones.

**Synthetic data / distillation.** Training a small *student* on a teacher's outputs. Works for a
bounded task; does **not** transfer general capability (the proposal's stated limitation).

**Held-out set.** Examples set aside *before* any synthesis and never trained on, so the evaluation
cannot be contaminated. The schema enforces this (`task_examples.split = held_out`).

**Health report.** M3's summary of a dataset: duplicates removed, PII scrubbed, length statistics,
label balance. Tells you whether the data is worth training on.

**Recipe.** The JSON next to every adapter recording base model, data, rank, learning rate,
iterations and backend, so a run can be reproduced (M4).

**Cascade.** A chain of models of increasing cost; a cheap one answers when confident and defers
otherwise. NEXUS's three-way version: specialist, generalist, cloud (M6).

**Confidence signal.** A number that predicts whether the local answer is right. v0 uses the mean
token log-probability; the proposal compares several because naive thresholds are known to fail.

**Log-probability.** The model's own probability for each token it generated, in log space. Near 0
means "sure", very negative means "guessing".

**Escalation.** Sending a request to a cloud model because the local system is not confident.
Costs money and *discloses* data, so it is budgeted and filtered (M6, M7).

**Hard-local mode.** Escalation disabled entirely. A property of the system, not a promise (M6).

**Escalation budget.** The maximum number of requests per day allowed to go to the cloud (M6).

**Redaction / rehydration.** Replacing sensitive entities with placeholders like `<EMAIL_1>` before
escalation, and putting the originals back into the answer locally (M7).

**Placeholder map.** The per-request table from placeholder to original value. It never leaves the
machine (M7).

**Leakage rate.** The fraction of escalated requests in which raw sensitive content slipped through.
Target: zero; measured, not assumed (M7, M8).

**Macro-F1.** The average of per-class F1 scores, so rare classes count as much as common ones.
Used for classification tasks (M8).

**ROUGE-L.** Overlap of the longest common subsequence between a generated text and a reference.
Used for generation tasks (M8).

**Cost per 1k requests.** Cloud: token prices times tokens. Local: electricity estimate from watts
times seconds. The dashboard shows both (M8).

**Over-refusal.** A model declining a benign request because it resembles a harmful one. Measured by
XSTest and OR-Bench; the reason M9's policy layer exists.

**Study Mode / Lab Mode.** M9 policy modes: conceptual explanation only, or full capability inside
the sandbox with audit. Set by an institution, not inherited from a provider.

**Sandbox (M9).** An isolated place to run model-generated code: no network, temp directory,
timeouts, output caps. With Docker each run gets its own locked-down container; without it the
code runs in a subprocess ("weak isolation"). Not to be confused with "the sandbox" meaning this
scaffold repository.

**Hash chain.** Each audit row stores the hash of the previous row plus its own content. Changing
any row breaks every hash after it, so tampering is detectable (M9).

**Backend (ML backend).** The library that runs and trains models: `mlx` (Apple Silicon), `torch`
(any OS), `mock` (deterministic, for tests). M1 picks one.

**Hardware tier.** Entry (8 to 16 GB), Mid (32 to 48 GB), Bench (128 GB). Decides the recommended
base model and whether a local teacher is feasible (M1).

**Unified memory.** Apple Silicon's single memory pool shared by CPU and GPU. Why a 70B teacher and a
small student can coexist on one Mac, and why MLX was chosen.

**SSE (Server-Sent Events).** A one-way stream from server to browser over plain HTTP. Used for job
progress and training logs (`/api/v1/jobs/{id}/events`).

**OpenAI-compatible endpoint.** `POST /v1/chat/completions` with the same request and response shape
as OpenAI's API, so existing apps can point at NEXUS unchanged.
