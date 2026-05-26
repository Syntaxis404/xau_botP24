"""
optimizer.py  v2.0
──────────────────
Automatic strategy optimizer for the XAUUSD bot.

Runs a full grid search over hundreds of parameter combinations using the
pure backtest engine in backtesting.py, then ranks every result across
FOUR independent metrics and saves the best setup for each — plus a
composite "recommended" winner — to trades/best_params.json.

Parameter dimensions swept:
  • EMA fast / slow periods          (OPT_EMA_PAIRS)
  • RSI oversold / overbought levels (OPT_RSI_OVERSOLD × OPT_RSI_OVERBOUGHT)
  • ATR period                       (OPT_ATR_PERIODS)
  • SL / TP multipliers              (OPT_SL_MULTIPLIERS × OPT_TP_MULTIPLIERS)
  • Session filter                   (OPT_SESSION_FILTERS)

Data is fetched ONCE per interval and reused for every combination.

Winners saved to trades/best_params.json (four metrics + composite):
  • highest profit factor
  • best Sharpe ratio
  • best win rate
  • lowest drawdown
  • recommended  (balanced composite of all four)

Usage:
    python optimizer.py              # full sweep, show top 10, save results
    python optimizer.py --quick      # RSI + SL/TP only — fast development check
    python optimizer.py --no-save    # dry run — print only, don't write files
"""

import json
import os
import sys
import time
from itertools import product

import env_loader  # noqa: F401 — load .env before any local import

from config import (
    OPT_INTERVALS,
    OPT_PERIOD,
    OPT_RSI_OVERSOLD,
    OPT_RSI_OVERBOUGHT,
    OPT_EMA_PAIRS,
    OPT_ATR_PERIODS,
    OPT_SL_MULTIPLIERS,
    OPT_TP_MULTIPLIERS,
    OPT_SESSION_FILTERS,
    OPT_RANK_METRIC,
    OPT_MIN_TRADES,
    OPT_TOP_N,
    OPT_RESULTS_FILE,
    OPT_BEST_PARAMS_FILE,
    EMA_FAST,
    EMA_SLOW,
)
from analytics import compute_analytics
from backtesting import simulate_strategy
from market_data import fetch_ohlcv


# ──────────────────────────────────────────────────────────────────────────────
# Grid building
# ──────────────────────────────────────────────────────────────────────────────

def _build_grid(quick: bool = False) -> list[dict]:
    """
    Return the list of parameter dicts to evaluate.

    Quick mode: vary RSI thresholds + SL/TP only — single EMA pair, one ATR
    period, one session filter. Good for rapid iteration or testing.

    Full mode: every dimension in OPT_* config — produces hundreds of combos.
    """
    if quick:
        rsi_os   = OPT_RSI_OVERSOLD
        rsi_ob   = OPT_RSI_OVERBOUGHT
        ema_list = [(EMA_FAST, EMA_SLOW)]
        atr_list = [14]
        sl_list  = OPT_SL_MULTIPLIERS
        tp_list  = OPT_TP_MULTIPLIERS
        sf_list  = ["london_ny"]
    else:
        rsi_os   = OPT_RSI_OVERSOLD
        rsi_ob   = OPT_RSI_OVERBOUGHT
        ema_list = OPT_EMA_PAIRS
        atr_list = OPT_ATR_PERIODS
        sl_list  = OPT_SL_MULTIPLIERS
        tp_list  = OPT_TP_MULTIPLIERS
        sf_list  = OPT_SESSION_FILTERS

    seen: dict[tuple, dict] = {}
    for os_, ob, (ef, es), atr, sm, tm, sf in product(
        rsi_os, rsi_ob, ema_list, atr_list, sl_list, tp_list, sf_list
    ):
        if os_ >= ob:
            continue
        if ef >= es:
            continue
        key = (os_, ob, ef, es, atr, sm, tm, sf)
        if key in seen:
            continue
        seen[key] = {
            "rsi_oversold":   os_,
            "rsi_overbought": ob,
            "ema_fast":       ef,
            "ema_slow":       es,
            "atr_period":     atr,
            "sl_mult":        sm,
            "tp_mult":        tm,
            "session_filter": sf,
        }
    return list(seen.values())


# ──────────────────────────────────────────────────────────────────────────────
# Single-combo evaluation
# ──────────────────────────────────────────────────────────────────────────────

