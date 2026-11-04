#!/usr/bin/env python3
"""
Backtest of the Momentum Rebalance Bot rules from CLAUDE.md.

Rules replicated
  - Universe: META, AAPL, AMZN, NFLX, GOOGL, NVDA
  - Each trading day, using closes through the PREVIOUS day:
        R = C0 / C5 - 1   (C0 = last completed close, C5 = five trading days earlier)
  - Weight every stock with R > 0 in proportion to R; if none, hold cash
  - Trade at TODAY'S OPEN (like the 9:30 AM run), hold until the next day's open
  - Long only, whole portfolio, fully rebalanced daily

Benchmarks (same open-to-open timing)
  - SPY buy-and-hold
  - Equal-weight buy-and-hold of the same six stocks

Usage
  pip install yfinance pandas numpy
  python backtest_momentum.py                 # real data via yfinance
  python backtest_momentum.py --cost-bps 10   # assume 10 bps per side
  python backtest_momentum.py --window 2026-01-15 2026-04-28
  python backtest_momentum.py --show-weights 2026-01-14 2026-01-20
  python backtest_momentum.py --synthetic     # CODE TEST ONLY, fake random data
"""
import argparse
import sys

import numpy as np
import pandas as pd

TICKERS = ["META", "AAPL", "AMZN", "NFLX", "GOOGL", "NVDA"]
BENCH = "SPY"
DATA_START = "2017-11-01"  # warm-up before the first test period

PERIODS = {
    "Q4 2018 selloff":                 ("2018-10-01", "2018-12-31"),
    "COVID crash (Feb 19-Mar 23 2020)": ("2020-02-19", "2020-03-23"),
    "2022 bear market (full year)":    ("2022-01-03", "2022-12-30"),
    "Jan-Apr 2026 (your test window)": ("2026-01-02", "2026-04-30"),
    "Since Mar 23 2026":               ("2026-03-23", None),
    "Full history (2018 to latest)":   ("2018-01-02", None),
}


# ----------------------------------------------------------------- data ----
def load_real():
    try:
        import yfinance as yf
    except ImportError:
        sys.exit("Install yfinance first:  pip install yfinance pandas numpy")
    df = yf.download(TICKERS + [BENCH], start=DATA_START,
                     auto_adjust=True, progress=False)
    if df.empty:
        sys.exit("No data returned. Check your internet connection.")
    opn = df["Open"][TICKERS + [BENCH]].dropna(subset=[BENCH])
    cls = df["Close"][TICKERS + [BENCH]].reindex(opn.index)
    return opn, cls


def load_synthetic(seed=0):
    """FAKE data, only to prove the code runs. Never quote these numbers."""
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(DATA_START, "2026-04-30")
    n = len(idx)
    market = rng.normal(0.0004, 0.01, n)
    cols = TICKERS + [BENCH]
    rets = np.column_stack([market + rng.normal(0.0003, 0.015, n) for _ in TICKERS]
                           + [market])
    cls = pd.DataFrame(100 * np.exp(np.cumsum(rets, axis=0)), index=idx, columns=cols)
    gap = rng.normal(0, 0.003, (n, len(cols)))
    opn = cls.shift(1).fillna(cls.iloc[0]) * (1 + gap)
    return opn, cls


# ------------------------------------------------------------- strategy ----
def target_weights(close):
    """Weights decided on day t from closes through day t-1."""
    R = close[TICKERS].shift(1) / close[TICKERS].shift(6) - 1
    # Strictly positive R only. A name without six available bars has R = NaN,
    # which fails the test, so that name alone is excluded (weight 0).
    pos = R.where(R > 0, 0.0)
    total = pos.sum(axis=1)
    return pos.div(total.replace(0, np.nan), axis=0).fillna(0.0)  # none qualify -> cash


def simulate(opn, close, cost_bps):
    """Return daily net returns of the strategy plus daily turnover."""
    w = target_weights(close)
    asset_ret = (opn[TICKERS].shift(-1) / opn[TICKERS] - 1)  # open t -> open t+1
    w, asset_ret = w.iloc[:-1], asset_ret.iloc[:-1].fillna(0.0)

    prev = np.zeros(len(TICKERS))
    out, turns = [], []
    for t in range(len(w)):
        wt = w.iloc[t].values
        r = asset_ret.iloc[t].values
        turnover = np.abs(wt - prev).sum()           # buys + sells, % of portfolio
        gross = float((wt * r).sum())
        net = gross - turnover * cost_bps / 1e4
        out.append(net)
        turns.append(turnover)
        prev = wt * (1 + r) / (1 + gross) if (1 + gross) > 0 else np.zeros(len(TICKERS))
    idx = w.index
    return pd.Series(out, index=idx), pd.Series(turns, index=idx), w


