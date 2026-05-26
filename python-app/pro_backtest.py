"""
pro_backtest.py
───────────────
Professional XAUUSD backtesting engine — standalone, no bot state required.

Tests 4 strategies independently and produces a full performance report:
  1. EMA_TREND  — EMA crossover signal only (no RSI filter)
  2. RSI        — RSI overbought/oversold signal only (no EMA filter)
  3. BREAKOUT   — N-bar high/low breakout + ATR momentum confirmation
  4. COMBINED   — EMA crossover + RSI confirmation (live bot strategy)

Metrics per strategy:
  winrate, total P&L, max drawdown ($ and %), profit factor,
  avg R:R, expectancy, by_session, by_direction, equity_curve

Also produces:
  - Setup rankings (sorted by profit factor)
  - Filter analysis (how each filter impacts the combined strategy)

Outputs:
  - trades/pro_backtest_result.json  (full JSON report)
  - trades/pro_backtest_results.csv  (trade log CSV)

CLI:
  python pro_backtest.py
  python pro_backtest.py --interval 1h --period 3mo
  python pro_backtest.py --out trades/pro_backtest_result.json
"""

import argparse
import csv
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean, stdev

import pandas as pd

# ── Bootstrap: load .env so API keys are available ───────────────────────────
try:
    import env_loader  # noqa: F401
except ImportError:
    # Fallback: load .env directly if env_loader is not on sys.path
    from dotenv import load_dotenv as _load_dotenv
    _HERE = Path(__file__).parent
    _ROOT = _HERE.parent
    for _p in [_ROOT / ".env", _HERE / ".env"]:
        if _p.is_file():
            _load_dotenv(dotenv_path=_p, override=False)

print("[DEBUG] TWELVEDATA_API_KEY loaded :", bool(os.getenv("TWELVEDATA_API_KEY")))
print("[DEBUG] ALPHAVANTAGE_API_KEY loaded:", bool(os.getenv("ALPHAVANTAGE_API_KEY")))

from config import (
    SL_MULTIPLIER, TP_MULTIPLIER,
    EMA_FAST, EMA_SLOW,
    RSI_OVERSOLD, RSI_OVERBOUGHT,
    RSI_PERIOD, ATR_PERIOD,
    PIP_VALUE_PER_LOT,
    LONDON_OPEN, LONDON_CLOSE, NY_OPEN, NY_CLOSE,
    BACKTEST_INTERVAL, BACKTEST_PERIOD, BACKTEST_LOOKAHEAD,
)
from indicators import rsi_series, ema_series, atr_series
from market_data import fetch_ohlcv
from risk_management import is_active_session

# ── Constants ─────────────────────────────────────────────────────────────────

BACKTEST_LOT         = 0.1
BREAKOUT_WINDOW      = 20     # bars for breakout high/low
ATR_MOMENTUM_FACTOR  = 0.8    # breakout: ATR must be ≥ factor × median ATR


# ══════════════════════════════════════════════════════════════════════════════
# Helpers
# ══════════════════════════════════════════════════════════════════════════════

def _session_for_hour(hour: int) -> str:
    in_london = LONDON_OPEN <= hour < LONDON_CLOSE
    in_ny     = NY_OPEN     <= hour < NY_CLOSE
    if in_london and in_ny: return "London + New York"
    if in_london:           return "London"
    if in_ny:               return "New York"
    return "Off-Hours"


def _walk_forward(df, i, signal, entry_price, stop_loss, take_profit, lookahead):
    """Walk forward to determine WIN/LOSS. Returns (result, pnl_points, close_price, closed_at) or None."""
    highs  = df["High"].values
    lows   = df["Low"].values
    times  = df.index

    for j in range(i + 1, min(i + 1 + lookahead, len(df))):
        fh, fl = highs[j], lows[j]
        if signal == "BUY":
            if fh >= take_profit:
                return "WIN",  take_profit - entry_price, take_profit, times[j]
            if fl <= stop_loss:
                return "LOSS", -(entry_price - stop_loss), stop_loss, times[j]
        else:
            if fl <= take_profit:
                return "WIN",  entry_price - take_profit, take_profit, times[j]
            if fh >= stop_loss:
                return "LOSS", -(stop_loss - entry_price), stop_loss, times[j]
    return None


