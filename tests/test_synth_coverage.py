"""The generator covers everything the brief asks P1 to handle."""

from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal

from tradebuddy.models import AccountKind, AssetType, TransCode
from tradebuddy.synth import ACCOUNT_KINDS, ScenarioKind


def test_every_account_present(ds_any):
    assert {e.account for e in ds_any.events} == set(AccountKind)


def test_every_kind_appears_closed_in_its_accounts(ds_any):
    seen = {(s.account, s.kind) for s in ds_any.scenarios if s.status == "closed"}
    for account, kinds in ACCOUNT_KINDS.items():
        for kind in kinds:
            assert (account, kind) in seen, f"{kind} missing for {account}"


def test_accounts_only_trade_their_allowed_kinds(ds_any):
    for s in ds_any.scenarios:
        if s.kind is not ScenarioKind.CASH_ACTIVITY:
            assert s.kind in ACCOUNT_KINDS[s.account]


def test_all_lifecycle_codes_present(ds):
    codes = {e.code for e in ds.events}
    assert set(TransCode) <= codes


def test_outcomes_covered(ds):
    outcomes = {s.outcome for s in ds.scenarios}
    assert {"closed", "expired", "assigned", "exercised", "rolled", "cash"} <= outcomes


def test_strategies_covered(ds):
    strategies = {s.strategy for s in ds.scenarios}
    assert {
        "long_stock",
        "long_etf",
        "long_call",
        "long_put",
        "vertical",
        "iron_condor",
        "straddle",
        "strangle",
        "covered_call",
        "cash_secured_put",
    } <= strategies


def test_partial_fills_present(ds):
    fills = Counter((e.order_id, e.contract or e.instrument) for e in ds.events if e.is_trade)
    assert any(n > 1 for n in fills.values())


def test_fractional_shares_present(ds):
    qtys = [e.quantity for e in ds.events if e.is_trade and e.asset_type is not AssetType.OPTION]
    assert any(q != q.to_integral_value() for q in qtys)


def test_multiple_lots_and_split_exits(ds):
    stock = [s for s in ds.scenarios if s.kind is ScenarioKind.STOCK_ROUND_TRIP]
    assert any(s.details.get("lots", 1) > 1 for s in stock)
    sells = defaultdict(set)
    for e in ds.events:
        if e.code is TransCode.SELL:
            sells[e.scenario_id].add(e.order_id)
    assert any(len(v) > 1 for v in sells.values())


def test_day_trades_present_for_pdt_checks(ds):
    by_scn = defaultdict(set)
    for e in ds.events:
        if e.is_trade and e.asset_type is not AssetType.OPTION:
            by_scn[e.scenario_id].add(e.activity_date)
    day_trades = [
        s
        for s in ds.scenarios
        if s.kind is ScenarioKind.STOCK_ROUND_TRIP
        and s.status == "closed"
        and len(by_scn[s.scenario_id]) == 1
    ]
    assert any(s.account is AccountKind.MANUAL for s in day_trades)
    assert sum(s.account is AccountKind.AGENTIC for s in day_trades) >= 20


def test_dte_buckets_covered(ds):
    dtes = {s.dte_at_open for s in ds.scenarios if s.dte_at_open is not None}
    assert 0 in dtes, "need 0DTE"
    assert any(1 <= d <= 7 for d in dtes)
    assert any(8 <= d <= 30 for d in dtes)
    assert any(d > 30 for d in dtes)


def test_open_positions_at_window_end(ds):
    open_ = [s for s in ds.scenarios if s.status == "open"]
    assert open_, "P1 must handle positions still open"
    assert all(s.realized_pnl is None for s in open_)


def test_both_winners_and_losers(ds):
    pnl = [s.realized_pnl for s in ds.scenarios if s.realized_pnl is not None]
    assert any(p > 0 for p in pnl) and any(p < 0 for p in pnl)


def test_dividends_recorded(ds):
    divs = [s for s in ds.scenarios if s.dividends > 0]
    assert divs and all(s.kind is ScenarioKind.ETF_DIVIDEND_HOLD for s in divs)
    assert sum(s.dividends for s in divs) > Decimal(0)


def test_crypto_reserved_but_not_emitted(ds):
    assert AssetType.CRYPTO.value == "crypto"
    assert all(e.asset_type is not AssetType.CRYPTO for e in ds.events)
