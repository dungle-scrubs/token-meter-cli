"""Black-box pytest tests for the token_meter_cli CLI.

Each test runs the CLI as a subprocess (sys.executable -m token_meter_cli),
with the repo's src/ as the only PYTHONPATH entry, from an isolated tmp_path,
against synthetic session data only.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

SRC = str(Path(__file__).resolve().parents[1] / "src")
SENTINEL = "SYNTHETIC-CONTENT-SENTINEL-DO-NOT-PRINT"


def run_cli(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    """Run the CLI from cwd; src/ is the only PYTHONPATH entry."""
    env = dict(os.environ)
    env["PYTHONPATH"] = SRC
    return subprocess.run(
        [sys.executable, "-m", "token_meter_cli", *args],
        capture_output=True,
        cwd=cwd,
        env=env,
        text=True,
        check=False,
    )


def claude_line(
    msg_id: str, *, usage: bool = True, timestamp: str = "2026-01-02T03:04:05Z"
) -> str:
    """One synthetic Claude Code session line: a completed assistant message."""
    message: dict = {
        "id": msg_id,
        "stop_reason": "end_turn",
        "model": "demo-model",
        "content": [{"type": "text", "text": SENTINEL}],
    }
    if usage:
        message["usage"] = {"input_tokens": 7, "output_tokens": 3}
    return json.dumps(
        {
            "type": "assistant",
            "timestamp": timestamp,
            "sessionId": "sess-1",
            "message": message,
        }
    )


def write_claude_file(tmp_path: Path, name: str, lines: list[str]) -> str:
    """Write JSONL lines to tmp_path/name; return the absolute path."""
    path = tmp_path / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


def groups_by_agent(stdout: str) -> dict:
    """Parse the CLI's JSON output into {agent: group}."""
    return {group["agent"]: group for group in json.loads(stdout)["groups"]}


def assert_no_leak(proc: subprocess.CompletedProcess) -> None:
    """Synthetic message content must never reach stdout or stderr."""
    assert SENTINEL not in proc.stdout
    assert SENTINEL not in proc.stderr


def test_demo_json(tmp_path):
    proc = run_cli(tmp_path, "--demo", "--json")
    assert proc.returncode == 0
    groups = groups_by_agent(proc.stdout)
    assert set(groups) == {"claude", "codex"}
    for agent, group in groups.items():
        assert group["responses"] == 1, agent
        assert group["missing_usage"] == 0, agent
        assert group["uncached_input"] == 2000, agent
        assert group["cache_read"] == 7000, agent
        assert group["cache_write"] == 1000, agent
        assert group["output"] == 500, agent
        assert isinstance(group["api_equivalent_usd"], (str, type(None))), agent


def test_claude_duplicate_response_counted_once(tmp_path):
    path = write_claude_file(
        tmp_path,
        "claude.jsonl",
        [claude_line("m1"), claude_line("m1", timestamp="2026-01-02T03:04:06Z")],
    )
    proc = run_cli(tmp_path, "--claude", path, "--json")
    assert proc.returncode == 0
    groups = groups_by_agent(proc.stdout)
    assert set(groups) == {"claude"}
    group = groups["claude"]
    assert group["responses"] == 1
    assert group["missing_usage"] == 0
    assert group["uncached_input"] == 7
    assert group["cache_read"] is None
    assert group["cache_write"] is None
    assert group["output"] == 3
    assert group["api_equivalent_usd"] is None  # demo-model is unpriced
    assert_no_leak(proc)


def test_claude_missing_usage_counted(tmp_path):
    path = write_claude_file(
        tmp_path, "claude.jsonl", [claude_line("m1"), claude_line("m2", usage=False)]
    )
    proc = run_cli(tmp_path, "--claude", path, "--json")
    assert proc.returncode == 0
    group = groups_by_agent(proc.stdout)["claude"]
    assert group["responses"] == 2
    assert group["missing_usage"] == 1
    assert_no_leak(proc)


def test_repeated_claude_flags_aggregate(tmp_path):
    one = write_claude_file(tmp_path, "one.jsonl", [claude_line("m1")])
    two = write_claude_file(tmp_path, "two.jsonl", [claude_line("m2")])
    proc = run_cli(tmp_path, "--claude", one, "--claude", two, "--json")
    assert proc.returncode == 0
    group = groups_by_agent(proc.stdout)["claude"]
    assert group["responses"] == 2
    assert group["missing_usage"] == 0
    assert_no_leak(proc)


def test_no_input_is_usage_error(tmp_path):
    proc = run_cli(tmp_path, "--json")
    assert proc.returncode == 2


def test_unknown_flag_is_usage_error(tmp_path):
    proc = run_cli(tmp_path, "--no-such-flag", "--json")
    assert proc.returncode == 2


def test_invalid_json_input_reports_error_without_leak(tmp_path):
    bad = tmp_path / "bad.jsonl"
    line = '{"type": "assistant", "message": "' + SENTINEL + '"'
    bad.write_text(line + "\n", encoding="utf-8")
    proc = run_cli(tmp_path, "--claude", str(bad), "--json")
    assert proc.returncode == 1
    error = json.loads(proc.stdout)["error"]
    assert isinstance(error["code"], str) and error["code"]
    assert isinstance(error["message"], str) and error["message"]
    assert_no_leak(proc)
