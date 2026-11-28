"""Synthetic Robinhood-style activity generator with hidden ground truth.

Every synthetic trade lifecycle ("scenario") produces:
  * activity events: the rows a Robinhood account-activity report would contain, and
  * a ScenarioTruth: what P1 reconstruction should recover from those rows (strategy,
    outcome, rolls, realized P/L, fees, open/closed).

Events also carry truth-only fields (order id, leg, time of day, fee, account) that the
CSV renderer drops, so tests can check reconstruction against the truth without the
parser ever seeing it.

Coverage: stock/ETF round trips (FIFO lots, fractional shares, partial fills, day
trades), dividends, long options (closed / expired worthless / exercised), verticals,
iron condors, straddles, strangles, covered calls and cash-secured puts (expired or
assigned), rolled short puts, fees, transfers, and manual / agentic / retirement
accounts. Some scenarios are left open at the end of the window on purpose.

Everything is seeded: the same GeneratorConfig always gives byte-identical output.
"""

from __future__ import annotations

import random
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, time
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from enum import StrEnum

from tradebuddy.models import (
    OPTION_MULTIPLIER,
    SELL_CODES,
    TRADE_CODES,
    AccountKind,
    AssetType,
    OptionContract,
    OptionRight,
    TransCode,
    cents,
)
from tradebuddy.synth.calendar import next_trading_day, trading_days
from tradebuddy.synth.fees import FeeSchedule
from tradebuddy.synth.pricing import gbm_path, premium

# Trading days kept after the window so lifecycles that start late have prices.
_BUFFER_DAYS = 130
_SESSION_MINUTES = 390  # 9:30 -> 16:00


class ScenarioKind(StrEnum):
    STOCK_ROUND_TRIP = "stock_round_trip"
    ETF_DIVIDEND_HOLD = "etf_dividend_hold"
    LONG_OPTION_CLOSED = "long_option_closed"
    LONG_OPTION_EXPIRED = "long_option_expired"
    LONG_CALL_EXERCISED = "long_call_exercised"
    VERTICAL_CLOSED = "vertical_closed"
    VERTICAL_EXPIRED = "vertical_expired"
    IRON_CONDOR_CLOSED = "iron_condor_closed"
    IRON_CONDOR_EXPIRED = "iron_condor_expired"
    STRADDLE = "straddle"
    STRANGLE = "strangle"
    COVERED_CALL_EXPIRED = "covered_call_expired"
    COVERED_CALL_ASSIGNED = "covered_call_assigned"
    CSP_EXPIRED = "csp_expired"
    CSP_ASSIGNED = "csp_assigned"
    ROLLED_SHORT_PUT = "rolled_short_put"
    CASH_ACTIVITY = "cash_activity"


@dataclass(frozen=True)
class Security:
    ticker: str
    name: str
    asset_type: AssetType
    start_price: float
    vol: float
    daily_expiry: bool = False  # SPY/QQQ/IWM-style daily expirations (0DTE)
    quarterly_dividend: Decimal | None = None

    @property
    def cusip(self) -> str:
        # Clearly fake, stable identifier. Real CUSIPs are not used anywhere.
        return ("SYN" + "".join(f"{ord(c) % 10}" for c in self.ticker) + "000000")[:9]

    def description(self) -> str:
        # Robinhood puts the name and CUSIP on two lines inside one quoted cell.
        return f"{self.name}\nCUSIP: {self.cusip}"


UNIVERSE: tuple[Security, ...] = (
    Security("SPY", "SPDR S&P 500 ETF", AssetType.ETF, 590, 0.16, True, Decimal("1.75")),
    Security("QQQ", "Invesco QQQ", AssetType.ETF, 510, 0.21, True, Decimal("0.70")),
    Security("IWM", "iShares Russell 2000 ETF", AssetType.ETF, 225, 0.24, True, Decimal("0.75")),
    Security("SCHD", "Schwab US Dividend Equity ETF", AssetType.ETF, 28, 0.14, False, Decimal("0.25")),
    Security("VTI", "Vanguard Total Stock Market ETF", AssetType.ETF, 295, 0.16, False, Decimal("0.95")),
    Security("XLF", "Financial Select Sector SPDR", AssetType.ETF, 48, 0.19, False, Decimal("0.18")),
    Security("AAPL", "Apple", AssetType.STOCK, 235, 0.26),
    Security("MSFT", "Microsoft", AssetType.STOCK, 420, 0.24),
    Security("NVDA", "NVIDIA", AssetType.STOCK, 135, 0.48),
    Security("AMD", "Advanced Micro Devices", AssetType.STOCK, 125, 0.45),
    Security("TSLA", "Tesla", AssetType.STOCK, 400, 0.60),
    Security("AMZN", "Amazon", AssetType.STOCK, 220, 0.30),
    Security("META", "Meta Platforms", AssetType.STOCK, 600, 0.34),
    Security("PLTR", "Palantir", AssetType.STOCK, 75, 0.65),
    Security("SOFI", "SoFi Technologies", AssetType.STOCK, 15, 0.55),
    Security("F", "Ford Motor", AssetType.STOCK, 10.5, 0.32),
)
_BY_TICKER = {s.ticker: s for s in UNIVERSE}

_AGENT_TICKERS = ("SPY", "QQQ", "IWM", "NVDA", "AAPL", "TSLA", "AMD", "META")
_RETIREMENT_TICKERS = ("SPY", "VTI", "SCHD", "XLF", "AAPL", "MSFT", "F", "SOFI")