def _build_trade(trade_id, signal, entry_price, stop_loss, take_profit,
                 result, pnl_points, close_price, closed_at, opened_at,
                 session, strategy_name, lot=BACKTEST_LOT):
    pnl_usd = round(pnl_points * PIP_VALUE_PER_LOT * lot, 2)
    return {
        "id":          trade_id,
        "strategy":    strategy_name,
        "signal":      signal,
        "entry_price": round(float(entry_price), 2),
        "stop_loss":   round(float(stop_loss),   2),
        "take_profit": round(float(take_profit), 2),
        "close_price": round(float(close_price), 2),
        "pnl_usd":     pnl_usd,
        "result":      result,
        "session":     session,
        "opened_at":   opened_at.strftime("%Y-%m-%d %H:%M UTC") if hasattr(opened_at, "strftime") else str(opened_at),
        "closed_at":   closed_at.strftime("%Y-%m-%d %H:%M UTC") if hasattr(closed_at, "strftime") else str(closed_at),
    }


# ══════════════════════════════════════════════════════════════════════════════
# Strategy Simulators
# ══════════════════════════════════════════════════════════════════════════════

def _simulate_ema_trend(df: pd.DataFrame, params: dict) -> list[dict]:
    """
    EMA TREND: Signal = EMA crossover only (no RSI gate).
    BUY  when EMA_FAST crosses above EMA_SLOW.
    SELL when EMA_FAST crosses below EMA_SLOW.
    Only during active sessions.
    """
    p = {**params}
    df = df.copy()
    df["EMA_FAST"] = ema_series(df["Close"], p["ema_fast"])
    df["EMA_SLOW"] = ema_series(df["Close"], p["ema_slow"])
    df["ATR"]      = atr_series(df,          p["atr_period"])
    df.dropna(inplace=True)
    if df.empty:
        return []

    trades, trade_id = [], 0
    prev_cross = None

    for i in range(1, len(df) - 1):
        ts   = df.index[i]
        hour = ts.hour if hasattr(ts, "hour") else pd.Timestamp(ts).hour
        if not is_active_session(hour):
            continue

        ef_now  = df["EMA_FAST"].iat[i]
        es_now  = df["EMA_SLOW"].iat[i]
        ef_prev = df["EMA_FAST"].iat[i - 1]
        es_prev = df["EMA_SLOW"].iat[i - 1]
        atr     = df["ATR"].iat[i]
        price   = df["Close"].iat[i]

        cross_up   = ef_prev <= es_prev and ef_now > es_now
        cross_down = ef_prev >= es_prev and ef_now < es_now

        if cross_up and prev_cross != "BUY":
            signal = "BUY"
            prev_cross = "BUY"
        elif cross_down and prev_cross != "SELL":
            signal = "SELL"
            prev_cross = "SELL"
        else:
            continue

        sl = price - p["sl_mult"] * atr if signal == "BUY" else price + p["sl_mult"] * atr
        tp = price + p["tp_mult"] * atr if signal == "BUY" else price - p["tp_mult"] * atr

        hit = _walk_forward(df, i, signal, price, sl, tp, p["lookahead"])
        if hit is None:
            continue

        result, pnl_pts, close_px, closed_at = hit
        trade_id += 1
        trades.append(_build_trade(trade_id, signal, price, sl, tp,
                                   result, pnl_pts, close_px, closed_at,
                                   ts, _session_for_hour(hour), "EMA_TREND"))
    return trades


def _simulate_rsi_only(df: pd.DataFrame, params: dict) -> list[dict]:
    """
    RSI: Signal = RSI crosses oversold/overbought threshold (no EMA gate).
    BUY  when RSI < oversold.
    SELL when RSI > overbought.
    Only during active sessions.
    """
    p = {**params}
    df = df.copy()
    df["RSI"] = rsi_series(df["Close"], p["rsi_period"])
    df["ATR"] = atr_series(df,          p["atr_period"])
    df.dropna(inplace=True)
    if df.empty:
        return []

    trades, trade_id = [], 0

    for i in range(len(df) - 1):
        ts   = df.index[i]
        hour = ts.hour if hasattr(ts, "hour") else pd.Timestamp(ts).hour
        if not is_active_session(hour):
            continue

        rsi   = df["RSI"].iat[i]
        atr   = df["ATR"].iat[i]
        price = df["Close"].iat[i]

        if rsi < p["rsi_oversold"]:
            signal = "BUY"
        elif rsi > p["rsi_overbought"]:
            signal = "SELL"
        else:
            continue

        sl = price - p["sl_mult"] * atr if signal == "BUY" else price + p["sl_mult"] * atr
        tp = price + p["tp_mult"] * atr if signal == "BUY" else price - p["tp_mult"] * atr

        hit = _walk_forward(df, i, signal, price, sl, tp, p["lookahead"])
        if hit is None:
            continue

        result, pnl_pts, close_px, closed_at = hit
        trade_id += 1
        trades.append(_build_trade(trade_id, signal, price, sl, tp,
                                   result, pnl_pts, close_px, closed_at,
                                   ts, _session_for_hour(hour), "RSI"))
    return trades