def benchmark_returns(opn):
    r = opn.shift(-1) / opn - 1
    r = r.iloc[:-1]
    return r[BENCH], r[TICKERS]


def ew_buy_hold(asset_rets):
    """Equal-weight, no rebalancing, starts at the beginning of the slice."""
    value = (1 + asset_rets).cumprod().mean(axis=1)
    return value.pct_change().fillna(value.iloc[0] - 1)


# -------------------------------------------------------------- metrics ----
def stats(rets):
    n = len(rets)
    eq = (1 + rets).cumprod()
    total = eq.iloc[-1] - 1
    sd = rets.std()
    return {
        "Total return": total,
        "Annualized": (1 + total) ** (252 / n) - 1 if n > 0 and 1 + total > 0 else np.nan,
        "Max drawdown": (eq / eq.cummax() - 1).min(),
        "Worst day": rets.min(),
        "Sharpe": rets.mean() / sd * np.sqrt(252) if sd > 0 else np.nan,
        "Days": n,
    }


def fmt(df):
    pct = ["Total return", "Annualized", "Max drawdown", "Worst day"]
    out = df.copy()
    for c in pct:
        out[c] = out[c].map(lambda v: "n/a" if pd.isna(v) else f"{v:+.1%}")
    out["Sharpe"] = out["Sharpe"].map(lambda v: "n/a" if pd.isna(v) else f"{v:.2f}")
    out["Days"] = out["Days"].astype(int)
    return out


# ------------------------------------------------------------------ main ----
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cost-bps", type=float, default=5.0,
                    help="trading cost per side in basis points (default 5)")
    ap.add_argument("--window", nargs=2, metavar=("START", "END"),
                    help="extra custom test window, e.g. --window 2026-01-15 2026-04-28")
    ap.add_argument("--show-weights", nargs=2, metavar=("START", "END"),
                    help="print each day's R values and target weights for a date range")
    ap.add_argument("--synthetic", action="store_true",
                    help="use FAKE random data to test the code only")
    args = ap.parse_args()

    opn, close = load_synthetic() if args.synthetic else load_real()
    if args.synthetic:
        print("*** SYNTHETIC DATA: CODE TEST ONLY. THESE ARE NOT REAL RESULTS. ***\n")

    spy_all, assets_all = benchmark_returns(opn)
    strat, turns, weights = simulate(opn, close, args.cost_bps)

    if args.show_weights:
        a, b = args.show_weights
        R = (close[TICKERS].shift(1) / close[TICKERS].shift(6) - 1).loc[a:b]
        print("Five-day return R used for each day's signal (%):")
        print((R * 100).round(2).to_string())
        print("\nTarget weights decided that morning (%):")
        print((weights.loc[a:b] * 100).round(1).to_string())
        print()

    periods = dict(PERIODS)
    if args.window:
        periods = {f"Custom window": tuple(args.window), **periods}
    sweep_costs = [0, 5, 10, 20]
    sweep = {c: simulate(opn, close, c)[0] for c in sweep_costs}

    for name, (start, end) in periods.items():
        sl = slice(start, end)
        s = strat.loc[sl]
        if len(s) < 5:
            print(f"== {name}: not enough data in range, skipped\n")
            continue
        rows = {
            f"Strategy ({args.cost_bps:g} bps/side)": stats(s),
            "Equal-wt buy & hold (6 stocks)": stats(ew_buy_hold(assets_all.loc[sl])),
            "SPY buy & hold": stats(spy_all.loc[sl]),
        }
        table = fmt(pd.DataFrame(rows).T)
        cash_days = (weights.loc[sl].sum(axis=1) == 0).mean()
        print(f"== {name}  ({s.index[0].date()} to {s.index[-1].date()})")
        print(table.to_string())
        print(f"   Avg daily turnover: {turns.loc[sl].mean():.0%} of portfolio | "
              f"Days fully in cash: {cash_days:.0%}")
        sens = "  ".join(f"{c}bps: {(1 + sweep[c].loc[sl]).prod() - 1:+.1%}"
                         for c in sweep_costs)
        print(f"   Cost sensitivity (strategy total return): {sens}\n")

    print("Notes")
    print(" - Signals use only closes through the previous day; trades fill at the next open.")
    print(" - These six stocks are today's big winners, so testing them in past years has")
    print("   hindsight bias (you would not have known to pick them in 2018). Treat it as")
    print("   flattering to every strategy, including the buy-and-hold benchmark.")
    print(" - Results ignore taxes, partial fills, and slippage beyond the bps you set.")


if __name__ == "__main__":
    main()
