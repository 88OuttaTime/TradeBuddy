"""Approximate regulatory/pass-through fees, netted into Amount like Robinhood does.

Robinhood charges no commission, but sell-side SEC and FINRA TAF fees and per-contract
options fees reduce the cash Amount. Rates change over time; these are close enough to
make the synthetic data realistic. P1 must infer fees from rows
(|qty x price x multiplier| - |amount|), never from this table.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from tradebuddy.models import ceil_cents, cents


@dataclass(frozen=True)
class FeeSchedule:
    option_per_contract: Decimal = Decimal("0.03")  # ORF + OCC-ish, both sides
    sec_rate: Decimal = Decimal("0.0000278")  # x sell notional
    taf_per_share: Decimal = Decimal("0.000166")
    taf_max: Decimal = Decimal("8.30")
    taf_per_contract: Decimal = Decimal("0.00244")

    def stock(self, is_sell: bool, qty: Decimal, notional: Decimal) -> Decimal:
        if not is_sell:
            return Decimal("0.00")
        sec = ceil_cents(notional * self.sec_rate)
        taf = min(self.taf_max, ceil_cents(qty * self.taf_per_share))
        return cents(sec + taf)

    def option(self, is_sell: bool, contracts: Decimal, notional: Decimal) -> Decimal:
        fee = contracts * self.option_per_contract
        if is_sell:
            fee += ceil_cents(notional * self.sec_rate) + ceil_cents(contracts * self.taf_per_contract)
        return cents(fee)
