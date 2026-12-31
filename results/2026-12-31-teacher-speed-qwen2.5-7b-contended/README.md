# Teacher speed: Qwen2.5-7B-Instruct-4bit (Week 0), GPU contended

**Do not use these numbers for the teacher decision.** Another project's jobs were
using the GPU during this run, so the speed is far below what this Mac can do. The
clean re-run is in `results/2027-01-01-teacher-speed-qwen2.5-7b/` (72.9 tokens/s).
This folder is kept as a record of why GPU use must be checked before every bench run.

| | |
|---|---|
| Model | `mlx-community/Qwen2.5-7B-Instruct-4bit`, revision `c26a38f6a37d0a51b4e9a1eb3026530fa35d9fed` (Apache-2.0) |
| Weights | `model.safetensors`, 4,284,346,255 bytes, SHA-256 `86110f368236b53cf4c2336f991a85703b17bcc60bb75f292b4002ec0219f071` (matches the Hub) |
| Server | `mlx_lm.server` on 127.0.0.1:8080, started offline (`HF_HUB_OFFLINE=1`) from the HF cache with a relative snapshot path; mlx 0.32.4, mlx-lm 0.32.2 |
| Machine | Apple M3 Max (40-core GPU), 128 GB, macOS 27.2.1, on AC power |
| Command | `cd backend && uv run python scripts/teacher_speed.py --prompts 10 --max-tokens 256 --warmup 1 --out ../results/<this folder>/speed.json` |
| Measured | 2026-12-30 19:11 UTC |

## Result (contended)

- **Generation:** p50 10.89 tokens/s, p95 11.75 (min 10.57, max 11.87). Token counts come from the server's `usage` block, so they are not estimated.
- **Time to first token:** p50 0.45 s, p95 0.54 s.
- **Requests:** all 10 hit the 256-token limit, about 23.9 s each.
- **Cross-check without the server:** `mlx_lm.generate` with the same model and a 256-token answer gave 11.66 and 11.63 tokens/s on two runs. Prompt processing ran at 38 and 71 tokens/s, and peak memory was 4.49 GB. So the server is not the bottleneck.

## Why it is contended

With this model loaded but idle, `ioreg` reported the GPU at 98–99 % "Device Utilization". We sampled per-process GPU time (the AGXDeviceUserClient `accumulatedGPUTime`) over 5 s:

| Process | Share of GPU time |
|---|---|
| `python -m app.server` (another project, `ai-camera`) | about 62 % |
| `python -m scripts.build_hands label office` (`ai-camera`) | about 26 % |
| DisplayLink, WindowServer, Notification Centre | about 13 % together |

## How to re-measure

1. Stop the other GPU jobs and check that "Device Utilization" is low:
   `ioreg -r -d 1 -c IOAccelerator | grep -o '"Device Utilization %"=[0-9]*'`
2. Start the teacher from the repo root, pinned to this snapshot. The server reports
   `default_model`, so no local path ends up in `speed.json`:
   `HF_HUB_OFFLINE=1 uv --directory backend run mlx_lm.server --model ~/.cache/huggingface/hub/models--mlx-community--Qwen2.5-7B-Instruct-4bit/snapshots/c26a38f6a37d0a51b4e9a1eb3026530fa35d9fed --host 127.0.0.1 --port 8080`
3. Run the command above into a new `results/<date>-teacher-speed-qwen2.5-7b/` folder.
