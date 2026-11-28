"""Synthetic Robinhood-style data for tests and demos. Never mixed with real data."""

from tradebuddy.synth.generator import (
    ACCOUNT_KINDS,
    ActivityEvent,
    GeneratorConfig,
    ScenarioKind,
    ScenarioTruth,
    SyntheticDataset,
    generate,
)
from tradebuddy.synth.robinhood_csv import HEADER, render_activity_csv
from tradebuddy.synth.writer import write_dataset

__all__ = [
    "ACCOUNT_KINDS",
    "HEADER",
    "ActivityEvent",
    "GeneratorConfig",
    "ScenarioKind",
    "ScenarioTruth",
    "SyntheticDataset",
    "generate",
    "render_activity_csv",
    "write_dataset",
]
