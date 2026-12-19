import json
from pathlib import Path

import pytest

from token_meter_cli.cli import demo
from token_meter_cli.usage import InputError, Reader, Row


def codex(usage: Row | None, ident: str = "one") -> Row:
    return {
        "type": "token_usage_record",
        "timestamp": "2026-12-10T12:00:00Z",
        "payload": {"response_id": ident, "usage": usage},
    }


def snapshot(total: int) -> Row:
    return {
        "type": "event_msg",
        "payload": {
            "type": "token_count",
            "info": {
                "total_token_usage": {"input_tokens": total, "cached_input_tokens": 30}
            },
        },
    }


def test_same_breakdown_different_raw_counts() -> None:
    a, b = demo()
    assert (a["raw_input"], b["raw_input"]) == (2000, 10000)
    for row in (a, b):
        assert [
            row[k] for k in ("uncached_input", "cache_read", "cache_write", "output")
        ] == [2000, 7000, 1000, 500]
        assert row["standard_tier_assumed"] == 1
    assert [a["api_equivalent_usd"], b["api_equivalent_usd"]] == ["0.0129", "0.0122"]


def test_snapshots_never_stack() -> None:
    reader = Reader("codex")
    reader.ingest([snapshot(100), snapshot(300)])
    s = reader.summary()
    assert s["session_snapshots"] == [
        {"input_tokens": 300, "cached_input_tokens": 30, "output_tokens": None}
    ]
    assert s["raw_input"] is None and s["responses"] == 0


def test_cumulative_counts_do_not_inflate_responses(tmp_path: Path) -> None:
    first = codex(
        {
            "input_tokens": 100,
            "cached_input_tokens": 30,
            "cache_write_input_tokens": 10,
            "output_tokens": 20,
        }
    )
    path = tmp_path / "example.jsonl"
    path.write_text("\n".join(map(json.dumps, [snapshot(999999), first, first])))
    reader = Reader("codex")
    reader.read(path)
    reader.read(path)
    result = reader.summary()
    assert result["raw_input"] == 100 and result["uncached_input"] == 60
    assert not result["session_snapshots"]
    assert result["api_equivalent_usd"] is None


@pytest.mark.parametrize("write", [None, 0, -1, True, "1", 101])
def test_uncertain_write_keeps_remainder_unknown(write: object) -> None:
    reader = Reader("codex")
    reader.ingest(
        [
            codex(
                {
                    "input_tokens": 100,
                    "cached_input_tokens": 30,
                    "cache_write_input_tokens": write,
                }
            )
        ]
    )
    assert reader.summary()["uncached_input"] is None


def test_missing_response_does_not_become_zero() -> None:
    reader = Reader("codex")
    reader.ingest([codex({"output_tokens": 123}), codex(None, "two")])
    s = reader.summary()
    assert s["missing_usage"] == 1
    assert s["output"] is None and s["known_subtotals"]["output"] == 123


def test_conflicting_replay_fails() -> None:
    with pytest.raises(InputError, match="Conflicting"):
        Reader("codex").ingest(
            [codex({"output_tokens": 1}), codex({"output_tokens": 2})]
        )


@pytest.mark.parametrize("change", ["date", "tier", "total", "provider", "model"])
def test_uncertain_estimate(change: str) -> None:
    reader = Reader("codex")
    event = codex(
        {
            "input_tokens": 100,
            "cached_input_tokens": 30,
            "cache_write_input_tokens": 10,
            "output_tokens": 20,
        }
    )
    if change == "date":
        event["timestamp"] = "2020-01-01T00:00:00Z"
    if change == "tier":
        event["payload"]["service_tier"] = "priority"
    if change == "total":
        event["payload"]["usage"]["total_tokens"] = 1
    reader.ingest(
        [
            {
                "type": "session_meta",
                "payload": {
                    "model_provider": "local" if change == "provider" else "openai"
                },
            },
            {
                "type": "turn_context",
                "payload": {"model": "unknown" if change == "model" else "gpt-6.2-sol"},
            },
            event,
        ]
    )
    assert reader.summary()["api_equivalent_usd"] is None


def test_claude_fork_excludes_parent() -> None:
    msg = {
        "type": "assistant",
        "message": {
            "id": "a",
            "stop_reason": "end_turn",
            "usage": {"output_tokens": 7},
        },
    }
    reader = Reader("claude")
    reader.ingest([{"type": "fork-context-ref"}, msg, {"type": "user"}, msg])
    assert reader.summary()["responses"] == 1


def test_unmatched_turn_never_borrows_another_model() -> None:
    reader = Reader("codex")
    event = codex(
        {
            "input_tokens": 100,
            "cached_input_tokens": 30,
            "cache_write_input_tokens": 10,
            "output_tokens": 20,
        }
    )
    event["payload"]["turn_id"] = "unseen"
    reader.ingest(
        [
            {"type": "session_meta", "payload": {"model_provider": "openai"}},
            {
                "type": "turn_context",
                "payload": {"model": "gpt-6.2-sol", "turn_id": "other"},
            },
            event,
        ]
    )
    result = reader.summary()
    assert result["uncached_input"] == 60
    assert result["api_equivalent_usd"] is None


def test_codex_gap_and_snapshot_are_not_combined() -> None:
    reader = Reader("codex")
    reader.ingest([snapshot(100), codex(None)])
    assert reader.summary()["missing_usage"] == 1
    assert reader.summary()["session_snapshots"] == []


def test_missing_fields_keep_partial_evidence() -> None:
    reader = Reader("codex")
    reader.ingest([codex({"output_tokens": 0}), codex({"input_tokens": 7}, "two")])
    row = reader.summary()
    assert row["output"] is None
    assert row["known_subtotals"]["output"] == 0
    assert row["known_subtotals"]["cache_read"] is None
