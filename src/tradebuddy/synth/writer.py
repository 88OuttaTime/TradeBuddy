"""Write a SyntheticDataset to disk: one activity CSV per account plus ground truth."""

from __future__ import annotations

import dataclasses
import json
from datetime import date, time
from decimal import Decimal
from enum import Enum
from pathlib import Path

from tradebuddy.models import AccountKind, OptionContract
from tradebuddy.synth.generator import SyntheticDataset
from tradebuddy.synth.robinhood_csv import render_activity_csv


def _jsonable(x):
    if isinstance(x, Enum):
        return x.value
    if isinstance(x, (date, time)):
        return x.isoformat()
    if isinstance(x, Decimal):
        return str(x)
    if isinstance(x, OptionContract):
        return {"description": x.description(), **{k: _jsonable(v) for k, v in dataclasses.asdict(x).items()}}
    if dataclasses.is_dataclass(x):
        return {f.name: _jsonable(getattr(x, f.name)) for f in dataclasses.fields(x)}
    if isinstance(x, dict):
        return {str(k): _jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_jsonable(v) for v in x]
    return x


def write_dataset(ds: SyntheticDataset, out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for account in AccountKind:
        p = out_dir / f"activity_{account.value}.csv"
        p.write_text(render_activity_csv(ds.events_for(account)), encoding="utf-8")
        written.append(p)
    events = out_dir / "events_truth.jsonl"
    with events.open("w", encoding="utf-8") as fh:
        for e in ds.events:
            fh.write(json.dumps(_jsonable(e), sort_keys=True) + "\n")
    written.append(events)
    truth = out_dir / "scenarios_truth.json"
    truth.write_text(
        json.dumps(
            {
                "window": [ds.window_start.isoformat(), ds.window_end.isoformat()],
                "config": _jsonable(ds.config),
                "scenarios": _jsonable(ds.scenarios),
            },
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    written.append(truth)
    return written