def _evaluate(data, params: dict, interval: str) -> dict | None:
    """Run one backtest, compute analytics, return a result row or None."""
    trades = simulate_strategy(data, params)
    if len(trades) < OPT_MIN_TRADES:
        return None

    a = compute_analytics(trades)

    # Profit factor is undefined when gross loss is zero — default to a high
    # sentinel so those combos still rank (instead of crashing with div/0).
    pf = a.get("profit_factor", 0.0) or 0.0

    return {
        "interval":               interval,
        "params":                 params,
        "total_trades":           a["total_trades"],
        "wins":                   a["wins"],
        "losses":                 a["losses"],
        "win_rate":               a["win_rate"],
        "net_pnl":                a["net_pnl"],
        "profit_factor":          pf,
        "sharpe_ratio":           a.get("sharpe_ratio", 0.0) or 0.0,
        "max_drawdown_usd":       a["max_drawdown_usd"],
        "max_drawdown_pct":       a["max_drawdown_pct"],
        "avg_profit":             a["avg_profit"],
        "avg_loss":               a["avg_loss"],
        "expectancy":             a["expectancy"],
        "max_consecutive_wins":   a["max_consecutive_wins"],
        "max_consecutive_losses": a["max_consecutive_losses"],
        "best_session":           a["best_session"],
    }


# ──────────────────────────────────────────────────────────────────────────────
# Composite score — used to pick the "recommended" winner
# ──────────────────────────────────────────────────────────────────────────────

def _composite_score(r: dict) -> float:
    """
    Balance all four metrics into one 0-1 score.
    Weights: profit factor 35%, Sharpe 25%, win rate 25%, low drawdown 15%.
    Each component is clamped to [0, 1] before weighting.
    """
    pf      = min(r["profit_factor"] / 3.0, 1.0)           # 3.0 PF → perfect
    sharpe  = min(max(r["sharpe_ratio"], 0.0) / 2.0, 1.0)  # 2.0 Sharpe → perfect
    wr      = r["win_rate"] / 100.0
    dd_ok   = max(0.0, 1.0 - abs(r["max_drawdown_pct"]) / 40.0)  # 40% DD → 0
    return round(0.35 * pf + 0.25 * sharpe + 0.25 * wr + 0.15 * dd_ok, 6)


# ──────────────────────────────────────────────────────────────────────────────
# Progress helper
# ──────────────────────────────────────────────────────────────────────────────

def _progress_bar(done: int, total: int, width: int = 40) -> str:
    filled = int(width * done / total) if total else 0
    bar    = "█" * filled + "░" * (width - filled)
    pct    = f"{100 * done / total:.1f}%" if total else "0%"
    return f"[{bar}] {pct}  {done}/{total}"


# ──────────────────────────────────────────────────────────────────────────────
# Main optimization loop
# ──────────────────────────────────────────────────────────────────────────────

