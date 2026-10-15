import json

import pytest

from travel_agent.kafka.envelope import EnvelopeError, decode, encode, make
from travel_agent.kafka.scrub import REDACTED, Scrubber


def test_scrubs_known_values_patterns_and_secret_fields():
    s = Scrubber(["typed-secret-value-123", "short"])
    serp = "a" * 64
    out = s({
        "prompt": "my key is sk-ant-api03-AbCdEf123456_xyz and typed-secret-value-123",
        "result_text": f"GET /search?engine=google&api_key={serp}&q=x Bearer abcdefghijklmnopqrstuvwxyz",
        "input": {"api_key": "anything", "Authorization": "x", "booking_token": "WyJDalJJ" * 10},
        "nested": [{"note": "short stays", "n": 3, "ok": True, "none": None}],
    })
    assert "sk-ant-" not in out["prompt"] and "typed-secret-value-123" not in out["prompt"]
    assert out["prompt"].count(REDACTED) == 2
    assert serp not in out["result_text"] and "api_key=" + REDACTED in out["result_text"]
    assert "Bearer " + REDACTED in out["result_text"]
    assert out["input"]["api_key"] == REDACTED and out["input"]["Authorization"] == REDACTED
    assert out["input"]["booking_token"] == "WyJDalJJ" * 10  # public search token, kept
    assert out["nested"] == [{"note": "short stays", "n": 3, "ok": True, "none": None}]  # short literal ignored


def test_scrubber_reads_env_keys(monkeypatch):
    monkeypatch.setenv("SERPAPI_KEY", "serp-key-from-env-0001")
    monkeypatch.setattr("travel_agent.kafka.scrub.dotenv_values", lambda _p: {"AIRLABS_API_KEY": "airlabs-dot-0002"})
    s = Scrubber.from_env(extra=["typed-in-the-ui-0003"])
    text = s.text("serp-key-from-env-0001 airlabs-dot-0002 typed-in-the-ui-0003 ₹4,512")
    assert text == f"{REDACTED} {REDACTED} {REDACTED} ₹4,512"


def test_envelope_roundtrip_and_additive_fields():
    env = make("r1", 3, "eval", "tool_start", {"tool": "search_flights"}, case_id="c1",
               eval={"run": "x", "attempt": 1})
    back = decode(encode(env))
    assert back == env and back["schema_version"] == 1 and back["ts"].endswith("+00:00")
    assert "case_id" not in make("r1", 1, "cli", "tool_end", {})
    future = dict(env, new_field="ignored by old consumers")
    assert decode(json.dumps(future).encode())["new_field"]


@pytest.mark.parametrize("raw", [None, b"not json", b"[1]", b'{"run_id": "r"}',
                                 json.dumps({**make("r", 1, "cli", "t", {}), "seq": "1"}).encode(),
                                 json.dumps({**make("r", 1, "cli", "t", {}), "seq": True}).encode()])
def test_decode_rejects_malformed(raw):
    with pytest.raises(EnvelopeError):
        decode(raw)
