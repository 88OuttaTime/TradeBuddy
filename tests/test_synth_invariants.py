"""Accounting invariants. Ground truth is only useful if it is internally consistent."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from tradebuddy.models import (
    OPTION_MULTIPLIER,
    SELL_CODES,
    AccountKind,
    AssetType,
    OptionRight,
    TransCode,
    cents,
)
from tradebuddy.synth import GeneratorConfig, ScenarioKind, generate
from tradebuddy.synth.robinhood_csv import render_activity_csv

_SIGN = {
    TransCode.BUY: 1,
    TransCode.SELL: -1,
    TransCode.BTO: 1,
    TransCode.STC: -1,
    TransCode.STO: -1,
    TransCode.BTC: 1,
}


def _positions(events):
    """Independent position replay: stock keyed by ticker, options by contract."""
    pos: dict[object, Decimal] = defaultdict(Decimal)
    for e in sorted(events, key=lambda x: x.seq):
        key = e.contract if e.asset_type is AssetType.OPTION else e.instrument
        if e.code in _SIGN:
            pos[key] += _SIGN[e.code] * e.quantity
        elif e.code is TransCode.OEXP:
            pos[key] -= (1 if pos[key] > 0 else -1) * e.quantity
        elif e.code is TransCode.OASGN:
            assert pos[key] < 0, "assigned contract must be short"
            pos[key] += e.quantity
        elif e.code is TransCode.OEXCS:
            assert pos[key] > 0, "exercised contract must be long"
            pos[key] -= e.quantity
    return pos


def _by_scenario(ds):
    out = defaultdict(list)
    for e in ds.events:
        out[e.scenario_id].append(e)
    return out


def test_deterministic_for_same_seed():
    a, b = generate(GeneratorConfig(seed=3)), generate(GeneratorConfig(seed=3))
    for acct in AccountKind:
        assert render_activity_csv(a.events_for(acct)) == render_activity_csv(b.events_for(acct))


def test_different_seeds_differ():
    a, b = generate(GeneratorConfig(seed=3)), generate(GeneratorConfig(seed=4))
    assert render_activity_csv(a.events_for(AccountKind.MANUAL)) != render_activity_csv(
        b.events_for(AccountKind.MANUAL)
    )


def test_closed_scenarios_end_flat_and_open_ones_dont(ds_any):
    groups = _by_scenario(ds_any)
    for s in ds_any.scenarios:
        if s.kind is ScenarioKind.CASH_ACTIVITY:
            continue
        flat = all(q == 0 for q in _positions(groups[s.scenario_id]).values())
        assert flat == (s.status == "closed"), s.scenario_id


def test_no_negative_share_positions_ever(ds_any):
    """Robinhood doesn't allow shorting stock; shares never go below zero."""
    for evs in _by_scenario(ds_any).values():
        running = defaultdict(Decimal)
        for e in sorted(evs, key=lambda x: x.seq):
            if e.code in (TransCode.BUY, TransCode.SELL):
                running[e.instrument] += _SIGN[e.code] * e.quantity
                assert running[e.instrument] >= 0, e.scenario_id


def test_realized_pnl_equals_gross_minus_fees(ds_any):
    """Amounts, prices, quantities and fees all agree with each other."""
    groups = _by_scenario(ds_any)
    for s in ds_any.scenarios:
        if s.realized_pnl is None:
            continue
        gross = Decimal("0.00")
        for e in groups[s.scenario_id]:
            if not e.is_trade:
                continue
            mult = OPTION_MULTIPLIER if e.asset_type is AssetType.OPTION else 1
            notional = cents(e.quantity * e.price * mult)
            gross += notional if e.code in SELL_CODES else -notional
        assert s.realized_pnl == gross - s.fees, s.scenario_id


def test_amount_sign_and_fee_rules(ds_any):
    for e in ds_any.events:
        if not e.is_trade:
            assert e.fee == 0
            continue
        assert (e.amount > 0) == (e.code in SELL_CODES), e
        if e.asset_type is AssetType.OPTION:
            assert e.fee > 0, "options pay per-contract fees on both sides"
        elif e.code is TransCode.BUY:
            assert e.fee == 0
        else:
            assert e.fee >= Decimal("0.01"), "stock sells pay SEC/TAF"