def _simulate_breakout_momentum(df: pd.DataFrame, params: dict) -> list[dict]:
    """
    BREAKOUT MOMENTUM:
    BUY  when Close breaks above the N-bar high AND ATR ≥ median ATR * factor.
    SELL when Close breaks below the N-bar low  AND ATR ≥ median ATR * factor.
    Only during active sessions.
    """
    p = {**params}
    n_bars  = p.get("breakout_window", BREAKOUT_WINDOW)
    atr_fac = p.get("atr_momentum_factor", ATR_MOMENTUM_FACTOR)

    df = df.copy()
    df["ATR"]         = atr_series(df, p["atr_period"])
    df["HIGH_N"]      = df["High"].shift(1).rolling(n_bars).max()
    df["LOW_N"]       = df["Low"].shift(1).rolling(n_bars).min()
    df["ATR_MEDIAN"]  = df["ATR"].rolling(50).median()
    df.dropna(inplace=True)
    if df.empty:
        return []

    trades, trade_id = [], 0

    for i in range(len(df) - 1):
        ts   = df.index[i]
        hour = ts.hour if hasattr(ts, "hour") else pd.Timestamp(ts).hour
        if not is_active_session(hour):
            continue

        price      = df["Close"].iat[i]
        high_n     = df["HIGH_N"].iat[i]
        low_n      = df["LOW_N"].iat[i]
        atr        = df["ATR"].iat[i]
        atr_median = df["ATR_MEDIAN"].iat[i]

        # ATR momentum gate
        if atr < atr_fac * atr_median:
            continue

        if price > high_n:
            signal = "BUY"
        elif price < low_n:
            signal = "SELL"
        else:
            continue

        sl = price - p["sl_mult"] * atr if signal == "BUY" else price + p["sl_mult"] * atr
        tp = price + p["tp_mult"] * atr if signal == "BUY" else price - p["tp_mult"] * atr

        hit = _walk_forward(df, i, signal, price, sl, tp, p["lookahead"])
        if hit is None:
            continue

        result, pnl_pts, close_px, closed_at = hit
        trade_id += 1
        trades.append(_build_trade(trade_id, signal, price, sl, tp,
                                   result, pnl_pts, close_px, closed_at,
                                   ts, _session_for_hour(hour), "BREAKOUT"))
    return trades


def _simulate_combined(df: pd.DataFrame, params: dict) -> list[dict]:
    """
    COMBINED: EMA crossover + RSI confirmation + ATR sizing.
    This is the live bot strategy.
    BUY  when EMA_FAST > EMA_SLOW AND RSI < oversold.
    SELL when EMA_FAST < EMA_SLOW AND RSI > overbought.
    Only during active sessions.
    """
    p = {**params}
    df = df.copy()
    df["RSI"]      = rsi_series(df["Close"], p["rsi_period"])
    df["EMA_FAST"] = ema_series(df["Close"], p["ema_fast"])
    df["EMA_SLOW"] = ema_series(df["Close"], p["ema_slow"])
    df["ATR"]      = atr_series(df,          p["atr_period"])
    df.dropna(inplace=True)
    if df.empty:
        return []

    trades, trade_id = [], 0

    for i in range(len(df) - 1):
        ts   = df.index[i]
        hour = ts.hour if hasattr(ts, "hour") else pd.Timestamp(ts).hour
        if not is_active_session(hour):
            continue

        rsi      = df["RSI"].iat[i]
        ema_fast = df["EMA_FAST"].iat[i]
        ema_slow = df["EMA_SLOW"].iat[i]
        atr      = df["ATR"].iat[i]
        price    = df["Close"].iat[i]

        if ema_fast > ema_slow and rsi < p["rsi_oversold"]:
            signal = "BUY"
        elif ema_fast < ema_slow and rsi > p["rsi_overbought"]:
            signal = "SELL"
        else:
            continue

        sl = price - p["sl_mult"] * atr if signal == "BUY" else price + p["sl_mult"] * atr
        tp = price + p["tp_mult"] * atr if signal == "BUY" else price - p["tp_mult"] * atr

        hit = _walk_forward(df, i, signal, price, sl, tp, p["lookahead"])
        if hit is None:
            continue

        result, pnl_pts, close_px, closed_at = hit
        trade_id += 1
        trades.append(_build_trade(trade_id, signal, price, sl, tp,
                                   result, pnl_pts, close_px, closed_at,
                                   ts, _session_for_hour(hour), "COMBINED"))
    return trades


