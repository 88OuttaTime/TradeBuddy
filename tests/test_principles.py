"""Guards for the brief's non-negotiables. Cheap to run, loud when broken."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Order-writing verbs that must never appear in TradeBuddy's own code.
FORBIDDEN = re.compile(
    r"\b(place|submit|replace|modify|cancel)_?(an_)?(equity_|option_|crypto_)?orders?\b", re.IGNORECASE
)


def test_gitignore_blocks_real_data():
    rules = (ROOT / ".gitignore").read_text().splitlines()
    for pattern in ("*.csv", "data/", "exports/", "cache/", ".env", "*token*.json"):
        assert pattern in rules


def test_no_data_files_tracked():
    try:
        out = subprocess.run(
            ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.splitlines()
    except (OSError, subprocess.CalledProcessError):
        return  # not a git checkout (e.g. sdist); nothing to check
    bad = [f for f in out if f.lower().endswith((".csv", ".tsv", ".xlsx", ".db", ".duckdb", ".sqlite"))]
    assert not bad, f"data files committed: {bad}"


def test_source_never_writes_orders():
    for path in (ROOT / "src").rglob("*.py"):
        text = path.read_text()
        assert not FORBIDDEN.search(text), f"order-writing call in {path}"
