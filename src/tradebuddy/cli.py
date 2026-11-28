"""`tradebuddy` command line. P0 ships `synth`; ingest/report commands land in P1+."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import date
from pathlib import Path

from tradebuddy import __version__


def _cmd_synth(args: argparse.Namespace) -> int:
    from tradebuddy.synth import GeneratorConfig, generate, write_dataset

    cfg = GeneratorConfig(seed=args.seed, start=args.start, trading_days=args.days)
    ds = generate(cfg)
    paths = write_dataset(ds, args.out)
    by_account = Counter(e.account.value for e in ds.events)
    status = Counter(s.status for s in ds.scenarios)
    print(f"Synthetic data {ds.window_start} -> {ds.window_end} (seed {args.seed})")
    print(f"  {len(ds.scenarios)} scenarios ({status['closed']} closed, {status['open']} open)")
    for acct, n in sorted(by_account.items()):
        print(f"  {acct}: {n} rows")
    for p in paths:
        print(f"  wrote {p}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tradebuddy", description="Private, local Robinhood trade analytics.")
    p.add_argument("--version", action="version", version=f"tradebuddy {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("synth", help="Generate synthetic Robinhood-style activity data with ground truth.")
    s.add_argument(
        "--out",
        type=Path,
        default=Path("data/synthetic"),
        help="Output folder (default data/synthetic, which git ignores).",
    )
    s.add_argument("--seed", type=int, default=7)
    s.add_argument("--start", type=date.fromisoformat, default=date(2025, 1, 6), help="YYYY-MM-DD")
    s.add_argument("--days", type=int, default=120, help="Trading days in the window.")
    s.set_defaults(func=_cmd_synth)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)
