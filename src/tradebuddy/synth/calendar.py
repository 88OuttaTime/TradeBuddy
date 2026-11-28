"""Trading-day calendar for synthetic data: weekdays only, no exchange holidays.

Holidays are skipped on purpose for P0; real reconstruction never depends on the
calendar (it reads dates off the rows), so this only affects how realistic the
synthetic dates look.
"""

from __future__ import annotations

from datetime import date, timedelta


def is_trading_day(d: date) -> bool:
    return d.weekday() < 5


def trading_days(start: date, n: int) -> list[date]:
    out: list[date] = []
    d = start
    while len(out) < n:
        if is_trading_day(d):
            out.append(d)
        d += timedelta(days=1)
    return out


def next_trading_day(d: date) -> date:
    d += timedelta(days=1)
    while not is_trading_day(d):
        d += timedelta(days=1)
    return d