# ── Filter variants (for filter analysis) ─────────────────────────────────────

def _simulate_no_session_filter(df: pd.DataFrame, params: dict) -> list[dict]:
    """Combined strategy but ALL trading hours (no session gate)."""
    p = {**params}
    df = df.copy()
    df["RSI"]      = rsi_series(df["Close"], p["rsi_period"])
    df["EMA_FAST"] = ema_series(df["Close"], p["ema_fast"])
    df["EMA_SLOW"] = ema_series(df["Close"], p["ema_slow"])
    df["ATR"]      = atr_series(df,          p["atr_period"])
    df.dropna(inplace=True)

    trades, trade_id = [], 0
    for i in range(len(df) - 1):
        ts    = df.index[i]
        hour  = ts.hour if hasattr(ts, "hour") else pd.Timestamp(ts).hour
        rsi   = df["RSI"].iat[i]
        ef    = df["EMA_FAST"].iat[i]
        es    = df["EMA_SLOW"].iat[i]
        atr   = df["ATR"].iat[i]
        price = df["Close"].iat[i]

        if ef > es and rsi < p["rsi_oversold"]:
            signal = "BUY"
        elif ef < es and rsi > p["rsi_overbought"]:
            signal = "SELL"
        else:
            continue

        sl  = price - p["sl_mult"] * atr if signal == "BUY" else price + p["sl_mult"] * atr
        tp  = price + p["tp_mult"] * atr if signal == "BUY" else price - p["tp_mult"] * atr
        hit = _walk_forward(df, i, signal, price, sl, tp, p["lookahead"])
        if hit is None:
            continue

        result, pnl_pts, close_px, closed_at = hit
        trade_id += 1
        trades.append(_build_trade(trade_id, signal, price, sl, tp,
                                   result, pnl_pts, close_px, closed_at,
                                   ts, _session_for_hour(hour), "NO_SESSION"))
    return trades


def _simulate_atr_threshold(df: pd.DataFrame, params: dict) -> list[dict]:
    """Combined + requires ATR ≥ median ATR (high-volatility filter)."""
    p = {**params}
    df = df.copy()
    df["RSI"]        = rsi_series(df["Close"], p["rsi_period"])
    df["EMA_FAST"]   = ema_series(df["Close"], p["ema_fast"])
    df["EMA_SLOW"]   = ema_series(df["Close"], p["ema_slow"])
    df["ATR"]        = atr_series(df,          p["atr_period"])
    df["ATR_MEDIAN"] = df["ATR"].rolling(50).median()
    df.dropna(inplace=True)

    trades, trade_id = [], 0
    for i in range(len(df) - 1):
        ts    = df.index[i]
        hour  = ts.hour if hasattr(ts, "hour") else pd.Timestamp(ts).hour
        if not is_active_session(hour):
            continue
        rsi    = df["RSI"].iat[i]
        ef     = df["EMA_FAST"].iat[i]
        es     = df["EMA_SLOW"].iat[i]
        atr    = df["ATR"].iat[i]
        atr_m  = df["ATR_MEDIAN"].iat[i]
        price  = df["Close"].iat[i]

        if atr < ATR_MOMENTUM_FACTOR * atr_m:
            continue

        if ef > es and rsi < p["rsi_oversold"]:
            signal = "BUY"
        elif ef < es and rsi > p["rsi_overbought"]:
            signal = "SELL"
        else:
            continue

        sl  = price - p["sl_mult"] * atr if signal == "BUY" else price + p["sl_mult"] * atr
        tp  = price + p["tp_mult"] * atr if signal == "BUY" else price - p["tp_mult"] * atr
        hit = _walk_forward(df, i, signal, price, sl, tp, p["lookahead"])
        if hit is None:
            continue

        result, pnl_pts, close_px, closed_at = hit
        trade_id += 1
        trades.append(_build_trade(trade_id, signal, price, sl, tp,
                                   result, pnl_pts, close_px, closed_at,
                                   ts, _session_for_hour(hour), "ATR_FILTER"))
    return trades


