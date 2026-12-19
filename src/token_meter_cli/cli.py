"""Read only explicitly selected files, or use the embedded demonstration."""

import json
import sys
from importlib.resources import files
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from .usage import CATALOG, InputError, Reader, Row

app = typer.Typer(add_completion=False, pretty_exceptions_enable=False)


def demo() -> list[Row]:
    groups = []
    for agent in ("claude", "codex"):
        reader = Reader(agent)
        with (
            files(__package__)
            .joinpath("examples", f"{agent}.jsonl")
            .open("rb") as stream
        ):
            reader.ingest(reader.rows(stream))
        groups.append(reader.summary())
    return groups


def display(groups: list[Row]) -> None:
    console = Console(markup=False, highlight=False)
    table = Table(box=None, padding=(0, 1), pad_edge=False)
    table.add_column("Agent")
    for heading in ("Raw input", "Uncached", "Read", "Write", "Output"):
        table.add_column(heading, justify="right")
    for g in groups:
        if g["responses"]:
            table.add_row(
                g["agent"],
                *(
                    f"{g[k]:,}" if g[k] is not None else "?"
                    for k in (
                        "raw_input",
                        "uncached_input",
                        "cache_read",
                        "cache_write",
                        "output",
                    )
                ),
            )
    if table.row_count:
        console.print(table)
        console.print("Read and Write are cache tokens. ? means unknown.")
    for g in groups:
        if g["responses"]:
            amount = g["api_equivalent_usd"]
            value = "unknown" if amount is None else f"${amount}"
            note = " (standard tier assumed)" if g["standard_tier_assumed"] else ""
            console.print(
                f"{g['agent']}: {g['responses_with_usage']} with usage, {g['missing_usage']} missing. API-equivalent estimate: {value}{note}"
            )
        for index, snap in enumerate(g["session_snapshots"], 1):
            fields = ", ".join(
                f"{k}={v if v is not None else '?'}" for k, v in snap.items()
            )
            console.print(f"Codex session snapshot {index} (separate): {fields}")
    console.print("API estimates are not subscription spending.")


@app.command()
def compare(
    claude: Annotated[
        list[Path] | None,
        typer.Option(help="Claude Code session JSONL. Repeat for more files."),
    ] = None,
    codex: Annotated[
        list[Path] | None,
        typer.Option(help="Codex session JSONL. Repeat for more files."),
    ] = None,
    sample: Annotated[
        bool, typer.Option("--demo", help="Use synthetic responses instead of files.")
    ] = False,
    as_json: Annotated[
        bool, typer.Option("--json", help="Print counts and estimates as JSON.")
    ] = False,
) -> None:
    """Compare selected local sessions. Exit 0 for success, 1 for input errors, 2 for usage."""
    if sample == bool(claude or codex):
        raise typer.BadParameter(
            "Choose --demo or provide --claude FILE or --codex FILE."
        )
    groups = demo() if sample else []
    for agent, paths in (("claude", claude), ("codex", codex)):
        if paths:
            reader = Reader(agent)
            for position, path in enumerate(dict.fromkeys(paths), 1):
                try:
                    reader.read(path)
                except InputError as exc:
                    raise InputError(f"{agent} file {position}: {exc}") from None
            groups.append(reader.summary())
    if as_json:
        print(
            json.dumps(
                {
                    "groups": groups,
                    "catalog": CATALOG["version"],
                    "pricing": "API-equivalent estimate, not subscription spending",
                }
            )
        )
    else:
        display(groups)


def main() -> None:
    try:
        app(standalone_mode=False, prog_name="token-meter")
        return
    except typer.TyperException as exc:
        code, kind, message = 2, "usage", str(exc)
    except InputError as exc:
        code, kind, message = 1, exc.code, str(exc)
    if "--json" in sys.argv[1:]:
        print(json.dumps({"error": {"code": kind, "message": message}}))
    else:
        print(message, file=sys.stderr)
    raise SystemExit(code)
