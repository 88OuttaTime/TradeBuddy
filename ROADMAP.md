# Roadmap

Tracks progress against [docs/BRIEF.md](docs/BRIEF.md). Each phase lands as a PR to `main` with tests green and screenshots checked.

## P0 — Setup ✅ (PR open)

- [x] Package skeleton (`src/` layout, `tradebuddy` CLI, stdlib-only for now)
- [x] Core types: asset (stock / ETF / option / crypto reserved), account (manual / agentic / retirement), option contract, transaction codes
- [x] Synthetic Robinhood-style generator with ground truth: stock/ETF lots, fractional shares, partial fills, day trades, dividends, long options (closed / expired / exercised), verticals, iron condors, straddles, strangles, covered calls and CSPs (expired / assigned), rolled short puts, fees, transfers, open-at-end positions; manual, agentic and retirement accounts
- [x] pytest: coverage, accounting invariants, CSV format, CLI, guards for the non-negotiables
- [x] CI on GitHub Actions (Python 3.11–3.13, ruff, 100-seed soak)
- [x] README, ROADMAP
- [ ] Merge to `main` (on request)

## P1 — Ingest and trade reconstruction (next)

Blocked on: a scrubbed CSV sample, and a listing of the Trading MCP's tools.

- [ ] Robinhood CSV parser: header detection, quoted multi-line cells, `$`/parentheses money, `S` quantity suffix, footer, unknown codes logged rather than dropped
- [ ] Canonical fill model shared by the CSV and MCP adapters; ingest is idempotent (re-importing an overlapping report doesn't duplicate)
- [ ] Local store (DuckDB proposed; see decisions)
- [ ] FIFO lots → round-trip trades, fractional shares included
- [ ] Option leg grouping: verticals, straddles/strangles, iron condors, covered calls, CSPs
- [ ] Roll linking; assignment, exercise, expiry; fee attribution from Amount vs quantity × price
- [ ] Account tagging: manual / agentic / retirement
- [ ] Read-only Trading MCP client: an explicit allowlist of read tools, enforced in code and tested; account numbers hashed before storage
- [ ] Tests: reconstruction matches `scenarios_truth.json` exactly across many seeds

## P2 — Journal analytics
- [ ] Performance metrics: P/L, win rate, expectancy, profit factor, average win/loss, max drawdown, streaks, holding time, equity curve
- [ ] Breakdowns: ticker, asset type, strategy, DTE bucket, time of day, weekday, size, account
- [ ] Dashboard in the Workshop look (SpendyCheck tokens), with sample sizes and small-sample flags

## P3 — Behavior detectors
- [ ] Holding losers longer than winners; early exits on winners
- [ ] Revenge sizing; averaging down; overtrading days and loss-chasing
- [ ] Concentration risk; pattern-day-trader proximity
- [ ] Buying after a run-up (needs P4 price data)

## P4 — Price context
- [ ] Market-data options proposal (cost, history, intraday, historical options). **Ask before paying.**
- [ ] Candles with entries/exits; maximum favorable and adverse excursion per trade
- [ ] Opening-range-breakout metrics: range width, gap, breakout time, follow-through

## P5 — Learn from my trades
- [ ] Per-trade features; interpretable models (tree / gradient boosting + SHAP)
- [ ] Time-ordered purged CV and walk-forward; minimum-sample guards; plain-English rules with sample size and confidence

## P6 — Strategy lab
- [ ] Backtest rule variants on historical bars with walk-forward and out-of-sample checks
- [ ] Hand off to the agent for paper trading; compare live results with the backtest

---

## Open questions (to settle with real data)

| # | Question | Assumed for now | Settles it |
|---|---|---|---|
| 1 | Exact CSV header, quoting and date format | 9 columns, all quoted, `M/D/YYYY`, newest first | Scrubbed sample |
| 2 | Is there an account column, or one report per account type? | One report per account type (the report form asks for an account type) | Sample + how you export |
| 3 | Are Agentic-account trades in the activity report at all? | Unknown; MCP order history is the source for agent trades either way | Sample from the Agentic account |
| 4 | Expiration / assignment / exercise row shapes (`S` suffix, description prefix, which day they post) | `OEXP` "Option Expiration for …", qty `NS`; assignment posts the next business day with a stock row at the strike | Sample containing these |
| 5 | Are fees netted into Amount or separate rows? | Netted | Sample |
| 6 | Multi-line descriptions (`Name\nCUSIP: …`) | Yes for stock rows | Sample |
| 7 | Trading MCP tool names, read vs write, order-history depth and timestamps | Unlisted | `tools/list` after connecting |
| 8 | Time of day | CSV has dates only; intraday analysis (time-of-day, ORB) needs MCP order timestamps | MCP listing |

## Untested against real data

Everything. The generator imitates the Robinhood layout from public examples; the fee rates are approximations. No real export or MCP response has been seen yet.

## Decisions

- **2026-11-28** P0 is stdlib-only; analysis dependencies are added in the phase that first uses them.
- **2026-11-28** Synthetic ground truth lives beside the CSV, never inside it, so the parser can't cheat.
- **2026-11-28** Proposed: DuckDB for the local store (columnar, fast group-bys for P2 breakdowns, reads CSV/Parquet directly). SQLite is the fallback if a dependency-free store matters more. Confirm in P1.