def _simulate_london_only(df: pd.DataFrame, params: dict) -> list[dict]:
    """Combined but only London session (no NY)."""
    p = {**params}
    df = df.copy()
    df["RSI"]      = rsi_series(df["Close"], p["rsi_period"])
    df["EMA_FAST"] = ema_series(df["Close"], p["ema_fast"])
    df["EMA_SLOW"] = ema_series(df["Close"], p["ema_slow"])
    df["ATR"]      = atr_series(df,          p["atr_period"])
    df.dropna(inplace=True)

    trades, trade_id = [], 0
    for i in range(len(df) - 1):
        ts   = df.index[i]
        hour = ts.hour if hasattr(ts, "hour") else pd.Timestamp(ts).hour
        if not (LONDON_OPEN <= hour < LONDON_CLOSE):
            continue
        rsi   = df["RSI"].iat[i]
        ef    = df["EMA_FAST"].iat[i]
        es    = df["EMA_SLOW"].iat[i]
        atr   = df["ATR"].iat[i]
        price = df["Close"].iat[i]

        if ef > es and rsi < p["rsi_oversold"]:
            signal = "BUY"
        elif ef < es and rsi > p["rsi_overbought"]:
            signal = "SELL"
        else:
            continue

        sl  = price - p["sl_mult"] * atr if signal == "BUY" else price + p["sl_mult"] * atr
        tp  = price + p["tp_mult"] * atr if signal == "BUY" else price - p["tp_mult"] * atr
        hit = _walk_forward(df, i, signal, price, sl, tp, p["lookahead"])
        if hit is None:
            continue

        result, pnl_pts, close_px, closed_at = hit
        trade_id += 1
        trades.append(_build_trade(trade_id, signal, price, sl, tp,
                                   result, pnl_pts, close_px, closed_at,
                                   ts, _session_for_hour(hour), "LONDON_ONLY"))
    return trades


# ══════════════════════════════════════════════════════════════════════════════
# Analytics
# ══════════════════════════════════════════════════════════════════════════════

