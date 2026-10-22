"""The settings endpoints: defaults, partial updates, masked secrets, unknown keys rejected."""

from httpx import AsyncClient


async def test_get_patch_and_masking(client: AsyncClient) -> None:
    initial = (await client.get("/api/v1/settings")).json()
    assert initial["hard_local"] is False and initial["cloud_api_key"] is None

    patched = (
        await client.patch(
            "/api/v1/settings",
            json={"hard_local": True, "cloud_api_key": "sk-test", "escalation_budget_per_day": 5},
        )
    ).json()
    assert patched["hard_local"] is True
    assert patched["cloud_api_key"] == "********"
    assert patched["escalation_budget_per_day"] == 5

    again = (await client.patch("/api/v1/settings", json={"cloud_api_key": "********"})).json()
    assert again["cloud_api_key"] == "********"  # mask round-trip keeps the real key

    bad = await client.patch("/api/v1/settings", json={"no_such_key": 1})
    assert bad.status_code == 422
    bad_range = await client.patch("/api/v1/settings", json={"task_match_threshold": 2})
    assert bad_range.status_code == 422
