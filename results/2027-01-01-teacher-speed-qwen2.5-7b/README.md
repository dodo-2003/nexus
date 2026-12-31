# Teacher speed: Qwen2.5-7B-Instruct-4bit (Week 0), idle GPU

This is the clean measurement. It replaces the contended run in
`results/2026-12-31-teacher-speed-qwen2.5-7b-contended/`, which another project's GPU
jobs slowed down to about 11 tokens/s.

| | |
|---|---|
| Model | `mlx-community/Qwen2.5-7B-Instruct-4bit`, revision `c26a38f6a37d0a51b4e9a1eb3026530fa35d9fed` (Apache-2.0) |
| Weights | `model.safetensors`, 4,284,346,255 bytes, SHA-256 `86110f368236b53cf4c2336f991a85703b17bcc60bb75f292b4002ec0219f071` (matches the Hub) |
| Server | `mlx_lm.server` on 127.0.0.1:8080, started offline (`HF_HUB_OFFLINE=1`) from the HF cache with a relative snapshot path; mlx 0.32.4, mlx-lm 0.32.2 |
| Machine | Apple M3 Max (40-core GPU), 128 GB, macOS 27.3.1, on AC power |
| GPU before the run | 7–23 % "Device Utilization" (window server and display only; no other GPU jobs running) |
| Command | `cd backend && uv run python scripts/teacher_speed.py --prompts 10 --max-tokens 256 --warmup 1 --out ../results/<this folder>/speed.json` |
| Measured | 2026-12-31 19:10 UTC |

## Result

- **Generation:** p50 72.9 tokens/s, p95 74.0 (min 69.7, max 74.3). Token counts come from the server's `usage` block, so they are not estimated.
- **Time to first token:** p50 0.085 s, p95 0.089 s.
- **Requests:** all 10 hit the 256-token limit, about 3.6 s each.
- **Cross-check without the server:** `mlx_lm.generate` with the same model gave 80.2 tokens/s (256-token answer) and 80.6 tokens/s (129-token answer). Prompt processing ran at 52 and 249 tokens/s on 12- and 43-token prompts, and peak memory was 4.34 and 4.50 GB. The server's HTTP streaming costs about 10 %.
- **Compared with the contended run:** 72.9 against 10.9 tokens/s, about 6.7 times faster.

## What this does and does not tell us

- The 7B is fast enough to be the dev-loop teacher: 1 million generated tokens takes about 3.8 hours at 72.9 tokens/s.
- It does **not** settle the paper's teacher. The pin rule is "70B if about 8 tokens/s or more on this bench, else 32B", and that needs the 70B measured here. Decode speed on Apple silicon is mostly limited by memory bandwidth, so scaling this result by weight size (4.3 GB to about 40 GB) puts a 4-bit 70B near 8 tokens/s: right on the line. Only a real run can decide it.

## How to re-measure

1. Check that no other GPU jobs are running and "Device Utilization" is low:
   `ioreg -r -d 1 -c IOAccelerator | grep -o '"Device Utilization %"=[0-9]*'`
2. Start the teacher from the repo root, pinned to this snapshot. The server reports
   `default_model`, so no local path ends up in `speed.json`:
   `HF_HUB_OFFLINE=1 uv --directory backend run mlx_lm.server --model ~/.cache/huggingface/hub/models--mlx-community--Qwen2.5-7B-Instruct-4bit/snapshots/c26a38f6a37d0a51b4e9a1eb3026530fa35d9fed --host 127.0.0.1 --port 8080`
3. Run the command above into a new `results/<date>-teacher-speed-qwen2.5-7b/` folder.