def _compute_metrics(trades: list[dict]) -> dict:
    """Compute all performance metrics for a list of trades."""
    if not trades:
        return {
            "total_trades": 0, "wins": 0, "losses": 0,
            "win_rate": 0.0, "net_pnl": 0.0, "gross_profit": 0.0,
            "gross_loss": 0.0, "profit_factor": 0.0, "expectancy": 0.0,
            "avg_win": 0.0, "avg_loss": 0.0, "avg_rr": 0.0,
            "max_drawdown_usd": 0.0, "max_drawdown_pct": 0.0,
            "sharpe_ratio": 0.0, "by_session": {}, "by_direction": {},
            "equity_curve": [],
        }

    wins   = [t for t in trades if t["result"] == "WIN"]
    losses = [t for t in trades if t["result"] == "LOSS"]
    total  = len(trades)

    pnls        = [t["pnl_usd"] for t in trades]
    gross_profit = sum(p for p in pnls if p > 0)
    gross_loss   = abs(sum(p for p in pnls if p < 0))
    net_pnl      = round(sum(pnls), 2)

    win_rate     = round(len(wins) / total * 100, 2) if total else 0.0
    profit_factor = round(gross_profit / gross_loss, 2) if gross_loss > 0 else (99.0 if gross_profit > 0 else 0.0)
    expectancy   = round(net_pnl / total, 2) if total else 0.0
    avg_win      = round(mean([t["pnl_usd"] for t in wins]),   2) if wins   else 0.0
    avg_loss     = round(mean([t["pnl_usd"] for t in losses]), 2) if losses else 0.0

    # Average R:R from SL/TP geometry
    rr_values = []
    for t in trades:
        try:
            entry = float(t.get("entry_price", 0))
            sl    = float(t.get("stop_loss",   0))
            tp    = float(t.get("take_profit", 0))
            sl_d  = abs(entry - sl)
            tp_d  = abs(entry - tp)
            if sl_d > 0:
                rr_values.append(tp_d / sl_d)
        except Exception:
            pass
    avg_rr = round(mean(rr_values), 2) if rr_values else round(TP_MULTIPLIER / SL_MULTIPLIER, 2)

    # Max drawdown
    equity = 0.0
    peak   = 0.0
    max_dd_usd = 0.0
    equity_curve = []
    for t in trades:
        equity += t["pnl_usd"]
        peak    = max(peak, equity)
        dd      = peak - equity
        max_dd_usd = max(max_dd_usd, dd)
        equity_curve.append({"t": t["opened_at"][:10], "equity": round(equity, 2)})

    max_dd_pct = round((max_dd_usd / peak * 100), 2) if peak > 0 else 0.0

    # Sharpe (annualised, assumes ~252 trading days, 1h candles)
    if len(pnls) > 1:
        try:
            mu    = mean(pnls)
            sigma = stdev(pnls)
            sharpe = round((mu / sigma) * (252 ** 0.5), 2) if sigma > 0 else 0.0
        except Exception:
            sharpe = 0.0
    else:
        sharpe = 0.0

    # By session
    session_data: dict = {}
    for t in trades:
        s = t["session"]
        if s not in session_data:
            session_data[s] = {"trades": 0, "wins": 0, "losses": 0, "pnl": 0.0}
        session_data[s]["trades"] += 1
        session_data[s]["pnl"]    = round(session_data[s]["pnl"] + t["pnl_usd"], 2)
        if t["result"] == "WIN":
            session_data[s]["wins"] += 1
        else:
            session_data[s]["losses"] += 1
    for s, d in session_data.items():
        d["win_rate"] = round(d["wins"] / d["trades"] * 100, 2) if d["trades"] else 0.0

    # By direction
    direction_data: dict = {}
    for t in trades:
        sig = t["signal"]
        if sig not in direction_data:
            direction_data[sig] = {"trades": 0, "wins": 0, "losses": 0, "pnl": 0.0}
        direction_data[sig]["trades"] += 1
        direction_data[sig]["pnl"]    = round(direction_data[sig]["pnl"] + t["pnl_usd"], 2)
        if t["result"] == "WIN":
            direction_data[sig]["wins"] += 1
        else:
            direction_data[sig]["losses"] += 1
    for sig, d in direction_data.items():
        d["win_rate"] = round(d["wins"] / d["trades"] * 100, 2) if d["trades"] else 0.0

    # Best session
    best_session = max(session_data.items(), key=lambda x: x[1]["pnl"])[0] if session_data else "—"

    return {
        "total_trades":     total,
        "wins":             len(wins),
        "losses":           len(losses),
        "win_rate":         win_rate,
        "net_pnl":          net_pnl,
        "gross_profit":     round(gross_profit, 2),
        "gross_loss":       round(gross_loss, 2),
        "profit_factor":    profit_factor,
        "expectancy":       expectancy,
        "avg_win":          avg_win,
        "avg_loss":         avg_loss,
        "avg_rr":           avg_rr,
        "max_drawdown_usd": round(max_dd_usd, 2),
        "max_drawdown_pct": max_dd_pct,
        "sharpe_ratio":     sharpe,
        "best_session":     best_session,
        "by_session":       session_data,
        "by_direction":     direction_data,
        "equity_curve":     equity_curve,
    }


# ══════════════════════════════════════════════════════════════════════════════
# Main runner
# ══════════════════════════════════════════════════════════════════════════════

STRATEGY_DEFS = [
    {
        "key":         "EMA_TREND",
        "label":       "EMA Trend",
        "description": "EMA crossover signal. Buys when fast EMA crosses above slow EMA, sells on cross below. No RSI gate.",
        "fn":          _simulate_ema_trend,
    },
    {
        "key":         "RSI",
        "label":       "RSI Only",
        "description": "RSI overbought/oversold signals. Buys when RSI < oversold, sells when RSI > overbought. No EMA gate.",
        "fn":          _simulate_rsi_only,
    },
    {
        "key":         "BREAKOUT",
        "label":       "Breakout Momentum",
        "description": f"Price breaks above/below {BREAKOUT_WINDOW}-bar high/low with ATR momentum confirmation. Pure breakout logic.",
        "fn":          _simulate_breakout_momentum,
    },
    {
        "key":         "COMBINED",
        "label":       "Combined (Live Bot)",
        "description": "EMA crossover + RSI confirmation + ATR sizing. The live bot strategy.",
        "fn":          _simulate_combined,
    },
]