# Which scenario kinds each account trades.
ACCOUNT_KINDS: dict[AccountKind, tuple[ScenarioKind, ...]] = {
    AccountKind.MANUAL: tuple(k for k in ScenarioKind if k is not ScenarioKind.CASH_ACTIVITY),
    AccountKind.AGENTIC: (
        ScenarioKind.STOCK_ROUND_TRIP,
        ScenarioKind.LONG_OPTION_CLOSED,
        ScenarioKind.LONG_OPTION_EXPIRED,
        ScenarioKind.VERTICAL_CLOSED,
        ScenarioKind.VERTICAL_EXPIRED,
    ),
    AccountKind.RETIREMENT: (
        ScenarioKind.STOCK_ROUND_TRIP,
        ScenarioKind.ETF_DIVIDEND_HOLD,
        ScenarioKind.COVERED_CALL_EXPIRED,
        ScenarioKind.COVERED_CALL_ASSIGNED,
        ScenarioKind.CSP_EXPIRED,
        ScenarioKind.CSP_ASSIGNED,
    ),
}


@dataclass(frozen=True)
class GeneratorConfig:
    seed: int = 7
    start: date = date(2025, 1, 6)
    trading_days: int = 120
    extra_manual: int = 24  # random scenarios on top of one of each kind
    agent_intraday: int = 30  # opening-range-style same-day stock trades
    extra_agent: int = 8
    extra_retirement: int = 6
    partial_fill_rate: float = 0.35
    fees: FeeSchedule = field(default_factory=FeeSchedule)


@dataclass
class ActivityEvent:
    # --- columns that appear in the Robinhood CSV ---
    activity_date: date
    process_date: date
    settle_date: date
    instrument: str
    description: str
    code: TransCode
    quantity: Decimal | None
    price: Decimal | None
    amount: Decimal | None
    # Robinhood shows some expiration quantities with an 'S' suffix (e.g. "2S").
    quantity_suffix: str = ""
    # --- ground truth only: never rendered to CSV ---
    account: AccountKind = AccountKind.MANUAL
    scenario_id: str = ""
    order_id: str | None = None
    leg: str | None = None
    time: time | None = None
    fee: Decimal = Decimal("0.00")
    asset_type: AssetType | None = None
    contract: OptionContract | None = None
    seq: int = 0

    @property
    def is_trade(self) -> bool:
        return self.code in TRADE_CODES


@dataclass
class ScenarioTruth:
    scenario_id: str
    account: AccountKind
    kind: ScenarioKind
    strategy: str  # label P1 strategy grouping should produce
    underlying: str
    status: str  # "closed" | "open" (still open at the end of the window)
    outcome: str  # closed | expired | assigned | exercised | rolled | cash
    opened: date
    last_activity: date
    realized_pnl: Decimal | None  # net of fees; None while open
    fees: Decimal
    dividends: Decimal
    order_ids: list[str]
    rolls: list[dict] = field(default_factory=list)
    dte_at_open: int | None = None
    details: dict = field(default_factory=dict)


@dataclass
class SyntheticDataset:
    config: GeneratorConfig
    window_start: date
    window_end: date
    events: list[ActivityEvent]
    scenarios: list[ScenarioTruth]
    closes: dict[str, dict[date, float]]  # synthetic daily closes, for tests and P4 fixtures

    def events_for(self, account: AccountKind) -> list[ActivityEvent]:
        return [e for e in self.events if e.account is account]

    def scenario(self, scenario_id: str) -> ScenarioTruth:
        return next(s for s in self.scenarios if s.scenario_id == scenario_id)


# --------------------------------------------------------------------------------------
# Draft: one scenario being built. Uses local order keys and day indexes until accepted.
# --------------------------------------------------------------------------------------


@dataclass
class _DraftEvent:
    idx: int
    minute: int
    event: ActivityEvent
    order_key: str | None


