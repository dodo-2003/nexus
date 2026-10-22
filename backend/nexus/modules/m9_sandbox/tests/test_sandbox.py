"""M9: policies, refusal in Study Mode, execution in Lab Mode, no network, tamper detection."""

from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import text

from nexus.modules.m9_sandbox.executor import execute


def test_executor_runs_python_blocks_network_and_times_out() -> None:
    ok = execute("print('hello'); import os; print(sorted(os.environ)[:3])")
    assert ok.exit_code == 0 and ok.stdout.startswith("hello") and "NEXUS_SANDBOX" in ok.stdout
    net = execute("import socket\nsocket.create_connection(('example.com', 80))")
    assert net.exit_code != 0 and "disabled" in net.stderr
    slow = execute("import time\ntime.sleep(5)", timeout_s=0.5)
    assert slow.timed_out and slow.exit_code is None
    big = execute("print('x' * 100000)")
    assert big.truncated and len(big.stdout) <= 64 * 1024


async def test_policy_gate_and_audit_chain(client: AsyncClient, app: FastAPI) -> None:
    policies = (await client.get("/api/v1/policies")).json()
    names = {p["name"]: p for p in policies}
    assert names["Study Mode"]["is_active"] and not names["Lab Mode"]["is_active"]

    refused = await client.post("/api/v1/sandbox/execute", json={"code": "print(1)"})
    assert refused.status_code == 403 and refused.json()["code"] == "forbidden"

    activated = await client.post(f"/api/v1/policies/{names['Lab Mode']['id']}/activate")
    assert activated.json()["is_active"] is True
    ran = await client.post("/api/v1/sandbox/execute", json={"code": "print('hello')"})
    assert ran.status_code == 200, ran.text
    body = ran.json()
    assert (
        body["stdout"].strip() == "hello"
        and body["exit_code"] == 0
        and body["policy"] == "Lab Mode"
    )
    assert body["audit_seq"] == 3  # refused, activate, execute

    rows = (await client.get("/api/v1/audit")).json()
    assert [r["action"] for r in rows] == ["sandbox.execute", "policy.activate", "sandbox.refused"]
    assert rows[-1]["prev_hash"] == "0" * 64
    verify = (await client.get("/api/v1/audit/verify")).json()
    assert verify == {"ok": True, "length": 3, "first_bad_seq": None, "head_hash": rows[0]["hash"]}

    # Tamper with the middle row straight in SQL: the chain must break there.
    with app.state.session_factory() as session:
        session.execute(text("update audit_log set actor = 'intruder' where seq = 2"))
        session.commit()
    tampered = (await client.get("/api/v1/audit/verify")).json()
    assert tampered["ok"] is False and tampered["first_bad_seq"] == 2

    unsupported = await client.post(
        "/api/v1/sandbox/execute", json={"code": "echo hi", "language": "bash"}
    )
    assert unsupported.status_code == 403


async def test_policy_crud(client: AsyncClient) -> None:
    created = await client.post(
        "/api/v1/policies",
        json={"name": "Exam Mode", "mode": "study", "rules": {"allow_code_execution": False}},
    )
    assert created.status_code == 201
    patched = await client.patch(
        f"/api/v1/policies/{created.json()['id']}",
        json={"mode": "lab", "rules": {"allow_code_execution": True, "max_timeout_s": 2}},
    )
    assert patched.json()["mode"] == "lab"
    assert len((await client.get("/api/v1/policies")).json()) == 3
    assert [r["action"] for r in (await client.get("/api/v1/audit")).json()] == [
        "policy.update",
        "policy.create",
    ]
