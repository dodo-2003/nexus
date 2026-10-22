"""M7: consistent placeholders, rehydration, refusal, leak counting, the debug endpoint."""

from httpx import AsyncClient

from nexus.modules.m7_privacy.service import (
    PlaceholderMap,
    escalation_allowed,
    leaks_in,
    redact,
    rehydrate,
)


def test_redact_uses_one_placeholder_per_value_across_messages() -> None:
    r = redact(
        [
            "Email sam@example.com about the invoice.",
            "Yes, sam@example.com again, and call +92 300 1234567.",
        ]
    )
    assert r.texts[0] == "Email <EMAIL_1> about the invoice."
    assert r.texts[1] == "Yes, <EMAIL_1> again, and call <PHONE_1>."
    assert r.placeholders == {"<EMAIL_1>": "sam@example.com", "<PHONE_1>": "+92 300 1234567"}
    assert r.count == 3 and r.counts_by_kind == {"EMAIL": 2, "PHONE": 1}
    assert r.score == 2 + 2 + 2


def test_rehydrate_round_trip_and_mangled_placeholders() -> None:
    r = redact(["Contact ali@x.org or 0300-1234567."])
    answer = "I will write to <EMAIL_1> and also call EMAIL_1's number <PHONE_1>."
    assert rehydrate(answer, r.placeholders) == (
        "I will write to ali@x.org and also call ali@x.org's number 0300-1234567."
    )
    assert rehydrate("nothing here", {}) == "nothing here"


def test_shared_map_across_calls() -> None:
    pmap = PlaceholderMap()
    first = redact(["a@b.co"], pmap)
    second = redact(["again a@b.co and c@d.io"], pmap)
    assert first.texts == ["<EMAIL_1>"]
    assert second.texts == ["again <EMAIL_1> and <EMAIL_2>"]


def test_sensitivity_threshold_refuses() -> None:
    low = redact(["my email is a@b.co"])
    high = redact(["card 4111 1111 1111 1111 and key sk-abcdefghijklmnop1234"])
    assert escalation_allowed(low, threshold=6) == (True, None)
    assert escalation_allowed(high, threshold=6) == (False, "sensitivity")


def test_leaks_in_counts_remaining_entities() -> None:
    assert leaks_in(["clean <EMAIL_1> text"]) == 0
    assert leaks_in(["oops raw@mail.com slipped through"]) == 1


async def test_redact_endpoint_and_stats(client: AsyncClient) -> None:
    body = (
        await client.post(
            "/api/v1/privacy/redact", json={"text": "Mail me at x@y.org, card 4111 1111 1111 1111"}
        )
    ).json()
    assert body["redacted"] == "Mail me at <EMAIL_1>, card <CARD_1>"
    assert body["placeholders"]["<CARD_1>"] == "4111 1111 1111 1111"
    assert [s["kind"] for s in body["spans"]] == ["EMAIL", "CARD"]
    assert body["sensitivity_score"] == 7 and body["escalation_allowed"] is False
    stats = (await client.get("/api/v1/privacy/stats")).json()
    assert stats["requests_total"] == 0 and stats["leakage_rate"] == 0.0
