from __future__ import annotations

import os

import pytest

from tradebuddy.synth import GeneratorConfig, SyntheticDataset, generate

# Soak test more seeds locally with e.g. TB_SEEDS=$(seq -s, 1 200) pytest
SEEDS = tuple(int(s) for s in os.environ.get("TB_SEEDS", "7,11,2024").split(","))


@pytest.fixture(scope="session")
def ds() -> SyntheticDataset:
    return generate(GeneratorConfig())


@pytest.fixture(scope="session", params=SEEDS, ids=lambda s: f"seed{s}")
def ds_any(request) -> SyntheticDataset:
    """Several seeds, so invariants aren't passing on one lucky draw."""
    return generate(GeneratorConfig(seed=request.param))
