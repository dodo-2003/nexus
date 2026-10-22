# NEXUS: the proposal in plain words

*A newcomer's summary of `NEXUS-proposal (2).docx` (FCCU, Department of Computer Science,
2026). Team: Tajammul Iqbal, Sana Usman Wain, Hussain Gillani. Advisor: Muhammad Rauf Butt.*

## The problem in one paragraph

Most people use AI through a hosted frontier model and pay per token, forever, for a model that
can write sonnets and debug compilers while they ask it to do one narrow job over and over:
sort support tickets into eight categories, pull six fields out of an invoice, rewrite notes
into a house style. That arrangement has three costs. **Money:** the bill never ends and scales
with volume. **Custody:** the input leaves the premises, which for a doctor, lawyer or
accountant is not a preference but a prohibition. **Policy:** a model aligned for an anonymous
public refuses legitimate requests from students and professionals whose work merely resembles
something risky (over-refusal is measured in the literature, not just complained about).
Running an open-weight model locally fixes custody and policy at once, but a small general
model is a poor general assistant, so people try it, get disappointed, and go back to paying.

## The idea

The conclusion "small models are not good enough" comes from the wrong experiment. The right
question is whether a **small model specialised for one bounded task** is good enough for that
task. Parameter-efficient fine-tuning (LoRA, and QLoRA on a 4-bit base) makes that feasible on a
laptop and produces an adapter of a few tens of megabytes rather than a new multi-gigabyte
model. NEXUS is a local-first desktop application that turns one open-weight model (0.5B to 3B
parameters) into a collection of such specialists, and solves the two things that stop people:

1. **Nobody has training data.** Two intake modes fix the cold start:
   - **Understudy Mode**: a local proxy sits between the user's app and the paid API they
     already use, recording real requests and answers (opt-in, visibly indicated, inspect /
     redact / delete anything) until a local specialist can prove it has caught up.
   - **Blueprint Mode**: a guided questionnaire (objective, input and output shape, tone,
     edge cases, 5 to 20 worked examples) is compiled into a spec and a teacher model generates
     synthetic training data from it.
2. **A specialist must know its limits.** A **confidence dispatcher** routes each request to a
   specialist, the local generalist, or a cloud model, treating *disclosure* as a routed cost
   alongside money and latency. Anything escalated passes through a **privacy firewall** that
   swaps sensitive entities for placeholders and restores them locally. A **hard-local mode**
   disables escalation entirely.

The evaluation is designed to be falsifiable: the dashboard reports the tasks on which the
local model loses, the one-time cost of teacher-driven data generation is disclosed, and routing
accuracy is a first-class metric.

## Who it is for

Independent developers running narrow calls at volume; regulated professionals whose data may
not leave their custody (GDPR, HIPAA); educational institutions teaching security or health
material that general models refuse (they need a *governed* model: policy they set, activity
they can audit, execution they can contain); organisations under sovereignty or air-gap
constraints; and privacy-motivated individuals.

## The nine modules

| Module | What it does | Package |
|---|---|---|
| **M1 Hardware Autopilot** | Profiles memory, chip, disk; picks the largest base model, quantisation, LoRA rank, sequence length and batch that fit; predicts peak memory and duration before a run starts. Exists because "OOM after two hours" is how most first fine-tunes end. | `m1_autopilot` |
| **M2 Dual-mode Data Acquisition** | Understudy capture proxy (OpenAI-compatible, pass-through, opt-in recording) and the Blueprint questionnaire-to-spec compiler. | `m2_acquisition` |
| **M3 Synthetic Data Engine** | Expands a spec or captured corpus with a teacher model (local where hardware permits, remote as a disclosed one-time cost); near-duplicate removal, PII scrub, format validation, length balance; **held-out test set reserved before generation** so evaluation cannot be contaminated; curation filters for quality (AlpaGasus). | `m3_synthetic` |
| **M4 QLoRA Training Engine** | QLoRA via MLX with checkpointing, laptop manners (pause on battery, respect thermals, yield to foreground), versioned adapter plus a reproducible recipe. | `m4_training` |
| **M5 Adapter Registry and Multi-Adapter Runtime** | One quantised base resident; adapters hot-swapped per request; metadata, versions, provenance; import and export so a specialist trained on one machine runs on another. | `m5_registry` |
| **M6 Confidence Dispatcher and Cascade** | The three-way decision. Several candidate signals to compare (log-probability and entropy, a learned gate, embedding novelty, a verifier pass), because naive confidence thresholding is known to fail in identifiable conditions. Manual override, escalation budget, hard-local mode. | `m6_dispatcher` |
| **M7 Privacy Firewall** | Detects PII, credentials and secrets; consistent placeholders; transmits only the redacted form; rehydrates locally; refuses escalation above a sensitivity threshold and says so. | `m7_privacy` |
| **M8 Evaluation Harness and Dashboard** | Auto-generated evaluation from the held-out set; base vs specialist vs frontier on quality, latency, memory, energy and cost per thousand requests; regression tracking across versions; catastrophic-forgetting checks; dispatch precision and recall; **negative results reported on purpose**. | `m8_evaluation` |
| **M9 Sandbox, Policy Layer and Audit** | Isolated execution for model-generated code (no network by default, ephemeral filesystem, resource caps); institutional policy with a Study Mode and a Lab Mode; hash-chained, tamper-evident audit log for the supervising instructor. Safety drift after fine-tuning is measured, not assumed absent (Safe LoRA kept as a candidate control). | `m9_sandbox` |