def test_multileg_orders_share_order_and_date(ds):
    groups = _by_scenario(ds)
    for s in ds.scenarios:
        if s.strategy not in ("vertical", "iron_condor", "straddle", "strangle"):
            continue
        open_order = s.order_ids[0]
        legs = [e for e in groups[s.scenario_id] if e.order_id == open_order]
        n_legs = 4 if s.strategy == "iron_condor" else 2
        assert len({e.contract for e in legs}) == n_legs
        assert len({e.activity_date for e in legs}) == 1
        # Partial fills on a combo keep every leg at the same filled quantity.
        per_leg = defaultdict(Decimal)
        for e in legs:
            per_leg[e.contract] += e.quantity
        assert len(set(per_leg.values())) == 1


def test_vertical_structure(ds):
    groups = _by_scenario(ds)
    for s in (x for x in ds.scenarios if x.strategy == "vertical"):
        legs = [e for e in groups[s.scenario_id] if e.order_id == s.order_ids[0]]
        contracts = {e.contract for e in legs}
        assert len({c.expiry for c in contracts}) == 1
        assert len({c.right for c in contracts}) == 1
        assert {e.code for e in legs} == {TransCode.BTO, TransCode.STO}


def test_rolls_close_old_and_open_later_contract(ds):
    groups = _by_scenario(ds)
    rolled = [s for s in ds.scenarios if s.kind is ScenarioKind.ROLLED_SHORT_PUT]
    assert rolled and any(s.rolls for s in rolled)
    for s in rolled:
        for r in s.rolls:
            legs = [e for e in groups[s.scenario_id] if e.order_id == r["order_id"]]
            btc = [e for e in legs if e.code is TransCode.BTC]
            sto = [e for e in legs if e.code is TransCode.STO]
            assert btc and sto
            assert btc[0].contract.description() == r["closed"]
            assert sto[0].contract.description() == r["opened"]
            assert sto[0].contract.expiry > btc[0].contract.expiry
            assert btc[0].activity_date.isoformat() == r["date"]


def test_assignment_and_exercise_produce_stock_rows_at_strike(ds):
    groups = _by_scenario(ds)
    for e in ds.events:
        if e.code not in (TransCode.OASGN, TransCode.OEXCS):
            continue
        c = e.contract
        stock = [
            x
            for x in groups[e.scenario_id]
            if x.code in (TransCode.BUY, TransCode.SELL)
            and x.activity_date == e.activity_date
            and x.price == c.strike
        ]
        assert stock, e.scenario_id
        expected = (
            TransCode.SELL if (e.code is TransCode.OASGN and c.right is OptionRight.CALL) else TransCode.BUY
        )
        assert stock[0].code is expected
        assert stock[0].quantity == e.quantity * OPTION_MULTIPLIER


def test_forced_outcomes_match_price_path(ds):
    """Expired = OTM at the expiry close; assigned/exercised = ITM."""
    for e in ds.events:
        if e.code not in (TransCode.OEXP, TransCode.OASGN, TransCode.OEXCS):
            continue
        c = e.contract
        intrinsic = c.intrinsic(ds.closes[c.underlying][c.expiry])
        if e.code is TransCode.OEXP:
            assert intrinsic == 0, e.scenario_id
        else:
            assert intrinsic > 0, e.scenario_id


def test_dates(ds_any):
    for e in ds_any.events:
        assert e.activity_date.weekday() < 5
        assert ds_any.window_start <= e.activity_date <= ds_any.window_end
        assert e.process_date >= e.activity_date
        if e.is_trade:
            assert e.settle_date > e.activity_date  # T+1
        if e.contract is not None and e.instrument not in ("SPY", "QQQ", "IWM"):
            assert e.contract.expiry.weekday() == 4, "non-index options expire on Fridays"


def test_option_contract_description():
    from tradebuddy.models import OptionContract

    c = OptionContract("SPY", date(2025, 1, 17), OptionRight.CALL, Decimal("600"))
    assert c.description() == "SPY 1/17/2025 Call $600.00"


def test_agent_trades_are_isolated(ds):
    agent_ids = {s.scenario_id for s in ds.scenarios if s.account is AccountKind.AGENTIC}
    for e in ds.events_for(AccountKind.MANUAL):
        assert e.scenario_id not in agent_ids