def optimize(quick: bool = False, save: bool = True) -> dict:
    """
    Run the full grid search.

    Returns a summary dict written to both OPT_RESULTS_FILE and
    OPT_BEST_PARAMS_FILE (unless save=False).

    Summary keys:
        ran_at, optimizer_version, duration_seconds, rank_metric,
        total_combinations, evaluated, intervals, period,
        winners, recommended, top_results
    """
    grid        = _build_grid(quick=quick)
    n_intervals = len(OPT_INTERVALS)
    total_combos = len(grid) * n_intervals

    print()
    print("═" * 72)
    print("  XAUUSD Strategy Optimizer  v2.0")
    print("═" * 72)
    print(f"  Combinations : {total_combos:,}  ({len(grid):,} param sets × {n_intervals} interval(s))")
    print(f"  History      : {OPT_PERIOD}  |  Min trades filter: {OPT_MIN_TRADES}")
    print(f"  Primary rank : {OPT_RANK_METRIC}")
    print(f"  Session modes: {', '.join(OPT_SESSION_FILTERS)}")
    print(f"  ATR periods  : {OPT_ATR_PERIODS}")
    print(f"  EMA pairs    : {OPT_EMA_PAIRS}")
    print("═" * 72)

    started  = time.time()
    results: list[dict] = []
    done     = 0

    for interval in OPT_INTERVALS:
        print(f"\n  Fetching {OPT_PERIOD} of {interval} XAUUSD data...")
        data = fetch_ohlcv(interval, OPT_PERIOD)
        if data.empty:
            print(f"  ⚠  No data for {interval} — skipping")
            continue
        print(f"  {len(data):,} candles loaded")
        print()

        t0 = time.time()
        for n, params in enumerate(grid, 1):
            row = _evaluate(data, params, interval)
            if row is not None:
                results.append(row)

            done += 1

            # Progress every 25 combos or on the last one
            if n % 25 == 0 or n == len(grid):
                elapsed  = time.time() - t0
                rate     = n / elapsed if elapsed > 0 else 1
                eta_s    = int((len(grid) - n) / rate) if rate > 0 else 0
                eta_str  = f"ETA ~{eta_s}s" if eta_s > 2 else "finishing..."
                valid_pct = f"{len(results)}/{done} valid"
                print(f"\r  [{interval}]  {_progress_bar(n, len(grid), 36)}  {valid_pct}  {eta_str}      ", end="", flush=True)

        print()  # newline after progress bar

    # ── Rank by chosen primary metric ─────────────────────────────────────────
    valid_rank_keys = {"profit_factor", "sharpe_ratio", "win_rate", "net_pnl", "expectancy"}
    metric_key = OPT_RANK_METRIC if OPT_RANK_METRIC in valid_rank_keys else "profit_factor"

    results.sort(key=lambda r: r[metric_key], reverse=True)

    # ── Winners — best result for each individual metric ──────────────────────
    def _winner(results: list[dict], key: str, reverse: bool = True) -> dict | None:
        eligible = [r for r in results if r.get(key) is not None]
        if not eligible:
            return None
        return sorted(eligible, key=lambda r: r[key], reverse=reverse)[0]

    winners = {
        "profit_factor":   _winner(results, "profit_factor"),
        "sharpe_ratio":    _winner(results, "sharpe_ratio"),
        "win_rate":        _winner(results, "win_rate"),
        "lowest_drawdown": _winner(results, "max_drawdown_pct", reverse=False),
    }

    # ── Composite "recommended" winner ────────────────────────────────────────
    if results:
        for r in results:
            r["_composite"] = _composite_score(r)
        recommended = sorted(results, key=lambda r: r["_composite"], reverse=True)[0]
    else:
        recommended = None

    duration = round(time.time() - started, 1)
    top      = results[:OPT_TOP_N]

    def _clean(r: dict | None) -> dict | None:
        """Strip the internal _composite key before saving."""
        if r is None:
            return None
        return {k: v for k, v in r.items() if not k.startswith("_")}

    summary = {
        "ran_at":             time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
        "optimizer_version":  "2.0",
        "duration_seconds":   duration,
        "rank_metric":        metric_key,
        "min_trades_filter":  OPT_MIN_TRADES,
        "total_combinations": total_combos,
        "evaluated":          len(results),
        "intervals":          OPT_INTERVALS,
        "period":             OPT_PERIOD,
        "winners": {
            k: _clean(v) for k, v in winners.items()
        },
        "recommended": _clean(recommended),
        "top_results": [_clean(r) for r in top],
        "best":        _clean(top[0]) if top else None,
    }

    # ── Persist results ────────────────────────────────────────────────────────
    if save:
        # Full results → optimization_results.json  (API / Telegram)
        os.makedirs(os.path.dirname(OPT_RESULTS_FILE) or ".", exist_ok=True)
        with open(OPT_RESULTS_FILE, "w") as f:
            json.dump(summary, f, indent=2)
        print(f"\n  ✅  Full results  → {OPT_RESULTS_FILE}")

        # Best params only → best_params.json  (main.py auto-load)
        best_params_payload = {
            "ran_at":            summary["ran_at"],
            "optimizer_version": "2.0",
            "period":            OPT_PERIOD,
            "total_combinations": total_combos,
            "evaluated":         len(results),
            "winners":           summary["winners"],
            "recommended":       summary["recommended"],
        }
        os.makedirs(os.path.dirname(OPT_BEST_PARAMS_FILE) or ".", exist_ok=True)
        with open(OPT_BEST_PARAMS_FILE, "w") as f:
            json.dump(best_params_payload, f, indent=2)
        print(f"  ✅  Best params   → {OPT_BEST_PARAMS_FILE}")

    return summary


# ──────────────────────────────────────────────────────────────────────────────
# load_best_params() — called by main.py at startup
# ──────────────────────────────────────────────────────────────────────────────

def load_best_params() -> dict | None:
    """
    Load trades/best_params.json written by the last optimizer run.

    Returns the parsed dict, or None if the file does not exist or is invalid.
    The dict includes 'recommended', 'winners', 'ran_at', etc.
    """
    if not os.path.isfile(OPT_BEST_PARAMS_FILE):
        return None
    try:
        with open(OPT_BEST_PARAMS_FILE) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, json.JSONDecodeError):
        return None


# ──────────────────────────────────────────────────────────────────────────────
# Console pretty-printer
# ──────────────────────────────────────────────────────────────────────────────

