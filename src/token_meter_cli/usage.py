"""Project selected JSONL records to counts. Keep source IDs in memory only."""

import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from importlib.resources import files
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

CATALOG = json.loads(files(__package__).joinpath("rates.json").read_text("utf-8"))
type Row = dict[str, Any]


class InputError(Exception):
    """A selected file could not be interpreted without losing evidence."""

    code = "input"


def obj(value: object) -> Row:
    return value if isinstance(value, dict) else {}


def text(value: object) -> str:
    return value if isinstance(value, str) else ""


def number(usage: Row, key: str) -> int | None:
    value = usage.get(key)
    return value if type(value) is int and 0 <= value < 2**63 else None


class Counts(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True)
    raw_input: int | None
    uncached_input: int | None
    cache_read: int | None
    cache_write: int | None
    output: int | None


@dataclass(frozen=True)
class Record:
    counts: Counts
    estimate: Decimal | None
    assumed_standard: bool


def price(
    key: str, stamp: str, tier: str, units: dict[str, int | None]
) -> Decimal | None:
    rate = CATALOG["rates"].get(key)
    if not rate or tier not in ("", "standard"):
        return None
    try:
        when = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    if when.tzinfo is None or when < datetime.fromisoformat(rate["since"]):
        return None
    amount = Decimal(0)
    for field, per_million in rate["usd_per_million"].items():
        count = units.get(field)
        if count is None:
            return None
        amount += Decimal(per_million) * count
    return amount / 1_000_000


def project(
    agent: str, usage: Row, model: str, provider: str, stamp: str, tier: str
) -> Record:
    raw = number(usage, "input_tokens")
    output = number(usage, "output_tokens")
    if agent == "claude":
        read = number(usage, "cache_read_input_tokens")
        write = number(usage, "cache_creation_input_tokens")
        counts = Counts(
            raw_input=raw,
            uncached_input=raw,
            cache_read=read,
            cache_write=write,
            output=output,
        )
        detail = obj(usage.get("cache_creation"))
        short = number(detail, "ephemeral_5m_input_tokens")
        long = number(detail, "ephemeral_1h_input_tokens")
        units = counts.model_dump()
        units.update(cache_write_5m=short, cache_write_1h=long)
        consistent = short is not None and long is not None and write == short + long
        key = f"anthropic/{model}/default"
    else:
        read = number(usage, "cached_input_tokens")
        # Some Codex writers initialize absent cache-write counters to zero.
        write = number(usage, "cache_write_input_tokens") or None
        uncached = None
        if (
            raw is not None
            and read is not None
            and write is not None
            and raw >= read + write
        ):
            uncached = raw - read - write
        counts = Counts(
            raw_input=raw,
            uncached_input=uncached,
            cache_read=read,
            cache_write=write,
            output=output,
        )
        units = counts.model_dump()
        band = "long" if raw is not None and raw > 272_000 else "short"
        key = f"openai/{model}/{band}"
        total = number(usage, "total_tokens")
        reasoning = number(usage, "reasoning_output_tokens")
        consistent = (
            provider == "openai"
            and raw is not None
            and output is not None
            and ("total_tokens" not in usage or total == raw + output)
            and (
                "reasoning_output_tokens" not in usage
                or (reasoning is not None and reasoning <= output)
            )
        )
    estimate = price(key, stamp, tier, units) if consistent else None
    return Record(counts, estimate, estimate is not None and not tier)


class Reader:
    """One agent per invocation, with response IDs shared across selected files."""

    def __init__(self, agent: str) -> None:
        self.agent = agent
        self.records: dict[str, Record | None] = {}
        self.no_id = 0
        self.snapshots: list[Row] = []

    def read(self, path: Path) -> None:
        if not path.is_file():
            raise InputError("Select a regular JSONL file.")
        try:
            with path.open("rb") as stream:
                self.ingest(self.rows(stream))
        except OSError:
            raise InputError("Could not read the selected file.") from None

    @staticmethod
    def rows(stream: Iterable[bytes]) -> Iterator[Row]:
        for line_number, raw in enumerate(stream, 1):
            if not raw.strip():
                continue
            try:
                row = json.loads(raw)
                if not isinstance(row, dict):
                    raise TypeError
            except (ValueError, TypeError, RecursionError):
                raise InputError(
                    f"Expected a JSON object on line {line_number}."
                ) from None
            yield row

    def ingest(self, rows: Iterable[Row]) -> None:
        provider = model = ""
        turns: dict[str, str] = {}
        fork = False
        recognized = False
        last_total: Row | None = None
        for row in rows:
            kind = row.get("type")
            payload = obj(row.get("payload"))
            if self.agent == "claude":
                if kind == "fork-context-ref":
                    fork = True
                elif kind == "user":
                    fork = False
                msg = obj(row.get("message"))
                if fork or kind != "assistant" or not text(msg.get("stop_reason")):
                    continue
                ident = text(msg.get("id")) or text(row.get("requestId"))
                model = text(msg.get("model"))
                usage = obj(msg.get("usage"))
            else:
                if kind == "session_meta":
                    provider = text(payload.get("model_provider"))
                    turns.clear()
                    model = ""
                if kind == "turn_context":
                    model = text(payload.get("model"))
                    if turn := text(payload.get("turn_id")):
                        turns[turn] = model
                if kind == "event_msg" and payload.get("type") == "token_count":
                    info = obj(payload.get("info"))
                    if total := obj(info.get("total_token_usage")):
                        last_total = total
                if kind != "token_usage_record":
                    continue
                ident = text(payload.get("response_id"))
                usage = obj(payload.get("usage"))
            recognized = True
            if not ident:
                self.no_id += 1
                continue
            record = None
            if usage:
                turn_id = text(payload.get("turn_id"))
                selected = (
                    turns.get(turn_id, "")
                    if self.agent == "codex" and turn_id
                    else model
                )
                tier = text(usage.get("service_tier")) or text(
                    payload.get("service_tier")
                )
                record = project(
                    self.agent,
                    usage,
                    selected,
                    provider,
                    text(row.get("timestamp")),
                    tier,
                )
            if ident in self.records and self.records[ident] != record:
                raise InputError(
                    "Conflicting copies of a response. Check the selected files."
                )
            self.records[ident] = record
        if not recognized and last_total is not None:
            self.snapshots.append(
                {
                    field: number(last_total, field)
                    for field in (
                        "input_tokens",
                        "cached_input_tokens",
                        "output_tokens",
                    )
                }
            )
            return
        if not recognized:
            raise InputError(f"No supported {self.agent} records in a selected file.")

    def summary(self) -> Row:
        known = [r for r in self.records.values() if r is not None]
        missing = len(self.records) - len(known) + self.no_id
        result: Row = {
            "agent": self.agent,
            "responses": len(known) + missing,
            "responses_with_usage": len(known),
            "missing_usage": missing,
            "session_snapshots": self.snapshots,
            "standard_tier_assumed": sum(r.assumed_standard for r in known),
        }
        result["known_subtotals"] = {}
        for field in Counts.model_fields:
            values = [getattr(r.counts, field) for r in known]
            present = [v for v in values if v is not None]
            result["known_subtotals"][field] = sum(present) if present else None
            result[field] = (
                sum(values) if values and None not in values and not missing else None
            )
        estimates = [r.estimate for r in known if r.estimate is not None]
        result["api_equivalent_usd"] = (
            format(sum(estimates, Decimal(0)), "f")
            if estimates and len(estimates) == len(known) and not missing
            else None
        )
        return result
