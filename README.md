# TradeBuddy

Private, local trade-history analytics for Robinhood: stocks, ETFs and options. A trading journal that grades manual trades and an AI agent's trades side by side, finds the conditions behind losing trades, and tests rule changes before they go live. Sibling of [SpendyCheck](https://github.com/88OuttaTime/SpendyCheck), in the same Automation Workshop look.

- **Local and private:** trade data never leaves this machine and is never committed.
- **Read-only toward the broker:** this project never places, changes or cancels orders.
- **Honest analytics:** sample sizes shown, small samples flagged, no buy/sell signals.

Status: **P0 (setup)**. The spec is [docs/BRIEF.md](docs/BRIEF.md); progress is in [ROADMAP.md](ROADMAP.md).

## Quick start

```sh
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest                                # full suite
tradebuddy synth                      # synthetic data into data/synthetic/ (git-ignored)
TB_SEEDS=$(seq -s, 1 200) pytest -q   # soak: seed-parametrized tests run per seed
```

## Synthetic data

`tradebuddy synth` writes Robinhood-style activity reports plus the ground truth that reconstruction (P1) is tested against:

| File | What it is |
|---|---|
| `activity_manual.csv`, `activity_agentic.csv`, `activity_retirement.csv` | One activity report per account, in the Robinhood CSV layout |
| `events_truth.jsonl` | Every row with hidden fields: account, order id, leg, time of day, fee |
| `scenarios_truth.json` | Each trade lifecycle: strategy, outcome, rolls, realized P/L, fees, open/closed |

It covers stock and ETF round trips (multiple lots, fractional shares, partial fills, day trades), dividends, long options (closed, expired worthless, exercised), verticals, iron condors, straddles, strangles, covered calls and cash-secured puts (expired or assigned), rolled short puts, fees, transfers, and positions left open at the end of the window. Output is seeded and byte-identical for a given seed.

The CSV layout is based on public examples and **has not yet been checked against a real export**. See the open questions in the roadmap.

## Layout

```
src/tradebuddy/
  models.py          asset, account, option-contract and transaction-code types
  cli.py             `tradebuddy` command
  synth/             synthetic data generator, CSV renderer, writer
tests/               pytest suite, including guards for the non-negotiables
docs/BRIEF.md        project spec
ROADMAP.md           phase tracking, open questions, decisions
```