def _pretty_print(summary: dict) -> None:
    top = summary.get("top_results", [])
    rec = summary.get("recommended")
    W   = summary.get("winners", {})

    print()
    print("═" * 88)
    print(f"  Top {len(top)} of {summary['evaluated']:,} valid combinations  |  "
          f"Ranked by {summary['rank_metric']}  |  {summary['duration_seconds']}s")
    print("═" * 88)

    if not top:
        print("  No combinations passed the minimum trades filter.")
        return

    hdr = (
        f"{'#':>2}  {'TF':>3}  {'Session':>12}  {'RSI(OS/OB)':>10}  "
        f"{'EMA':>8}  {'ATR':>4}  {'SL/TP':>8}  "
        f"{'Trades':>6}  {'Win%':>5}  {'PF':>5}  {'Sharpe':>6}  "
        f"{'P&L':>9}  {'MaxDD':>7}"
    )
    print(hdr)
    print("─" * len(hdr))

    for i, r in enumerate(top, 1):
        p        = r["params"]
        ema_pair = f"{p['ema_fast']}/{p['ema_slow']}"
        rsi_pair = f"{p['rsi_oversold']}/{p['rsi_overbought']}"
        sl_tp    = f"{p['sl_mult']}/{p['tp_mult']}"
        sess     = p.get("session_filter", "london_ny")
        atr_p    = p.get("atr_period", 14)
        marker   = " ◀ REC" if rec and r["params"] == rec["params"] else ""
        print(
            f"{i:>2}  {r['interval']:>3}  {sess:>12}  {rsi_pair:>10}  "
            f"{ema_pair:>8}  {atr_p:>4}  {sl_tp:>8}  "
            f"{r['total_trades']:>6}  {r['win_rate']:>5.1f}  "
            f"{r['profit_factor']:>5.2f}  {r.get('sharpe_ratio', 0):>6.2f}  "
            f"${r['net_pnl']:>7.2f}  {r['max_drawdown_pct']:>6.1f}%{marker}"
        )

    # ── Winners per metric ─────────────────────────────────────────────────────
    print()
    print("─" * 50)
    print("  WINNERS BY METRIC")
    print("─" * 50)

    metric_labels = [
        ("profit_factor",   "Highest Profit Factor"),
        ("sharpe_ratio",    "Best Sharpe Ratio"),
        ("win_rate",        "Best Win Rate"),
        ("lowest_drawdown", "Lowest Drawdown"),
    ]
    for key, label in metric_labels:
        w = W.get(key)
        if not w:
            continue
        p = w["params"]
        val = {
            "profit_factor":   f"PF={w['profit_factor']:.2f}",
            "sharpe_ratio":    f"Sharpe={w.get('sharpe_ratio', 0):.2f}",
            "win_rate":        f"WinRate={w['win_rate']:.1f}%",
            "lowest_drawdown": f"MaxDD={w['max_drawdown_pct']:.1f}%",
        }[key]
        print(
            f"  {label:<26}  {val:<22}  "
            f"EMA{p['ema_fast']}/{p['ema_slow']}  "
            f"RSI{p['rsi_oversold']}/{p['rsi_overbought']}  "
            f"SL{p['sl_mult']}/TP{p['tp_mult']}  "
            f"ATR{p.get('atr_period',14)}  {p.get('session_filter','london_ny')}"
        )

    # ── Recommended ────────────────────────────────────────────────────────────
    if rec:
        print()
        print("─" * 50)
        print("  RECOMMENDED (composite: PF×35% + Sharpe×25% + WR×25% + LowDD×15%)")
        print("─" * 50)
        p = rec["params"]
        score = _composite_score(rec)
        print(
            f"  EMA {p['ema_fast']}/{p['ema_slow']}  |  "
            f"RSI {p['rsi_oversold']}/{p['rsi_overbought']}  |  "
            f"ATR {p.get('atr_period', 14)}  |  "
            f"SL/TP {p['sl_mult']}/{p['tp_mult']}  |  "
            f"Session: {p.get('session_filter','london_ny')}"
        )
        print(
            f"  PF={rec['profit_factor']:.2f}  Sharpe={rec.get('sharpe_ratio',0):.2f}  "
            f"WinRate={rec['win_rate']:.1f}%  MaxDD={rec['max_drawdown_pct']:.1f}%  "
            f"P&L=${rec['net_pnl']:.2f}  Score={score:.3f}"
        )
        print()
        print("  To auto-apply at bot startup, set in config.py:")
        print("      OPT_AUTO_APPLY_BEST_PARAMS = True")

    print("═" * 88)


# ──────────────────────────────────────────────────────────────────────────────
# CLI entry point
# ──────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    quick   = "--quick"   in sys.argv
    no_save = "--no-save" in sys.argv

    summary = optimize(quick=quick, save=not no_save)
    _pretty_print(summary)
