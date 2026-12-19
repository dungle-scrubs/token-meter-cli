# Token Meter

Compare coding-agent token usage without double-counting cached input.

Did Codex use five times as many input tokens as Claude Code? In this
synthetic example, both used 10,000. Codex includes cache reads and writes
in its raw input count. Claude Code lists them separately.

```console
$ token-meter --demo
Agent   Raw input  Uncached   Read  Write  Output
claude      2,000     2,000  7,000  1,000     500
codex      10,000     2,000  7,000  1,000     500
Read and Write are cache tokens. ? means unknown.
...
```

## Install

With Git and [uv](https://docs.astral.sh/uv/getting-started/installation/),
run the following commands. The CLI requires Python 3.12 or later.
The demo runs locally without a server, account, or API key.

```sh
git clone https://github.com/dungle-scrubs/token-meter-cli.git
cd token-meter-cli
sh scripts/install.sh
export PATH="$(uv tool dir --bin):$PATH"
token-meter --demo
```

## Usage

### Compare two session files

Try the bundled [Claude Code](src/token_meter_cli/examples/claude.jsonl)
and [Codex](src/token_meter_cli/examples/codex.jsonl) files from the checkout.
Replace either path with a session file you choose.

```sh
token-meter --claude src/token_meter_cli/examples/claude.jsonl \
  --codex src/token_meter_cli/examples/codex.jsonl
```

### Check a single session

Pass one file to see how many responses reported usage and how many
lacked counts. A question mark means the total is incomplete.

```sh
token-meter --codex src/token_meter_cli/examples/codex.jsonl
```

### Check for double counting

Repeat a flag to group multiple files from one agent. Try the same
response twice. The JSON report still counts one Claude response.

```sh
token-meter --claude src/token_meter_cli/examples/claude.jsonl \
  --claude src/token_meter_cli/examples/claude.jsonl --json
```

## Reference

Token Meter reads the JSONL files you select on your machine. It parses
whole lines, including any text they contain. It writes no ledger, makes
no network requests, and leaves prompts, replies, paths, and session IDs
out of usage reports.

### What counts

- Claude Code uses completed assistant messages with a stop reason.
  Codex uses `token_usage_record` responses. Repeated response IDs
  within one agent count once. Conflicting counts cause an error.
- If a Codex file has only cumulative `token_count` events, the last
  available session total appears separately. Snapshots can overlap.
  Never add them to the response table or to each other.
- Token Meter treats a missing or zero Codex cache-write field as
  unknown because some writers use zero for an absent counter. Without
  the split, the uncached count stays unknown too.
- JSON counts all observed responses in `responses`. The fields
  `responses_with_usage` and `missing_usage` show the split.
- JSON uses `null` for incomplete totals. Each group's `known_subtotals`
  shows the counts available for each field. A missing record can only
  appear in `missing_usage` if the file contains evidence of the response.

### API-equivalent estimates

Dollar figures estimate what the measured usage would cost at the
[bundled API rates](src/token_meter_cli/rates.json). They do not measure
subscription spending. The catalog is a dated snapshot and does not update
automatically. Each entry includes its source and start date.

A missing tier defaults to standard and appears as an assumption.
Unsupported models, missing pricing details, or incomplete usage leave the
estimate unknown. Claude cache writes need the five-minute and one-hour
breakdown. A Codex price requires an OpenAI provider and model context.

### Exit codes

Exit 0 means success, 1 means a file or record error, and 2 means invalid
arguments. With `--json`, failures return an `error` object with `code`
and `message`.

## Contributing

Use synthetic fixtures. Run the following checks from the repository root.

```sh
uv sync --locked
uv run pytest
uv run ruff check
uv run ruff format --check
uv run ty check
```

## License

[MIT](LICENSE)