FILTER_DEFS = [
    {
        "key":         "COMBINED",
        "filter_name": "Combined (Baseline)",
        "description": "EMA + RSI + Session filter. All filters active.",
        "fn":          _simulate_combined,
    },
    {
        "key":         "NO_SESSION",
        "filter_name": "No Session Filter",
        "description": "EMA + RSI signals but trades all hours (removes London/NY gate).",
        "fn":          _simulate_no_session_filter,
    },
    {
        "key":         "RSI_ONLY",
        "filter_name": "EMA Filter Removed",
        "description": "RSI-only signals during active sessions (removes EMA gate).",
        "fn":          _simulate_rsi_only,
    },
    {
        "key":         "EMA_TREND",
        "filter_name": "RSI Filter Removed",
        "description": "EMA crossover during active sessions (removes RSI gate).",
        "fn":          _simulate_ema_trend,
    },
    {
        "key":         "ATR_FILTER",
        "filter_name": "+ ATR Momentum Filter",
        "description": "Combined + ATR must exceed median ATR (high-volatility gate).",
        "fn":          _simulate_atr_threshold,
    },
    {
        "key":         "LONDON_ONLY",
        "filter_name": "London Session Only",
        "description": "Combined strategy, restricted to London session only.",
        "fn":          _simulate_london_only,
    },
]