## Hardware tiers (proposal Table 2)

| Tier | Unified memory | Specialist base | Local teacher | What the user gets |
|---|---|---|---|---|
| Entry | 8 to 16 GB | 0.5B to 1.5B, 4-bit | Not feasible: remote teacher or imported adapter | Runs a full fleet; trains small specialists slowly, typically overnight |
| Mid | 32 to 48 GB | 3B, 4-bit | 7B to 14B locally | Comfortable local training and data generation |
| Bench | 128 GB | 3B to 7B | 70B, 4-bit | The complete loop with no cloud dependency; the project's evaluation machine |

The deployment target is any device with 8 GB or more. The development bench (an M3 Max with
128 GB) is an instrument used to produce and measure the artefact, not a requirement.

## Research hypothesis

For a fixed, bounded task, a QLoRA-specialised sub-3B model on consumer hardware attains at
least X % of frontier task quality at no more than Y % of its cost while keeping 100 % of task
data on the user's machines; and a confidence dispatcher recovers a quantified share of the
residual gap while escalating no more than Z % of requests, with no raw sensitive content in
escalated requests. X, Y and Z are measured, per task, including tasks the local system loses.
**Stated limitation:** no claim about distilling *general* capability (Gudibande et al., "The
False Promise of Imitating Proprietary LLMs"); only task-bounded parity on held-out data from
the same distribution as the user's real work.

## Milestones (30 weeks)

| # | Milestone | Weeks | Gate |
|---|---|---|---|
| P0 | Proposal, literature review, ethics approval | 1 to 3 | Proposal defence passed |
| P1 | Environment, base-model evaluation, hardware profiler | 3 to 5 | Predicts peak memory within tolerance |
| P2 | Training engine, end to end on one hand-built dataset | 5 to 8 | First specialist trained |
| P3 | Serving runtime, OpenAI-compatible endpoint, hot-swap | 8 to 10 | **Vertical slice complete** |
| P4 | Blueprint Mode and synthetic data engine | 10 to 13 | Cold-start problem solved |
| P5 | Evaluation harness and dashboard | 13 to 16 | Mid-project review |
| P6 | Understudy Mode capture proxy | 16 to 18 | Both intake modes live |
| P7 | Confidence dispatcher and cascade | 18 to 21 | Core contribution measured |
| P8 | Privacy firewall | 21 to 23 | Privacy claim substantiated |
| P9 | Sandbox, policy layer, audit log | 23 to 25 | Ethics obligations met |
| P10 | Benchmark suite across four task domains | 25 to 27 | Hypothesis tested |
| P11 | Packaging, documentation, final report, defence | 27 to 30 | Final defence |

**This repository** is the sandbox: it corresponds to P1 to P3 with a working stub of every
later module, so P4 onward can be built on top of it. See `MODULES.md` for the status of each.

## Work division (proposal Table 4)

| Area | Primary | Secondary | Modules |
|---|---|---|---|
| Data acquisition and synthesis | Hussain Gillani | Sana Usman Wain | M2, M3 |
| Training, serving and hardware | Sana Usman Wain | Tajammul Iqbal | M1, M4, M5 |
| Dispatch, privacy and evaluation | Tajammul Iqbal | Hussain Gillani | M6, M7, M8 |
| Sandbox, policy and audit | Hussain Gillani | Tajammul Iqbal | M9 |
| Desktop UI and dashboard | Sana Usman Wain / Tajammul Iqbal | Hussain Gillani | frontend |
| Integration, packaging, documentation | Tajammul Iqbal | Sana / Hussain | `.github/`, `docs/` |

## Costs

The only non-trivial monetary cost is frontier-API credits for baselines (about USD 100), plus
electricity (about USD 10) and, only if distributing outside the department, the Apple
Developer Program (USD 99, **not** needed for this sandbox). The end user pays nothing but
electricity in hard-local mode. A break-even analysis will state the request volume below
which NEXUS is *not* cheaper than a hosted model.

## Final deliverable (per the proposal)

A packaged desktop application with a guided workflow from task definition to deployment; a
local inference server with an OpenAI-compatible endpoint; an adapter library with hot-swap and
both automatic dispatch and manual selection; an evaluation and cost-quality dashboard; a
sandboxed execution environment with a policy layer and audit log; and exportable adapters with
reproducible recipes.
