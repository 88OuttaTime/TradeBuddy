"""The rendered CSV looks like a Robinhood activity report and leaks no truth fields."""

from __future__ import annotations

import csv
import io
import re
from datetime import datetime
from decimal import Decimal

from tradebuddy.models import AccountKind
from tradebuddy.synth import HEADER, render_activity_csv
from tradebuddy.synth.robinhood_csv import fmt_money, fmt_qty

MONEY = re.compile(r"^\(?\$[\d,]+\.\d{2}\)?$")


def _rows(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text)))


def _parse_money(s: str) -> Decimal:
    neg = s.startswith("(")
    v = Decimal(s.strip("()").replace("$", "").replace(",", ""))
    return -v if neg else v


def test_header_and_footer(ds):
    rows = _rows(render_activity_csv(ds.events_for(AccountKind.MANUAL)))
    assert tuple(rows[0]) == HEADER
    assert rows[-2] == []  # blank line before footer
    assert len(rows[-1]) == 1 and "Synthetic" in rows[-1][0]


def test_every_field_quoted(ds):
    lines = render_activity_csv(ds.events_for(AccountKind.MANUAL)).splitlines()
    ach = next(line for line in lines if '"ACH"' in line)  # single-line row
    assert ach.startswith('"') and ach.endswith('"') and ach.count('","') == len(HEADER) - 1


def test_rows_well_formed_and_newest_first(ds):
    for acct in AccountKind:
        rows = _rows(render_activity_csv(ds.events_for(acct)))[1:-2]
        assert len(rows) == len(ds.events_for(acct))
        dates = [datetime.strptime(r[0], "%m/%d/%Y").date() for r in rows]
        assert dates == sorted(dates, reverse=True)
        for r in rows:
            assert len(r) == len(HEADER)
            for money in (r[7], r[8]):
                assert money == "" or MONEY.match(money), r


def test_amounts_round_trip(ds):
    for acct in AccountKind:
        rows = _rows(render_activity_csv(ds.events_for(acct)))[1:-2]
        parsed = sum((_parse_money(r[8]) for r in rows if r[8]), Decimal("0.00"))
        expected = sum((e.amount for e in ds.events_for(acct) if e.amount is not None), Decimal("0.00"))
        assert parsed == expected


def test_multiline_descriptions_survive(ds):
    rows = _rows(render_activity_csv(ds.events_for(AccountKind.MANUAL)))
    assert any("\nCUSIP: " in r[4] for r in rows if len(r) > 4)


def test_expiration_quantity_suffix(ds):
    rows = _rows(render_activity_csv(ds.events_for(AccountKind.MANUAL)))
    oexp = [r for r in rows if len(r) > 5 and r[5] == "OEXP"]
    assert oexp and all(r[6].endswith("S") for r in oexp)
    assert all(r[4].startswith("Option Expiration for ") for r in oexp)


def test_no_truth_fields_leak(ds):
    text = render_activity_csv(ds.events)
    for leak in ("ord-", "manual-", "agentic-", "retirement-", "short_put", "long_call"):
        assert leak not in text


def test_formatters():
    assert fmt_money(Decimal("-1234.5")) == "($1,234.50)"
    assert fmt_money(Decimal("0.07")) == "$0.07"
    assert fmt_money(None) == ""
    assert fmt_qty(Decimal("100")) == "100"
    assert fmt_qty(Decimal("2.500000")) == "2.5"
    assert fmt_qty(Decimal("3"), "S") == "3S"