def run_pro_backtest(interval: str = BACKTEST_INTERVAL,
                     period: str   = BACKTEST_PERIOD,
                     out_file: str = "trades/pro_backtest_result.json",
                     verbose: bool = True) -> dict:
    """Run all 4 strategies, compute metrics, build rankings & filter analysis."""

    def _log(msg: str):
        if verbose:
            print(msg, file=sys.stderr)

    _log(f"[pro_backtest] Fetching {period} of {interval} XAUUSD data...")
    data = fetch_ohlcv(interval, period)

    if data.empty:
        result = {
            "status": "error",
            "error":  "Failed to fetch historical data. Set TWELVEDATA_API_KEY or ALPHAVANTAGE_API_KEY.",
        }
        _save(result, out_file, [])
        return result

    n_candles  = len(data)
    data_from  = str(data.index[0])[:10]
    data_to    = str(data.index[-1])[:10]
    _log(f"[pro_backtest] {n_candles} candles from {data_from} to {data_to}")

    base_params = {
        "rsi_period": RSI_PERIOD,
        "atr_period": ATR_PERIOD,
        "ema_fast":   EMA_FAST,
        "ema_slow":   EMA_SLOW,
        "rsi_oversold":   RSI_OVERSOLD,
        "rsi_overbought": RSI_OVERBOUGHT,
        "sl_mult":    SL_MULTIPLIER,
        "tp_mult":    TP_MULTIPLIER,
        "lookahead":  BACKTEST_LOOKAHEAD,
        "lot":        BACKTEST_LOT,
    }

    # ── Run all strategies ──────────────────────────────────────────────────
    strategy_results = []
    all_trades: list[dict] = []

    for sdef in STRATEGY_DEFS:
        _log(f"[pro_backtest] Running {sdef['key']}...")
        try:
            trades  = sdef["fn"](data, base_params.copy())
            metrics = _compute_metrics(trades)
        except Exception as e:
            _log(f"[pro_backtest] ERROR in {sdef['key']}: {e}")
            trades  = []
            metrics = _compute_metrics([])

        all_trades.extend(trades)
        strategy_results.append({
            "key":         sdef["key"],
            "label":       sdef["label"],
            "description": sdef["description"],
            "params":      {k: v for k, v in base_params.items() if k not in ("lot",)},
            **metrics,
        })
        _log(f"[pro_backtest]   → {metrics['total_trades']} trades, "
             f"WR={metrics['win_rate']}%, PnL=${metrics['net_pnl']}, "
             f"PF={metrics['profit_factor']}")

    # ── Rankings ────────────────────────────────────────────────────────────
    ranked = sorted(
        strategy_results,
        key=lambda s: (s["profit_factor"], s["win_rate"], s["net_pnl"]),
        reverse=True,
    )
    rankings = [
        {
            "rank":             i + 1,
            "key":              s["key"],
            "label":            s["label"],
            "profit_factor":    s["profit_factor"],
            "win_rate":         s["win_rate"],
            "net_pnl":          s["net_pnl"],
            "total_trades":     s["total_trades"],
            "max_drawdown_usd": s["max_drawdown_usd"],
            "avg_rr":           s["avg_rr"],
            "sharpe_ratio":     s["sharpe_ratio"],
        }
        for i, s in enumerate(ranked)
    ]

    best_key     = ranked[0]["key"] if ranked else "COMBINED"
    best_session = ranked[0].get("best_session", "London") if ranked else "London"

    # ── Filter analysis ─────────────────────────────────────────────────────
    _log("[pro_backtest] Running filter analysis...")
    filter_results = []
    baseline_metrics: dict = {}

    for fdef in FILTER_DEFS:
        try:
            trades  = fdef["fn"](data, base_params.copy())
            metrics = _compute_metrics(trades)
        except Exception as e:
            _log(f"[pro_backtest] FILTER ERROR {fdef['key']}: {e}")
            metrics = _compute_metrics([])

        if fdef["key"] == "COMBINED":
            baseline_metrics = metrics

        filter_results.append({
            "filter_name":    fdef["filter_name"],
            "key":            fdef["key"],
            "description":    fdef["description"],
            "total_trades":   metrics["total_trades"],
            "win_rate":       metrics["win_rate"],
            "net_pnl":        metrics["net_pnl"],
            "profit_factor":  metrics["profit_factor"],
            "max_drawdown_usd": metrics["max_drawdown_usd"],
            "sharpe_ratio":   metrics["sharpe_ratio"],
        })
        _log(f"[pro_backtest]   {fdef['filter_name']}: "
             f"{metrics['total_trades']} trades, WR={metrics['win_rate']}%, PF={metrics['profit_factor']}")

    # Add deltas vs baseline
    for fr in filter_results:
        fr["delta_win_rate"]     = round(fr["win_rate"]     - baseline_metrics.get("win_rate",     0), 2)
        fr["delta_pnl"]          = round(fr["net_pnl"]      - baseline_metrics.get("net_pnl",      0), 2)
        fr["delta_profit_factor"] = round(fr["profit_factor"] - baseline_metrics.get("profit_factor", 0), 2)

    # ── Build result ─────────────────────────────────────────────────────────
    result = {
        "status":        "complete",
        "completed_at":  datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "params": {
            "interval": interval,
            "period":   period,
            **{k: v for k, v in base_params.items() if k not in ("lot",)},
        },
        "data_candles": n_candles,
        "data_from":    data_from,
        "data_to":      data_to,
        "best_strategy": best_key,
        "best_session":  best_session,
        "strategies":    strategy_results,
        "rankings":      rankings,
        "filter_analysis": filter_results,
    }

    _save(result, out_file, all_trades)
    _log(f"[pro_backtest] Done. Results saved to {out_file}")
    return result


def _save(result: dict, out_file: str, all_trades: list[dict]):
    """Write JSON result and CSV trade log."""
    out_path = Path(out_file)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with open(out_path, "w") as f:
        json.dump(result, f, indent=2)

    # CSV trade log
    csv_path = out_path.with_suffix(".csv")
    if all_trades:
        fieldnames = ["id", "strategy", "signal", "session",
                      "entry_price", "stop_loss", "take_profit",
                      "close_price", "pnl_usd", "result",
                      "opened_at", "closed_at"]
        with open(csv_path, "w", newline="") as cf:
            writer = csv.DictWriter(cf, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(all_trades)


# ── CLI ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Professional XAUUSD Backtester")
    parser.add_argument("--interval", default=BACKTEST_INTERVAL, help="Candle interval (e.g. 1h)")
    parser.add_argument("--period",   default=BACKTEST_PERIOD,   help="Lookback period (e.g. 6mo)")
    parser.add_argument("--out",      default="trades/pro_backtest_result.json")
    args = parser.parse_args()

    result = run_pro_backtest(interval=args.interval, period=args.period,
                              out_file=args.out, verbose=True)
    print(json.dumps(result, indent=2))