class _Draft:
    def __init__(self, gen: _Generator, account: AccountKind, kind: ScenarioKind, sec: Security):
        self.g = gen
        self.account = account
        self.kind = kind
        self.sec = sec
        self.items: list[_DraftEvent] = []
        self.strategy = ""
        self.outcome = "closed"
        self.details: dict = {}
        self.rolls: list[dict] = []  # with order_key until accepted
        self.dte_at_open: int | None = None
        self._orders = 0
        self.opts: dict = {}  # per-scenario overrides, e.g. {'fractional': True}

    # ---- helpers ----
    def new_order(self) -> str:
        self._orders += 1
        return f"o{self._orders}"

    def span(self) -> tuple[int, int]:
        idxs = [i.idx for i in self.items]
        return min(idxs), max(idxs)

    def _add(self, idx: int, minute: int, ev: ActivityEvent, order_key: str | None) -> None:
        ev.account = self.account
        self.items.append(_DraftEvent(idx, minute, ev, order_key))

    def _split(self, qty: Decimal, partial: bool) -> list[Decimal]:
        if not partial or qty < 2 or qty != qty.to_integral_value():
            return [qty]
        n = int(qty)
        k = self.g.rng.randint(2, min(3, n))
        cuts = sorted(self.g.rng.sample(range(1, n), k - 1))
        bounds = [0, *cuts, n]
        return [Decimal(bounds[i + 1] - bounds[i]) for i in range(k)]

    def _partial(self) -> bool:
        return self.g.rng.random() < self.g.cfg.partial_fill_rate

    # ---- stock rows ----
    def stock(
        self,
        idx: int,
        minute: int,
        code: TransCode,
        qty: Decimal,
        price: Decimal | None = None,
        *,
        order_key: str | None = None,
        leg: str = "shares",
        partial: bool | None = None,
    ) -> str:
        order_key = order_key or self.new_order()
        partial = self._partial() if partial is None else partial
        base = price if price is not None else cents(self.g.spot(self.sec, idx, minute))
        for i, part in enumerate(self._split(qty, partial)):
            # Later partial fills of a market order can print a cent or two away.
            px = (
                base
                if (i == 0 or price is not None)
                else max(Decimal("0.01"), base + Decimal(self.g.rng.choice((-2, -1, 1, 2))) / 100)
            )
            m = min(minute + i, _SESSION_MINUTES - 1) if minute >= 0 else minute
            self._add(idx, m, self.g.trade_event(self.sec, None, code, idx, part, px), order_key)
        return order_key

    # ---- option rows ----
    def option_order(
        self,
        idx: int,
        minute: int,
        legs: list[tuple[TransCode, OptionContract, str]],
        qty: int,
        *,
        partial: bool | None = None,
    ) -> str:
        """One (possibly multi-leg) option order. Partial fills split all legs equally."""
        order_key = self.new_order()
        partial = self._partial() if partial is None else partial
        prices = [self.g.option_price(self.sec, c, idx, minute) for _, c, _ in legs]
        for i, part in enumerate(self._split(Decimal(qty), partial)):
            m = min(minute + i, _SESSION_MINUTES - 1)
            for (code, contract, leg), px in zip(legs, prices, strict=True):
                ev = self.g.trade_event(self.sec, contract, code, idx, part, px)
                ev.leg = leg
                self._add(idx, m, ev, order_key)
        return order_key

    def option_event(
        self, idx: int, minute: int, code: TransCode, contract: OptionContract, qty: int, leg: str
    ) -> None:
        d = self.g.days[idx]
        desc = contract.description()
        if code is TransCode.OEXP:
            desc = f"Option Expiration for {desc}"
        ev = ActivityEvent(
            activity_date=d,
            process_date=next_trading_day(d) if code is TransCode.OEXP else d,
            settle_date=next_trading_day(d) if code is TransCode.OEXP else d,
            instrument=contract.underlying,
            description=desc,
            code=code,
            quantity=Decimal(qty),
            price=None,
            amount=None,
            quantity_suffix="S" if code is TransCode.OEXP else "",
            leg=leg,
            asset_type=AssetType.OPTION,
            contract=contract,
        )
        self._add(idx, minute, ev, None)

    def cash_event(
        self,
        idx: int,
        code: TransCode,
        desc: str,
        amount: Decimal,
        instrument: str = "",
        qty: Decimal | None = None,
    ) -> None:
        d = self.g.days[idx]
        ev = ActivityEvent(
            activity_date=d,
            process_date=d,
            settle_date=d,
            instrument=instrument,
            description=desc,
            code=code,
            quantity=qty,
            price=None,
            amount=cents(amount),
        )
        self._add(idx, -120, ev, None)


# --------------------------------------------------------------------------------------
# Generator
# --------------------------------------------------------------------------------------


