# NEXUS backend

The FastAPI service behind NEXUS: nine proposal modules (M1 to M9), three ML backends
(`mlx`, `torch`, `mock`), a SQLite database and an OpenAI-compatible chat endpoint.
Start at [`nexus/main.py`](nexus/main.py) and read [`../docs/CODE-TOUR.md`](../docs/CODE-TOUR.md).

```bash
uv sync                      # base + dev tools
uv sync --extra torch        # add the CPU training backend (any OS)
uv sync --extra mlx          # add the Apple Silicon backend (Macs only)
uv run uvicorn nexus.main:app --reload --port 8000
uv run pytest
```
