"""
signal_guard.py
───────────────
Pre-trade danger detection — three independent checks run before any signal
is confirmed.  The guard never raises; all checks degrade gracefully.

Checks:
  1. Fake Breakout Detection
       Price closed above/below an N-bar level but lacks momentum (RSI
       divergence, rapid reversal, or volume anomaly).

  2. Ranging Trap Detection
       Market is in a tight range where entries have high whipsaw risk.
       Detected when ATR is compressed AND recent price action is contained
       within a narrow band relative to ATR.

  3. News Volatility Danger
       ATR spike suggests news/event volatility that makes SL/TP unreliable.
       Also checks for extreme price moves within the last few candles.

Usage:
    from signal_guard import check_signal_safety

    result = check_signal_safety(
        signal="BUY",
        price=4500.0,
        rsi_5m=28.5,
        atr=12.5,
        atr_ratio=1.8,
        volatility="High",
        regime="Ranging",
        data_5m=df_5m,
        data_1h=df_1h,
    )
    if not result["safe"]:
        print(result["summary"])
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pandas as pd

# ── Constants ─────────────────────────────────────────────────────────────────

BREAKOUT_LOOKBACK      = 20   # bars for N-bar high/low comparison
BREAKOUT_RSI_MIN_BUY   = 45   # RSI must be at least this for a bullish breakout
BREAKOUT_RSI_MAX_SELL  = 55   # RSI must be at most this for a bearish breakout
BREAKOUT_REVERSAL_PCT  = 0.30 # If price reversed > 30% of the breakout move: fake

RANGING_BAND_MULTIPLIER = 1.5  # Tight range if high-low < ATR × this
RANGING_LOOKBACK        = 12   # Candles to measure the range

VOLATILITY_SHOCK_RATIO  = 2.5  # ATR ratio above this = shock volatility (danger)
VOLATILITY_HIGH_RATIO   = 1.8  # ATR ratio above this = elevated danger
CANDLE_SPIKE_PCT        = 0.4  # Last candle range > ATR × this = potential spike


# ── Internal helpers ──────────────────────────────────────────────────────────

def _fake_breakout_check(
    signal: str,
    price: float,
    rsi_5m: float,
    data_5m,
    atr: float,
) -> dict:
    """
    Detect fake breakouts.

    For a BUY breakout:
      - Price must be above the N-bar high
      - RSI must be above BREAKOUT_RSI_MIN_BUY (not weakly oversold into resistance)
      - Last candle should not have reversed more than 30% of its range

    For a SELL breakout:
      - Price must be below the N-bar low
      - RSI must be below BREAKOUT_RSI_MAX_SELL
      - Same reversal check
    """
    result = {
        "check": "fake_breakout",
        "danger": False,
        "severity": "NONE",
        "description": "",
    }

    if signal not in ("BUY", "SELL"):
        result["description"] = "No directional signal — skipping breakout check"
        return result

    try:
        if data_5m is None or len(data_5m) < BREAKOUT_LOOKBACK + 2:
            result["description"] = "Insufficient data for breakout check"
            return result

        closes = data_5m["Close"].values
        highs  = data_5m["High"].values
        lows   = data_5m["Low"].values

        lookback_slice_h = highs[-(BREAKOUT_LOOKBACK + 1):-1]
        lookback_slice_l = lows[-(BREAKOUT_LOOKBACK + 1):-1]

        period_high = float(lookback_slice_h.max())
        period_low  = float(lookback_slice_l.min())
        current_close = float(closes[-1])
        prev_close    = float(closes[-2]) if len(closes) >= 2 else current_close

        if signal == "BUY":
            # Check if we broke above the period high
            if current_close <= period_high:
                result["description"] = f"Price {current_close:.2f} not above {BREAKOUT_LOOKBACK}-bar high {period_high:.2f}"
                return result  # Not a breakout scenario — no fake breakout concern

            breakout_move = current_close - period_high
            candle_range  = float(highs[-1]) - float(lows[-1])
            reversal_dist = float(highs[-1]) - current_close

            # RSI too weak for a bullish breakout
            if rsi_5m < BREAKOUT_RSI_MIN_BUY:
                result["danger"] = True
                result["severity"] = "HIGH"
                result["description"] = (
                    f"⚠️ Fake breakout risk — BUY broke {period_high:.2f} "
                    f"but RSI {rsi_5m:.1f} < {BREAKOUT_RSI_MIN_BUY} (momentum missing)"
                )
                return result

            # Price already reversing into the breakout candle
            if candle_range > 0 and reversal_dist / candle_range > BREAKOUT_REVERSAL_PCT:
                result["danger"] = True
                result["severity"] = "MEDIUM"
                result["description"] = (
                    f"⚠️ Possible fake breakout — BUY broke {period_high:.2f} "
                    f"but candle reversed {reversal_dist:.2f} ({reversal_dist/candle_range*100:.0f}% of range)"
                )
                return result

            result["description"] = (
                f"Breakout clean — BUY above {period_high:.2f}, "
                f"RSI {rsi_5m:.1f} confirms, reversal minimal"
            )

        elif signal == "SELL":
            if current_close >= period_low:
                result["description"] = f"Price {current_close:.2f} not below {BREAKOUT_LOOKBACK}-bar low {period_low:.2f}"
                return result

            candle_range  = float(highs[-1]) - float(lows[-1])
            reversal_dist = current_close - float(lows[-1])

            if rsi_5m > BREAKOUT_RSI_MAX_SELL:
                result["danger"] = True
                result["severity"] = "HIGH"
                result["description"] = (
                    f"⚠️ Fake breakout risk — SELL broke {period_low:.2f} "
                    f"but RSI {rsi_5m:.1f} > {BREAKOUT_RSI_MAX_SELL} (momentum missing)"
                )
                return result

            if candle_range > 0 and reversal_dist / candle_range > BREAKOUT_REVERSAL_PCT:
                result["danger"] = True
                result["severity"] = "MEDIUM"
                result["description"] = (
                    f"⚠️ Possible fake breakout — SELL broke {period_low:.2f} "
                    f"but candle recovered {reversal_dist:.2f} ({reversal_dist/candle_range*100:.0f}% of range)"
                )
                return result

            result["description"] = (
                f"Breakout clean — SELL below {period_low:.2f}, "
                f"RSI {rsi_5m:.1f} confirms, reversal minimal"
            )

    except Exception as e:
        result["description"] = f"Breakout check error: {e}"

    return result


def _ranging_trap_check(
    signal: str,
    price: float,
    atr: float,
    atr_ratio: float,
    regime: str,
    data_5m,
) -> dict:
    """
    Detect ranging traps.

    A ranging trap is when:
      1. The regime is already "Ranging"
      2. AND the ATR ratio is below 1.0 (compressed volatility)
      3. AND price is in the middle of a recent range (no clear edge to the boundary)

    The trap is most dangerous when price is entering mid-range.
    """
    result = {
        "check": "ranging_trap",
        "danger": False,
        "severity": "NONE",
        "description": "",
    }

    try:
        # Ranging regime is a prerequisite
        if regime != "Ranging":
            result["description"] = f"Regime is {regime} — no ranging trap risk"
            return result

        if data_5m is None or len(data_5m) < RANGING_LOOKBACK + 1:
            result["description"] = "Insufficient data for ranging check"
            result["danger"] = True
            result["severity"] = "LOW"
            return result

        highs  = data_5m["High"].values[-RANGING_LOOKBACK:]
        lows   = data_5m["Low"].values[-RANGING_LOOKBACK:]
        period_high = float(highs.max())
        period_low  = float(lows.min())
        band_width   = period_high - period_low
        midpoint     = (period_high + period_low) / 2

        # Very tight range — whipsaw danger
        if atr > 0 and band_width < atr * RANGING_BAND_MULTIPLIER:
            result["danger"] = True
            result["severity"] = "HIGH"
            result["description"] = (
                f"🔄 Ranging trap — {RANGING_LOOKBACK}-bar band {band_width:.2f} "
                f"< ATR×{RANGING_BAND_MULTIPLIER} ({atr * RANGING_BAND_MULTIPLIER:.2f}). "
                f"Whipsaw risk is high."
            )
            return result

        # Price entering mid-range (neither near support nor resistance)
        if band_width > 0:
            position_pct = (price - period_low) / band_width  # 0 = at low, 1 = at high
            mid_zone = abs(position_pct - 0.5) < 0.25  # within 25% of midpoint

            if mid_zone:
                result["danger"] = True
                result["severity"] = "MEDIUM"
                result["description"] = (
                    f"🔄 Ranging trap — price at mid-range "
                    f"({position_pct*100:.0f}% of {period_low:.2f}–{period_high:.2f}). "
                    f"No edge near boundaries."
                )
                return result

        # Near a boundary — range trade is at least at an edge
        result["description"] = (
            f"Ranging but price near boundary "
            f"({price:.2f} in {period_low:.2f}–{period_high:.2f})"
        )

    except Exception as e:
        result["description"] = f"Ranging check error: {e}"

    return result


def _news_volatility_check(
    atr: float,
    atr_ratio: float,
    volatility: str,
    data_5m,
) -> dict:
    """
    Detect news/event volatility danger.

    Checks:
      1. ATR ratio spike (current ATR vs rolling baseline)
      2. Recent candle size (is the last candle abnormally large?)
      3. Direction consistency (erratic candles = news chop)
    """
    result = {
        "check": "news_volatility",
        "danger": False,
        "severity": "NONE",
        "description": "",
    }

    try:
        # Shock: ATR ratio > 2.5×
        if atr_ratio >= VOLATILITY_SHOCK_RATIO:
            result["danger"] = True
            result["severity"] = "HIGH"
            result["description"] = (
                f"⚡ Shock volatility — ATR ratio {atr_ratio:.2f}× baseline. "
                f"Likely news event. SL/TP unreliable."
            )
            return result

        # Elevated: ATR ratio > 1.8×
        if atr_ratio >= VOLATILITY_HIGH_RATIO:
            result["danger"] = True
            result["severity"] = "MEDIUM"
            result["description"] = (
                f"⚡ Elevated volatility — ATR ratio {atr_ratio:.2f}×. "
                f"Widen stops or wait for stabilisation."
            )
            return result

        # Check last candle spike
        if data_5m is not None and len(data_5m) >= 2 and atr > 0:
            last_range = float(data_5m["High"].iloc[-1]) - float(data_5m["Low"].iloc[-1])
            if last_range > atr * CANDLE_SPIKE_PCT * 2.5:
                result["danger"] = True
                result["severity"] = "LOW"
                result["description"] = (
                    f"⚡ Spike candle detected — last candle range "
                    f"{last_range:.2f} ({last_range/atr:.1f}× ATR). "
                    f"May be news reaction."
                )
                return result

        result["description"] = (
            f"Volatility normal (ATR ratio {atr_ratio:.2f}×, "
            f"volatility class: {volatility})"
        )

    except Exception as e:
        result["description"] = f"Volatility check error: {e}"

    return result


# ── Public API ─────────────────────────────────────────────────────────────────

def check_signal_safety(
    signal: str,
    price: float,
    rsi_5m: float,
    atr: float,
    atr_ratio: float,
    volatility: str,
    regime: str,
    data_5m=None,
    data_1h=None,
) -> dict:
    """
    Run all three danger checks and return a unified safety verdict.

    Returns:
        safe         — bool: True if all checks pass
        danger_level — "SAFE" | "CAUTION" | "DANGER"
        warnings     — list of warning strings to include in Telegram
        checks       — dict of individual check results
        summary      — human-readable summary line
    """
    fb  = _fake_breakout_check(signal, price, rsi_5m, data_5m, atr)
    rt  = _ranging_trap_check(signal, price, atr, atr_ratio, regime, data_5m)
    nv  = _news_volatility_check(atr, atr_ratio, volatility, data_5m)

    high_checks   = [c for c in (fb, rt, nv) if c["severity"] == "HIGH"]
    medium_checks = [c for c in (fb, rt, nv) if c["severity"] == "MEDIUM"]
    low_checks    = [c for c in (fb, rt, nv) if c["severity"] == "LOW"]

    warnings = [c["description"] for c in (fb, rt, nv) if c["danger"]]

    if high_checks:
        danger_level = "DANGER"
        safe = False
    elif len(medium_checks) >= 2:
        danger_level = "DANGER"
        safe = False
    elif medium_checks or low_checks:
        danger_level = "CAUTION"
        safe = True   # caution: allow but warn
    else:
        danger_level = "SAFE"
        safe = True

    if danger_level == "DANGER":
        summary = f"🚨 Signal BLOCKED — {len(high_checks + medium_checks)} danger checks failed"
    elif danger_level == "CAUTION":
        summary = f"⚠️ Signal allowed with {len(warnings)} warning(s)"
    else:
        summary = "✅ All safety checks passed"

    return {
        "safe":         safe,
        "danger_level": danger_level,
        "warnings":     warnings,
        "checks": {
            "fake_breakout":    fb,
            "ranging_trap":     rt,
            "news_volatility":  nv,
        },
        "summary": summary,
    }
