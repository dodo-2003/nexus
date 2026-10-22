"""M7 detectors: each entity type, overlaps, Luhn, scrub, and the weak name heuristic."""

from nexus.modules.m7_privacy.detectors import detect_all, luhn_ok, scrub, sensitivity_score


def test_detects_email_phone_url_card_iban_key() -> None:
    text = (
        "Mail sam.jones+x@example.co.uk or call +92 300 123 4567. See https://acme.io/a?b=1. "
        "Card 4111 1111 1111 1111, IBAN GB82 WEST 1234 5698 7654 32, key sk-abcdefghijklmnop1234."
    )
    kinds = [s.kind for s in detect_all(text)]
    assert kinds == ["EMAIL", "PHONE", "URL", "CARD", "IBAN", "API_KEY"]


def test_luhn_separates_cards_from_random_digits() -> None:
    assert luhn_ok("4111 1111 1111 1111")
    assert not luhn_ok("4111 1111 1111 1112")
    assert [s.kind for s in detect_all("ref 1234 5678 9012 3456 7")] == []


def test_overlaps_prefer_longer_span() -> None:
    spans = detect_all("visit https://me.example.com/u/sam@example.com now")
    assert [s.kind for s in spans] == ["URL"]


def test_scrub_replaces_with_unnumbered_placeholders() -> None:
    cleaned, n = scrub("Contact ali@x.org or 0300-1234567 today")
    assert cleaned == "Contact <EMAIL> or <PHONE> today"
    assert n == 2
    assert scrub("nothing here") == ("nothing here", 0)


def test_name_heuristic_is_weak_but_present() -> None:
    spans = detect_all("I spoke with Ayesha Khan yesterday. Please Refund me.")
    assert [s.text for s in spans if s.kind == "NAME"] == ["Ayesha Khan"]
    assert sensitivity_score(spans) == 1
    assert [s.kind for s in detect_all("Runs on Apple Silicon only")] == []


def test_sensitivity_weights_add_up() -> None:
    spans = detect_all("card 4111 1111 1111 1111 and key sk-abcdefghijklmnop1234")
    assert sensitivity_score(spans) == 10
