"""Price helpers for synthetic data: GBM underlying paths and Black-Scholes premiums.

These exist only so synthetic premiums are internally consistent (an expiring OTM
option really is OTM on the synthetic path). They are not a pricing model for
analysis and are never used on real data.
"""

from __future__ import annotations

import math
import random
from decimal import Decimal

from tradebuddy.models import OptionRight, cents


def gbm_path(rng: random.Random, start: float, vol: float, n: int, drift: float = 0.05) -> list[float]:
    """Daily closes, length n. vol and drift are annualized."""
    dt = 1 / 252
    closes = [start]
    for _ in range(n - 1):
        z = rng.gauss(0, 1)
        nxt = closes[-1] * math.exp((drift - 0.5 * vol * vol) * dt + vol * math.sqrt(dt) * z)
        closes.append(max(nxt, 1.0))
    return closes


def _norm_cdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs_price(
    spot: float, strike: float, years: float, vol: float, right: OptionRight, rate: float = 0.04
) -> float:
    if years <= 1e-9:
        return max(0.0, spot - strike) if right is OptionRight.CALL else max(0.0, strike - spot)
    sq = vol * math.sqrt(years)
    d1 = (math.log(spot / strike) + (rate + 0.5 * vol * vol) * years) / sq
    d2 = d1 - sq
    if right is OptionRight.CALL:
        return spot * _norm_cdf(d1) - strike * math.exp(-rate * years) * _norm_cdf(d2)
    return strike * math.exp(-rate * years) * _norm_cdf(-d2) - spot * _norm_cdf(-d1)


def premium(spot: float, strike: Decimal, years: float, vol: float, right: OptionRight) -> Decimal:
    """Per-share option price in cents, floored at $0.01 like a real quote."""
    return max(Decimal("0.01"), cents(bs_price(spot, float(strike), years, vol, right)))
