"""The M3 'endpoint' teacher: generate through an external OpenAI-compatible model."""

import pytest

from nexus.db.engine import init_db
from nexus.modules.m3_synthetic.schemas import GenerateIn
from nexus.modules.m3_synthetic.service import SyntheticService


@pytest.fixture
def sessions():
    """An in-memory database; yields the session factory (the endpoint path never uses it)."""
    engine, factory = init_db("sqlite://", create_all=True)
    try:
        yield factory
    finally:
        engine.dispose()


class _FakeTeacher:
    """Stand-in teacher: returns ready-made INPUT/OUTPUT blocks, no network."""

    model = "fake-teacher"

    def complete(self, messages, *, max_tokens, temperature):
        from nexus.modules.m6_dispatcher.cloud import CloudResult

        text = "\n".join(f"INPUT: query {i}\nOUTPUT: card_arrival\n---" for i in range(8))
        return CloudResult(text=text, model=self.model, tokens_in=1, tokens_out=1, cost_usd=0.0)


class _FakeCtx:
    """A no-op job context (the real one streams progress to the UI)."""

    def check_cancelled(self):
        pass

    def log(self, *args, **kwargs):
        pass

    def progress(self, *args, **kwargs):
        pass


def test_endpoint_teacher_requires_config(sessions, tmp_path):
    svc = SyntheticService(sessions, None, tmp_path)
    with pytest.raises(Exception, match="NEXUS_TEACHER_BASE_URL"):
        svc._teacher_client()


def test_endpoint_teacher_generates_examples(monkeypatch, sessions, tmp_path):
    svc = SyntheticService(
        sessions,
        None,
        tmp_path,
        teacher_base_url="http://teacher.local/v1",
        teacher_model="fake-teacher",
        teacher_api_key="k",
    )
    monkeypatch.setattr(svc, "_teacher_client", lambda: _FakeTeacher())
    body = GenerateIn(task_id="t", target_size=10, teacher="endpoint")
    candidates = svc._generate(
        _FakeCtx(),  # pyright: ignore[reportArgumentType]
        spec={},
        seeds=[("hello", "card_arrival")],
        body=body,
        output_schema={},
    )
    assert len(candidates) >= 10
    assert all(c.output == "card_arrival" for c in candidates)
