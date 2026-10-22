"""The settings store: defaults, overrides, and masked secrets."""

from pathlib import Path

from nexus.core.settings_store import MASK, SettingsStore
from nexus.db.engine import init_db


def test_defaults_overrides_and_masking(tmp_path: Path) -> None:
    _engine, factory = init_db(f"sqlite:///{tmp_path / 's.db'}", create_all=True)
    with factory() as session:
        store = SettingsStore(session)
        assert store.get("hard_local") is False
        store.set("hard_local", True)
        store.set("cloud_api_key", "sk-live")
        session.commit()
    with factory() as session:
        store = SettingsStore(session)
        assert store.get("hard_local") is True
        assert store.get("cloud_api_key") == "sk-live"
        listed = store.all()
        assert listed["cloud_api_key"] == MASK
        assert listed["escalation_budget_per_day"] == 50
        # Writing the mask back must not overwrite the real secret.
        store.update({"cloud_api_key": MASK, "escalation_budget_per_day": 10})
        assert store.get("cloud_api_key") == "sk-live"
        assert store.get("escalation_budget_per_day") == 10
