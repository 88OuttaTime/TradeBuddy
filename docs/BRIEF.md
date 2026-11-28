# TradeBuddy — project brief

The founding brief, written when the project was spun out of SpendyCheck (November 2026). Treat it as the spec; ROADMAP.md tracks progress against it.

**TradeBuddy** is a private, local trade-history analyzer for my Robinhood account. It's a sibling of my SpendyCheck app (`88OuttaTime/SpendyCheck`) and should use the same **Automation Workshop** look: navy hero, keycap tags, Light / Dark / Midnight themes, IBM Plex. Borrow SpendyCheck's `src/style.css` tokens if you can reach that repo.

## Who it's for and why
- I trade most things on Robinhood: stocks, ETFs and options (single legs and spreads). No crypto right now, but I may add it later, so keep the asset model open to it.
- I'm also building an agentic trading system that trades through Robinhood's official Trading MCP. TradeBuddy is the feedback loop. It grades **my manual trades and the agent's trades side by side**, finds where each one loses money, and tests rule changes before they go live.
- Off-the-shelf journals (TraderSync, Tradervue, Edgewonk, TradesViz) exist. I want this one because it runs locally, can be built around my own strategies (opening-range breakout, options structure and days to expiry), and closes the loop with the agent.

## Principles (non-negotiable)
- **Local and private.** Trade data never leaves my machine. The data folder is in `.gitignore` (`*.csv`, `data/`, `exports/`, caches), and no real data goes in the repo, tests or screenshots. Network calls are only for market data, cached locally.
- **Read-only toward the broker.** This project never places, changes or cancels orders. It only reads.
- **Honest analytics.** Every number traces back to trades. Sample sizes are shown and small samples are flagged. No buy/sell recommendations and no price predictions presented as signals.
- **Machine learning learns from *my trades*, not the chart.** It's used to explain which conditions my winners and losers share: time-ordered validation, walk-forward testing, minimum-sample guards, and plain-English output. Price-pattern prediction is out of scope.
- Professional, easy, and fun to use, in the Workshop style.

## Data sources
1. **Robinhood account activity report (CSV).** In the app: Account → Reports and statements → Reports → Generate new report. It covers brokerage and retirement accounts; it does **not** include futures, crypto, or spending-account activity, and it can take hours to generate. Build a robust parser, and ask me for a header row plus 5–10 scrubbed sample rows before you finalize column handling. Expect options rows, assignments/exercises/expirations, fees, dividends, transfers, and partial fills.
2. **Robinhood Trading MCP** (`https://agent.robinhood.com/mcp/trading`, OAuth). Reads cover balances, positions and orders across accounts; order placement is confined to the separate Agentic account. Start by listing its tools and confirming which read endpoints exist. Use it to pull order history and tag every trade by account: **manual brokerage / agentic / retirement**. Read-only, as above.
3. **Market data** for price context. Propose two or three options with cost, history depth, intraday coverage, and whether they include historical options data. **Ask me before paying for anything.** Everything except price-context features must work without market data.

## Architecture (propose changes if you see better)
- A Python package with a CLI: pandas, numpy, scikit-learn (plus SHAP or similar for explanations), and a local store (SQLite or DuckDB).
- A local dashboard: a static HTML report, or a small server bound to `127.0.0.1`, in the Workshop look, with charts that follow good dataviz practice (one axis, direct labels, colorblind-checked palettes, table views).
- pytest on a **synthetic Robinhood-style data generator**. It should cover multi-leg options, rolls, assignment, expiry worthless, partial fills, fees, and both manual and agent accounts. CI on GitHub Actions.

## Build in phases (each phase: tests green, screenshots checked, PR to main)
- **P0 — Setup:** repo skeleton, `.gitignore`, the synthetic data generator, CI, README, and a ROADMAP.
- **P1 — Ingest and trade reconstruction:** turn fills into round-trip trades (FIFO lots); group option legs into strategies (verticals, straddles/strangles, iron condors, covered calls, cash-secured puts); link rolls; handle assignment, exercise and expiry; attribute fees; tag accounts. This is the hard part, so test it heavily.
- **P2 — Journal analytics:**
  - **Performance metrics:** P/L, win rate, expectancy, profit factor, average win/loss, max drawdown, streaks, holding time, equity curve.
  - **Breakdowns:** by ticker, asset type, strategy, days-to-expiry bucket, time of day, weekday, position size, and account (manual vs agent).
- **P3 — Behavior detectors:**
  - **Holding losers longer than winners**, and early exits on winners.
  - **Bigger trades after a loss** ("revenge sizing").
  - **Averaging down.**
  - **Overtrading days**, and loss-chasing.
  - **Concentration risk.**
  - **Pattern-day-trader proximity.**
  - **Buying after a run-up:** needs price data.
- **P4 — Price context:** candles with my entries and exits, plus how far each trade went for and against me (to tune stops and targets). Also opening-range-breakout metrics: range width, gap, breakout time, and follow-through.
- **P5 — Learn from my trades:**
  - **What it does:** builds per-trade features and fits interpretable models (a decision tree, or gradient boosting with explanations) on what predicts a losing trade.
  - **Validation:** time-ordered, purged cross-validation, plus walk-forward testing.
  - **Output:** rules like "losses cluster in options under 7 days to expiry opened before 10:00", each with sample size and confidence. It refuses to conclude anything when the sample is too thin.
- **P6 — Strategy lab:** backtest rule variants (for example, opening-range-breakout parameters) on historical bars with walk-forward and out-of-sample checks, then hand them off to the agent for paper trading. Compare the agent's live results with its backtest.

## Working agreement
- A new session starts with P0, then asks me for the scrubbed Robinhood CSV sample and walk me through connecting the Trading MCP.
- Keep a task list, commit in small steps, open a PR per phase, and merge when tests pass. I usually ask for merges to main.
- Tell me plainly what's untested against real data.
- I'm direct and shorthand-oriented: be candid, skip fluff, and flag bad ideas.