class _Generator:
    def __init__(self, cfg: GeneratorConfig):
        self.cfg = cfg
        self.rng = random.Random(cfg.seed)
        self.days = trading_days(cfg.start, cfg.trading_days + _BUFFER_DAYS)
        self.n = cfg.trading_days
        price_rng = random.Random(f"tradebuddy-prices-{cfg.seed}")
        self.paths = {s.ticker: gbm_path(price_rng, s.start_price, s.vol, len(self.days)) for s in UNIVERSE}
        self.locks: dict[tuple[AccountKind, str], list[tuple[int, int]]] = defaultdict(list)
        self.accepted: list[tuple[_Draft, str]] = []
        self._scenario_n: dict[AccountKind, int] = defaultdict(int)
        self._order_n = 0

    # ---- market ----
    def close(self, sec: Security, idx: int) -> float:
        return self.paths[sec.ticker][idx]

    def spot(self, sec: Security, idx: int, minute: int) -> float:
        """Linear intraday path from the prior close to today's close."""
        path = self.paths[sec.ticker]
        prev = path[idx - 1] if idx > 0 else path[0]
        frac = min(max(minute, 0), _SESSION_MINUTES) / _SESSION_MINUTES
        return prev + (path[idx] - prev) * frac

    def option_price(self, sec: Security, c: OptionContract, idx: int, minute: int) -> Decimal:
        day = self.days[idx]
        days_left = (c.expiry - day).days + (_SESSION_MINUTES - max(minute, 0)) / 1440
        return premium(self.spot(sec, idx, minute), c.strike, max(days_left, 0) / 365, sec.vol, c.right)

    def expiry_idx(self, sec: Security, idx: int, dte: int, fridays_only: bool = False) -> int:
        """Index of the first valid expiration at least `dte` calendar days out."""
        target = self.days[idx].toordinal() + dte
        j = idx
        while self.days[j].toordinal() < target or (
            (fridays_only or not sec.daily_expiry) and self.days[j].weekday() != 4
        ):
            j += 1
        return j

    @staticmethod
    def strike_inc(sec: Security, spot: float) -> Decimal:
        if sec.daily_expiry:
            return Decimal(1)
        if spot < 25:
            return Decimal("0.5")
        if spot < 150:
            return Decimal(1)
        return Decimal(5)

    def strike(self, sec: Security, target: float, mode: str = "near") -> Decimal:
        inc = self.strike_inc(sec, target)
        x = Decimal(str(target)) / inc
        rounding = {"up": ROUND_CEILING, "down": ROUND_FLOOR}.get(mode)
        q = x.quantize(Decimal(1), rounding=rounding) if rounding else x.quantize(Decimal(1))
        return max(inc, q * inc).quantize(Decimal("0.01"))

    def contract(self, sec: Security, exp_idx: int, right: OptionRight, strike: Decimal) -> OptionContract:
        return OptionContract(sec.ticker, self.days[exp_idx], right, strike)

    # ---- rows ----
    def trade_event(
        self,
        sec: Security,
        contract: OptionContract | None,
        code: TransCode,
        idx: int,
        qty: Decimal,
        price: Decimal,
    ) -> ActivityEvent:
        d = self.days[idx]
        is_sell = code in SELL_CODES
        if contract is None:
            notional = cents(qty * price)
            fee = self.cfg.fees.stock(is_sell, qty, notional)
            desc, asset = sec.description(), sec.asset_type
        else:
            notional = cents(qty * price * OPTION_MULTIPLIER)
            fee = self.cfg.fees.option(is_sell, qty, notional)
            desc, asset = contract.description(), AssetType.OPTION
        amount = notional - fee if is_sell else -(notional + fee)
        return ActivityEvent(
            activity_date=d,
            process_date=d,
            settle_date=next_trading_day(d),
            instrument=sec.ticker,
            description=desc,
            code=code,
            quantity=qty,
            price=price,
            amount=amount,
            fee=fee,
            asset_type=asset,
            contract=contract,
        )

    # ---- scheduling ----
    def _conflicts(self, account: AccountKind, ticker: str, span: tuple[int, int]) -> bool:
        a, b = span
        return any(not (b < x or a > y) for x, y in self.locks[(account, ticker)])

    def schedule(
        self,
        account: AccountKind,
        kind: ScenarioKind,
        *,
        start_range: tuple[int, int] | None = None,
        must_close: bool = False,
        must_stay_open: bool = False,
        agent_intraday: bool = False,
        opts: dict | None = None,
    ) -> bool:
        builder = _BUILDERS[kind]
        pool = self._pool(account, kind)
        lo, hi = start_range or (1, self.n - 1)
        for _ in range(80):
            sec = _BY_TICKER[self.rng.choice(pool)]
            start = self.rng.randint(lo, hi)
            draft = _Draft(self, account, kind, sec)
            draft.opts = dict(opts or {})
            if not builder(draft, start, agent_intraday):
                continue
            span = draft.span()
            if must_close and span[1] >= self.n:
                continue
            if must_stay_open and span[1] < self.n:
                continue
            if self._conflicts(account, sec.ticker, span):
                continue
            self.locks[(account, sec.ticker)].append(span)
            self._scenario_n[account] += 1
            sid = f"{account.value}-{self._scenario_n[account]:03d}-{kind.value}"
            self.accepted.append((draft, sid))
            return True
        return False

    def _pool(self, account: AccountKind, kind: ScenarioKind) -> tuple[str, ...]:
        if account is AccountKind.AGENTIC:
            pool = _AGENT_TICKERS
        elif account is AccountKind.RETIREMENT:
            pool = _RETIREMENT_TICKERS
        else:
            pool = tuple(s.ticker for s in UNIVERSE)
        if kind is ScenarioKind.ETF_DIVIDEND_HOLD:
            pool = tuple(t for t in pool if _BY_TICKER[t].quarterly_dividend)
        if kind in (ScenarioKind.IRON_CONDOR_CLOSED, ScenarioKind.IRON_CONDOR_EXPIRED):
            pool = tuple(t for t in pool if _BY_TICKER[t].start_price > 50)
        return pool

    def cash_activity(self, account: AccountKind) -> None:
        sec = _BY_TICKER["SPY"]  # placeholder; cash rows have no instrument
        draft = _Draft(self, account, ScenarioKind.CASH_ACTIVITY, sec)
        deposit = {AccountKind.MANUAL: 25000, AccountKind.AGENTIC: 5000, AccountKind.RETIREMENT: 7000}
        draft.cash_event(0, TransCode.ACH, "ACH Deposit", Decimal(deposit[account]))
        month = None
        for i in range(1, self.n):
            d = self.days[i]
            if d.month == month:
                continue
            month = d.month
            if account is AccountKind.MANUAL:
                draft.cash_event(i, TransCode.GOLD, "Gold Subscription Fee", Decimal("-5.00"))
                draft.cash_event(i, TransCode.ACH, "ACH Deposit", Decimal(1000))
            draft.cash_event(
                i, TransCode.INT, "Interest Payment", Decimal(str(round(self.rng.uniform(2, 40), 2)))
            )
        draft.strategy, draft.outcome = "cash", "cash"
        self._scenario_n[account] += 1
        self.accepted.append((draft, f"{account.value}-{self._scenario_n[account]:03d}-cash_activity"))

    # ---- assembly ----
    def finish(self) -> SyntheticDataset:
        events: list[ActivityEvent] = []
        scenarios: list[ScenarioTruth] = []
        ordered: list[tuple[int, int, int, int, ActivityEvent]] = []
        for s_ord, (draft, sid) in enumerate(self.accepted):
            order_map: dict[str, str] = {}
            for it in draft.items:
                if it.order_key and it.order_key not in order_map:
                    self._order_n += 1
                    order_map[it.order_key] = f"ord-{self._order_n:05d}"
            kept = [it for it in draft.items if it.idx < self.n]
            for it in draft.items:
                ev = it.event
                ev.scenario_id = sid
                ev.order_id = order_map.get(it.order_key) if it.order_key else None
                h, m = divmod(9 * 60 + 30 + it.minute, 60)
                ev.time = time(h, m)
            for n_item, it in enumerate(kept):
                ordered.append((it.idx, it.minute, s_ord, n_item, it.event))
            scenarios.append(self._truth(draft, sid, kept, order_map))
        ordered.sort(key=lambda t: t[:4])
        for seq, (*_, ev) in enumerate(ordered):
            ev.seq = seq
            events.append(ev)
        closes = {
            t: {self.days[i]: round(p, 4) for i, p in enumerate(path)} for t, path in self.paths.items()
        }
        return SyntheticDataset(self.cfg, self.days[0], self.days[self.n - 1], events, scenarios, closes)

    def _truth(
        self, draft: _Draft, sid: str, kept: list[_DraftEvent], order_map: dict[str, str]
    ) -> ScenarioTruth:
        evs = [k.event for k in kept]
        closed = len(kept) == len(draft.items)
        is_cash = draft.kind is ScenarioKind.CASH_ACTIVITY
        trade_cash = sum((e.amount for e in evs if e.is_trade), Decimal("0.00"))
        rolls = [
            {
                "date": r["date"].isoformat(),
                "order_id": order_map[r["order_key"]],
                "closed": r["closed"].description(),
                "opened": r["opened"].description(),
            }
            for r in draft.rolls
            if r["idx"] < self.n
        ]
        return ScenarioTruth(
            scenario_id=sid,
            account=draft.account,
            kind=draft.kind,
            strategy=draft.strategy,
            underlying="" if is_cash else draft.sec.ticker,
            status="closed" if closed else "open",
            outcome=draft.outcome,
            opened=min(e.activity_date for e in evs),
            last_activity=max(e.activity_date for e in evs),
            realized_pnl=None if (is_cash or not closed) else trade_cash,
            fees=sum((e.fee for e in evs), Decimal("0.00")),
            dividends=sum((e.amount for e in evs if e.code is TransCode.CDIV), Decimal("0.00")),
            order_ids=sorted({e.order_id for e in evs if e.order_id}),
            rolls=rolls,
            dte_at_open=draft.dte_at_open,
            details=draft.details,
        )


