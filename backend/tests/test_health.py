"""The health endpoint answers and reports the test configuration."""

from httpx import AsyncClient


async def test_health_reports_version_and_backend(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["version"]
    assert body["backend"] == "mock"
    assert body["backends_available"]["mock"] is True
    assert body["db_path"].startswith("sqlite:///")
    assert body["demo_mode"] is False
