from __future__ import annotations

import json

from tradebuddy.cli import main


def test_synth_writes_expected_files(tmp_path, capsys):
    assert main(["synth", "--out", str(tmp_path), "--seed", "5", "--days", "80"]) == 0
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == [
        "activity_agentic.csv",
        "activity_manual.csv",
        "activity_retirement.csv",
        "events_truth.jsonl",
        "scenarios_truth.json",
    ]
    truth = json.loads((tmp_path / "scenarios_truth.json").read_text())
    assert truth["scenarios"] and truth["config"]["seed"] == 5
    first_event = json.loads((tmp_path / "events_truth.jsonl").read_text().splitlines()[0])
    assert {"order_id", "account", "scenario_id", "fee"} <= first_event.keys()
    assert "scenarios" in capsys.readouterr().out