# --------------------------------------------------------------------------------------
# Scenario builders. Each returns False when the random draw doesn't fit (retry).
# Outcomes are forced against the known synthetic path: an "expired" option really is
# OTM at its expiry close, an "assigned" one really is ITM.
# --------------------------------------------------------------------------------------

_DTE_CHOICES = (0, 1, 3, 7, 14, 30, 45)
_MARGIN = 0.015  # how far OTM/ITM at expiry a forced outcome must be


def _minute(d: _Draft, early: bool = False) -> int:
    return d.g.rng.randint(15, 75) if early else d.g.rng.randint(5, 370)


def _dte(d: _Draft) -> int:
    choices = _DTE_CHOICES if d.sec.daily_expiry else _DTE_CHOICES[2:]
    return d.g.rng.choice(choices)


def _stock_qty(d: _Draft, agent: bool) -> Decimal:
    rng = d.g.rng
    if d.opts.get("fractional") or (not agent and d.account is AccountKind.MANUAL and rng.random() < 0.15):
        return Decimal(str(round(rng.uniform(0.25, 6), 6)))  # fractional / dollar-based buy
    budget = rng.choice((500, 1000, 2500, 5000, 10000))
    return Decimal(max(1, int(budget / d.g.close(d.sec, 0))))


def b_stock_round_trip(d: _Draft, start: int, agent: bool) -> bool:
    rng = d.g.rng
    d.strategy = "long_stock" if d.sec.asset_type is AssetType.STOCK else "long_etf"
    if agent:
        # Opening-range breakout style: enter after the first 15-60 min, out same day.
        qty = _stock_qty(d, True)
        m_in = rng.randint(15, 60)
        d.stock(start, m_in, TransCode.BUY, qty)
        d.stock(start, rng.randint(m_in + 10, 385), TransCode.SELL, qty)
        d.details = {"lots": 1, "day_trade": True, "style": "orb"}
        return True
    n_lots = rng.choice((1, 1, 2, 3))
    day_trade = n_lots == 1 and rng.random() < 0.25
    idx, total = start, Decimal(0)
    first_buy_min = minute = _minute(d)
    for _ in range(n_lots):
        q = _stock_qty(d, False)
        d.stock(idx, minute, TransCode.BUY, q)
        total += q
        idx += rng.randint(1, 3)
        minute = _minute(d)
    if day_trade:
        exit_idx, exit_min = start, rng.randint(min(first_buy_min + 5, 380), 385)
    else:
        exit_idx, exit_min = idx + rng.randint(0, 20), _minute(d)
    if total >= 4 and total == total.to_integral_value() and rng.random() < 0.4:
        first = Decimal(int(total) // 2)
        d.stock(exit_idx, exit_min, TransCode.SELL, first)
        d.stock(exit_idx + rng.randint(1, 5), _minute(d), TransCode.SELL, total - first)
    else:
        d.stock(exit_idx, exit_min, TransCode.SELL, total)
    d.details = {"lots": n_lots, "day_trade": day_trade, "fractional": total != total.to_integral_value()}
    return True


def b_etf_dividend_hold(d: _Draft, start: int, agent: bool) -> bool:
    rng = d.g.rng
    qty = Decimal(rng.randint(10, 200))
    hold = rng.randint(20, 45)
    d.stock(start, _minute(d), TransCode.BUY, qty)
    div_idx = start + hold // 2
    rate = d.sec.quarterly_dividend
    pay = d.g.days[div_idx]
    rec = d.g.days[div_idx - 5]
    d.cash_event(
        div_idx,
        TransCode.CDIV,
        f"Cash Div: R/D {rec.isoformat()} P/D {pay.isoformat()} - {qty} shares at {rate}",
        qty * rate,
        instrument=d.sec.ticker,
    )
    d.stock(start + hold, _minute(d), TransCode.SELL, qty)
    d.strategy = "long_etf" if d.sec.asset_type is AssetType.ETF else "long_stock"
    d.details = {"dividend_per_share": str(rate)}
    return True


def _long_option(d: _Draft, start: int, agent: bool, outcome: str) -> bool:
    g, rng = d.g, d.g.rng
    right = OptionRight.CALL if outcome == "exercised" else rng.choice(list(OptionRight))
    dte = _dte(d) if outcome != "exercised" else rng.choice((7, 14, 30))
    exp = g.expiry_idx(d.sec, start, dte)
    m_open = _minute(d, early=agent)
    if outcome == "closed" and exp == start and m_open > 300:
        m_open = rng.randint(15, 200)
    spot = g.spot(d.sec, start, m_open)
    s_exp = g.close(d.sec, exp)
    if outcome == "closed":
        k = g.strike(d.sec, spot * rng.uniform(0.97, 1.03))
    elif outcome == "expired":  # OTM at expiry
        k = (
            g.strike(d.sec, max(spot * 1.01, s_exp * (1 + _MARGIN)), "up")
            if right is OptionRight.CALL
            else g.strike(d.sec, min(spot * 0.99, s_exp * (1 - _MARGIN)), "down")
        )
    else:  # exercised: ITM call at expiry
        k = g.strike(d.sec, min(spot * 1.02, s_exp * (1 - 2 * _MARGIN)), "down")
    c = g.contract(d.sec, exp, right, k)
    qty = rng.randint(1, 5 if agent else 10)
    leg = f"long_{right.value}"
    d.option_order(start, m_open, [(TransCode.BTO, c, leg)], qty)
    d.dte_at_open = (c.expiry - g.days[start]).days
    d.strategy = leg
    d.outcome = outcome
    d.details = {"right": right.value}
    if outcome == "closed":
        c_idx = rng.randint(start, exp)
        c_min = rng.randint(m_open + 5, 385) if c_idx == start else _minute(d)
        if c_idx == exp:
            c_min = min(c_min, 380)
        d.option_order(c_idx, c_min, [(TransCode.STC, c, leg)], qty)
    elif outcome == "expired":
        d.option_event(exp, _SESSION_MINUTES, TransCode.OEXP, c, qty, leg)
    else:
        if c.intrinsic(s_exp) <= 0:
            return False
        nxt = exp + 1
        d.option_event(nxt, -60, TransCode.OEXCS, c, qty, leg)
        d.stock(
            nxt,
            -59,
            TransCode.BUY,
            Decimal(qty * OPTION_MULTIPLIER),
            c.strike,
            leg="exercise_shares",
            partial=False,
        )
        d.stock(nxt + rng.randint(0, 5), _minute(d), TransCode.SELL, Decimal(qty * OPTION_MULTIPLIER))
    return True


def _vertical(d: _Draft, start: int, agent: bool, outcome: str) -> bool:
    g, rng = d.g, d.g.rng
    right = rng.choice(list(OptionRight))
    direction = rng.choice(("debit", "credit"))
    exp = g.expiry_idx(d.sec, start, _dte(d))
    m_open = _minute(d, early=agent)
    if exp == start:
        m_open = min(m_open, 250)
    spot, s_exp = g.spot(d.sec, start, m_open), g.close(d.sec, exp)
    inc = g.strike_inc(d.sec, spot)
    width = inc * rng.choice((1, 2, 5))
    if outcome == "expired":
        lo = (
            g.strike(d.sec, max(spot * 1.005, s_exp * (1 + _MARGIN)), "up")
            if right is OptionRight.CALL
            else g.strike(d.sec, min(spot * 0.995, s_exp * (1 - _MARGIN)), "down") - width
        )
    else:
        lo = g.strike(d.sec, spot * rng.uniform(0.97, 1.03))
    hi = lo + width
    if lo <= 0:
        return False
    c_lo, c_hi = g.contract(d.sec, exp, right, lo), g.contract(d.sec, exp, right, hi)
    # Debit call / credit put buy the lower strike; credit call / debit put sell it.
    long_low = (right is OptionRight.CALL) == (direction == "debit")
    long_c, short_c = (c_lo, c_hi) if long_low else (c_hi, c_lo)
    r = right.value
    qty = rng.randint(1, 5 if agent else 10)
    d.option_order(
        start, m_open, [(TransCode.BTO, long_c, f"long_{r}"), (TransCode.STO, short_c, f"short_{r}")], qty
    )
    d.dte_at_open = (c_lo.expiry - g.days[start]).days
    d.strategy, d.outcome = "vertical", outcome
    d.details = {"right": r, "direction": direction, "width": str(width)}
    if outcome == "closed":
        c_idx = rng.randint(start, exp)
        c_min = rng.randint(m_open + 5, 385) if c_idx == start else _minute(d)
        if c_idx == exp:
            c_min = min(c_min, 380)
        d.option_order(
            c_idx, c_min, [(TransCode.STC, long_c, f"long_{r}"), (TransCode.BTC, short_c, f"short_{r}")], qty
        )
    else:
        d.option_event(exp, _SESSION_MINUTES, TransCode.OEXP, long_c, qty, f"long_{r}")
        d.option_event(exp, _SESSION_MINUTES, TransCode.OEXP, short_c, qty, f"short_{r}")
    return True


def _iron_condor(d: _Draft, start: int, agent: bool, outcome: str) -> bool:
    g, rng = d.g, d.g.rng
    exp = g.expiry_idx(d.sec, start, rng.choice((7, 14, 30, 45)))
    m_open = _minute(d)
    spot, s_exp = g.spot(d.sec, start, m_open), g.close(d.sec, exp)
    inc = g.strike_inc(d.sec, spot)
    width = inc * rng.choice((1, 2, 5))
    a = rng.uniform(0.03, 0.07)
    if outcome == "expired":
        ps = g.strike(d.sec, min(spot * (1 - a), s_exp * (1 - _MARGIN)), "down")
        cs = g.strike(d.sec, max(spot * (1 + a), s_exp * (1 + _MARGIN)), "up")
    else:
        ps = g.strike(d.sec, spot * (1 - a), "down")
        cs = g.strike(d.sec, spot * (1 + a), "up")
    pl, cl = ps - width, cs + width
    if pl <= 0:
        return False
    P, C = OptionRight.PUT, OptionRight.CALL
    legs = [
        (g.contract(d.sec, exp, P, pl), "long_put"),
        (g.contract(d.sec, exp, P, ps), "short_put"),
        (g.contract(d.sec, exp, C, cs), "short_call"),
        (g.contract(d.sec, exp, C, cl), "long_call"),
    ]
    qty = rng.randint(1, 5)
    open_code = {
        "long_put": TransCode.BTO,
        "short_put": TransCode.STO,
        "short_call": TransCode.STO,
        "long_call": TransCode.BTO,
    }
    close_code = {TransCode.BTO: TransCode.STC, TransCode.STO: TransCode.BTC}
    d.option_order(start, m_open, [(open_code[leg], c, leg) for c, leg in legs], qty)
    d.dte_at_open = (legs[0][0].expiry - g.days[start]).days
    d.strategy, d.outcome = "iron_condor", outcome
    d.details = {"width": str(width)}
    if outcome == "closed":
        c_idx = rng.randint(start + 1, exp) if exp > start else start
        c_min = min(_minute(d), 380)
        d.option_order(c_idx, c_min, [(close_code[open_code[leg]], c, leg) for c, leg in legs], qty)
    else:
        for c, leg in legs:
            d.option_event(exp, _SESSION_MINUTES, TransCode.OEXP, c, qty, leg)
    return True


def _long_vol(d: _Draft, start: int, agent: bool, strangle: bool) -> bool:
    g, rng = d.g, d.g.rng
    exp = g.expiry_idx(d.sec, start, rng.choice((7, 14, 30)))
    m_open = _minute(d)
    spot = g.spot(d.sec, start, m_open)
    if strangle:
        kc = g.strike(d.sec, spot * rng.uniform(1.02, 1.06), "up")
        kp = g.strike(d.sec, spot * rng.uniform(0.94, 0.98), "down")
    else:
        kc = kp = g.strike(d.sec, spot)
    call = g.contract(d.sec, exp, OptionRight.CALL, kc)
    put = g.contract(d.sec, exp, OptionRight.PUT, kp)
    qty = rng.randint(1, 5)
    d.option_order(start, m_open, [(TransCode.BTO, call, "long_call"), (TransCode.BTO, put, "long_put")], qty)
    c_idx = rng.randint(start + 1, max(start + 1, exp - 1))
    d.option_order(
        c_idx, _minute(d), [(TransCode.STC, call, "long_call"), (TransCode.STC, put, "long_put")], qty
    )
    d.dte_at_open = (call.expiry - g.days[start]).days
    d.strategy = "strangle" if strangle else "straddle"
    d.details = {"side": "long"}
    return True


def _covered_call(d: _Draft, start: int, agent: bool, outcome: str) -> bool:
    g, rng = d.g, d.g.rng
    n = rng.randint(1, 3)
    shares = Decimal(n * OPTION_MULTIPLIER)
    m_buy = _minute(d)
    d.stock(start, m_buy, TransCode.BUY, shares)
    exp = g.expiry_idx(d.sec, start, rng.choice((7, 14, 30, 45)), fridays_only=True)
    spot, s_exp = g.spot(d.sec, start, m_buy), g.close(d.sec, exp)
    if outcome == "expired":
        k = g.strike(d.sec, max(spot * 1.02, s_exp * (1 + _MARGIN)), "up")
    else:
        k = g.strike(d.sec, min(spot * 1.03, s_exp * (1 - _MARGIN)), "down")
        if k >= Decimal(str(s_exp)):
            return False
    c = g.contract(d.sec, exp, OptionRight.CALL, k)
    d.option_order(start, min(m_buy + 3, 385), [(TransCode.STO, c, "short_call")], n)
    d.dte_at_open = (c.expiry - g.days[start]).days
    d.strategy, d.outcome = "covered_call", outcome
    if outcome == "expired":
        d.option_event(exp, _SESSION_MINUTES, TransCode.OEXP, c, n, "short_call")
        d.stock(exp + rng.randint(1, 5), _minute(d), TransCode.SELL, shares)
    else:
        d.option_event(exp + 1, -60, TransCode.OASGN, c, n, "short_call")
        d.stock(exp + 1, -59, TransCode.SELL, shares, c.strike, leg="assigned_shares", partial=False)
    return True


def _csp(d: _Draft, start: int, agent: bool, outcome: str) -> bool:
    g, rng = d.g, d.g.rng
    n = rng.randint(1, 3)
    exp = g.expiry_idx(d.sec, start, rng.choice((7, 14, 30, 45)), fridays_only=True)
    m_open = _minute(d)
    spot, s_exp = g.spot(d.sec, start, m_open), g.close(d.sec, exp)
    if outcome == "expired":
        k = g.strike(d.sec, min(spot * 0.98, s_exp * (1 - _MARGIN)), "down")
    else:
        k = g.strike(d.sec, max(spot * 0.97, s_exp * (1 + _MARGIN)), "up")
        if k <= Decimal(str(s_exp)):
            return False
    c = g.contract(d.sec, exp, OptionRight.PUT, k)
    d.option_order(start, m_open, [(TransCode.STO, c, "short_put")], n)
    d.dte_at_open = (c.expiry - g.days[start]).days
    d.strategy, d.outcome = "cash_secured_put", outcome
    if outcome == "expired":
        d.option_event(exp, _SESSION_MINUTES, TransCode.OEXP, c, n, "short_put")
    else:
        shares = Decimal(n * OPTION_MULTIPLIER)
        d.option_event(exp + 1, -60, TransCode.OASGN, c, n, "short_put")
        d.stock(exp + 1, -59, TransCode.BUY, shares, c.strike, leg="assigned_shares", partial=False)
        d.stock(exp + 1 + rng.randint(1, 10), _minute(d), TransCode.SELL, shares)
    return True


def b_rolled_short_put(d: _Draft, start: int, agent: bool) -> bool:
    g, rng = d.g, d.g.rng
    n = rng.randint(1, 3)
    exp = g.expiry_idx(d.sec, start, rng.choice((7, 14, 21)), fridays_only=True)
    m = _minute(d)
    k = g.strike(d.sec, g.spot(d.sec, start, m) * rng.uniform(0.95, 0.99), "down")
    cur = g.contract(d.sec, exp, OptionRight.PUT, k)
    d.option_order(start, m, [(TransCode.STO, cur, "short_put")], n)
    d.dte_at_open = (cur.expiry - g.days[start]).days
    idx = start
    for _ in range(rng.choice((1, 1, 2))):
        roll_idx = rng.randint(max(idx + 1, exp - 3), exp)
        new_exp = g.expiry_idx(d.sec, exp, rng.choice((7, 14)), fridays_only=True)
        new_k = k - g.strike_inc(d.sec, float(k)) * rng.choice((0, 0, 1, 2))
        new = g.contract(d.sec, new_exp, OptionRight.PUT, new_k)
        r_min = min(_minute(d), 380)
        key = d.option_order(
            roll_idx,
            r_min,
            [(TransCode.BTC, cur, "short_put"), (TransCode.STO, new, "short_put")],
            n,
            partial=False,
        )
        d.rolls.append(
            {"idx": roll_idx, "date": g.days[roll_idx], "order_key": key, "closed": cur, "opened": new}
        )
        cur, k, exp, idx = new, new_k, new_exp, roll_idx
    close_idx = rng.randint(idx + 1, exp)
    d.option_order(close_idx, min(_minute(d), 380), [(TransCode.BTC, cur, "short_put")], n)
    d.strategy, d.outcome = "cash_secured_put", "rolled"
    d.details = {"rolls": len(d.rolls)}
    return True


_BUILDERS: dict[ScenarioKind, Callable[[_Draft, int, bool], bool]] = {
    ScenarioKind.STOCK_ROUND_TRIP: b_stock_round_trip,
    ScenarioKind.ETF_DIVIDEND_HOLD: b_etf_dividend_hold,
    ScenarioKind.LONG_OPTION_CLOSED: lambda d, s, a: _long_option(d, s, a, "closed"),
    ScenarioKind.LONG_OPTION_EXPIRED: lambda d, s, a: _long_option(d, s, a, "expired"),
    ScenarioKind.LONG_CALL_EXERCISED: lambda d, s, a: _long_option(d, s, a, "exercised"),
    ScenarioKind.VERTICAL_CLOSED: lambda d, s, a: _vertical(d, s, a, "closed"),
    ScenarioKind.VERTICAL_EXPIRED: lambda d, s, a: _vertical(d, s, a, "expired"),
    ScenarioKind.IRON_CONDOR_CLOSED: lambda d, s, a: _iron_condor(d, s, a, "closed"),
    ScenarioKind.IRON_CONDOR_EXPIRED: lambda d, s, a: _iron_condor(d, s, a, "expired"),
    ScenarioKind.STRADDLE: lambda d, s, a: _long_vol(d, s, a, False),
    ScenarioKind.STRANGLE: lambda d, s, a: _long_vol(d, s, a, True),
    ScenarioKind.COVERED_CALL_EXPIRED: lambda d, s, a: _covered_call(d, s, a, "expired"),
    ScenarioKind.COVERED_CALL_ASSIGNED: lambda d, s, a: _covered_call(d, s, a, "assigned"),
    ScenarioKind.CSP_EXPIRED: lambda d, s, a: _csp(d, s, a, "expired"),
    ScenarioKind.CSP_ASSIGNED: lambda d, s, a: _csp(d, s, a, "assigned"),
    ScenarioKind.ROLLED_SHORT_PUT: b_rolled_short_put,
}


def generate(cfg: GeneratorConfig | None = None) -> SyntheticDataset:
    """Build a full synthetic dataset across manual, agentic and retirement accounts."""
    cfg = cfg or GeneratorConfig()
    g = _Generator(cfg)
    early = (1, int(cfg.trading_days * 0.6))
    for account in AccountKind:
        g.cash_activity(account)
        # One closed instance of every kind the account trades, so coverage never depends on luck.
        for kind in ACCOUNT_KINDS[account]:
            if not g.schedule(
                account,
                kind,
                start_range=early,
                must_close=True,
                agent_intraday=account is AccountKind.AGENTIC,
            ):
                raise RuntimeError(f"could not place {kind} for {account}; widen the window")
    for _ in range(cfg.agent_intraday):
        g.schedule(AccountKind.AGENTIC, ScenarioKind.STOCK_ROUND_TRIP, agent_intraday=True)
    extras = {
        AccountKind.MANUAL: cfg.extra_manual,
        AccountKind.AGENTIC: cfg.extra_agent,
        AccountKind.RETIREMENT: cfg.extra_retirement,
    }
    for account, count in extras.items():
        kinds = [
            k
            for k in ACCOUNT_KINDS[account]
            if k is not ScenarioKind.STOCK_ROUND_TRIP or account is not AccountKind.AGENTIC
        ]
        for _ in range(count):
            g.schedule(account, g.rng.choice(kinds), agent_intraday=account is AccountKind.AGENTIC)
    # Guarantee positions still open at the end of the window (P1 must not force-close them).
    late = (cfg.trading_days - 4, cfg.trading_days - 1)
    g.schedule(AccountKind.MANUAL, ScenarioKind.STOCK_ROUND_TRIP, start_range=late, must_stay_open=True)
    g.schedule(AccountKind.MANUAL, ScenarioKind.CSP_EXPIRED, start_range=late, must_stay_open=True)
    # Fractional (dollar-based) shares must always be present for the parser to handle.
    g.schedule(
        AccountKind.MANUAL,
        ScenarioKind.STOCK_ROUND_TRIP,
        start_range=early,
        must_close=True,
        opts={"fractional": True},
    )
    return g.finish()
