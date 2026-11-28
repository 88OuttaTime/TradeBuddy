"""Core domain types shared by ingest, reconstruction and analytics.

The asset model is deliberately open: CRYPTO exists as a type even though nothing
produces it yet, so adding crypto later is a data change, not a schema change.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from enum import StrEnum

CENT = Decimal("0.01")
OPTION_MULTIPLIER = 100


def cents(x: Decimal | float | int | str) -> Decimal:
    """Round to cents, half-up (how brokers display money)."""
    return Decimal(str(x)).quantize(CENT, rounding=ROUND_HALF_UP)


def ceil_cents(x: Decimal) -> Decimal:
    """Round up to the next cent (how regulatory fees are charged)."""
    return Decimal(x).quantize(CENT, rounding=ROUND_CEILING)


class AssetType(StrEnum):
    STOCK = "stock"
    ETF = "etf"
    OPTION = "option"
    CRYPTO = "crypto"  # reserved: not in the Robinhood activity report today


class AccountKind(StrEnum):
    MANUAL = "manual"  # individual brokerage account, traded by hand
    AGENTIC = "agentic"  # Robinhood Agentic account, traded by the agent via Trading MCP
    RETIREMENT = "retirement"  # IRA


class OptionRight(StrEnum):
    CALL = "call"
    PUT = "put"


class TransCode(StrEnum):
    """Robinhood activity-report 'Trans Code' values the generator emits.

    Believed from public examples of the report; to be confirmed against the user's
    scrubbed sample before the P1 parser is finalized.
    """

    BUY = "Buy"
    SELL = "Sell"
    BTO = "BTO"  # buy to open (option)
    STC = "STC"  # sell to close
    STO = "STO"  # sell to open
    BTC = "BTC"  # buy to close
    OEXP = "OEXP"  # option expiration
    OASGN = "OASGN"  # option assigned (short)
    OEXCS = "OEXCS"  # option exercised (long)
    CDIV = "CDIV"  # cash dividend
    ACH = "ACH"  # bank transfer
    GOLD = "GOLD"  # Robinhood Gold subscription fee
    INT = "INT"  # interest


TRADE_CODES = frozenset(
    {TransCode.BUY, TransCode.SELL, TransCode.BTO, TransCode.STC, TransCode.STO, TransCode.BTC}
)
SELL_CODES = frozenset({TransCode.SELL, TransCode.STO, TransCode.STC})
OPTION_TRADE_CODES = frozenset({TransCode.BTO, TransCode.STC, TransCode.STO, TransCode.BTC})
OPTION_EVENT_CODES = frozenset({TransCode.OEXP, TransCode.OASGN, TransCode.OEXCS})


@dataclass(frozen=True, order=True)
class OptionContract:
    underlying: str
    expiry: date
    right: OptionRight
    strike: Decimal
    multiplier: int = OPTION_MULTIPLIER

    def description(self) -> str:
        """Robinhood-style contract text, e.g. 'SPY 1/17/2025 Call $600.00'."""
        e = self.expiry
        return (
            f"{self.underlying} {e.month}/{e.day}/{e.year} "
            f"{self.right.value.capitalize()} ${self.strike:,.2f}"
        )

    def intrinsic(self, spot: Decimal | float) -> Decimal:
        s = Decimal(str(spot))
        if self.right is OptionRight.CALL:
            return max(Decimal(0), s - self.strike)
        return max(Decimal(0), self.strike - s)
