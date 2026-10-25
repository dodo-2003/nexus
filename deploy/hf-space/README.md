---
title: NEXUS
emoji: 🧭
colorFrom: green
colorTo: gray
sdk: docker
app_port: 7860
pinned: false
short_description: Task-specialist small LLMs, FCCU FYP demo on CPU
---

# NEXUS demo

NEXUS turns one small open-weight language model into a set of task specialists that run on
the user's own machine. It is a Final Year Project at Forman Christian College University by
Tajammul Iqbal, Sana Usman Wain and Hussain Gillani, advised by Muhammad Rauf Butt.

**What this demo runs.** A CPU-only PyTorch backend on SmolLM2-135M, with training capped at
30 steps so the free machine stays responsive. Real QLoRA runs happen on Apple Silicon with
MLX. The database resets whenever the Space restarts, and sample data is re-created on boot.

**Trying it.** Browsing, the Playground chat, routing previews and redaction previews are
open to everyone. Creating tasks, training and other changes need the demo key, which the team
shares with invited friends. Enter it on the Settings page.

**The code** lives in a private GitHub repository. This Space holds only the Dockerfile, which
clones that repository at build time using a read-only token stored as a Space secret.
