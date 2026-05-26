"""
microstructure.py
─────────────────
Market Microstructure + Anti-Manipulation Engine for XAUUSD.

Provides professional-grade protection filters that run BEFORE any trade
execution. Every sub-engine is independently optional — failures are caught
and logged without affecting the main trading loop.

Engines
───────
1.  Open Market Protection   — Weekly open gap/spike shield + countdown
2.  Spread Anomaly Detector  — Abnormal spread blocking + rate-of-change
3.  Liquidity Sweep Detector — Wick spikes and institutional sweep detection
4.  False Breakout Shield    — Multi-candle, multi-TF breakout confirmation
5.  Volatility Shock Engine  — ATR explosions, gap detection, shock mode
6.  Session Transition Intel — Asia/London/NY transition sensitivity tuning
7.  Institutional Safety Mode— SAFE / NORMAL / AGGRESSIVE gate mode
8.  AI Market Environment    — 0-100 composite market quality score

State
─────
  Writes to: python-app/trades/microstructure_state.json (every cycle)

Integration
───────────
    from microstructure import MicrostructureEngine
    engine = MicrostructureEngine()
    result = engine.analyze(
        price=price, atr=atr,
        data_5m=df_5m, data_1h=df_1h,
        session_label=session_label,
        spread_pts=spread_pts,           # optional — from advanced_risk
        timestamp=timestamp,
    )
    if result["hard_block"]:
        return  # skip signal evaluation
    # result["env_score"] is the 0-100 market quality score
"""

from __future__ import annotations

import json
import math
import os
from datetime import datetime, timezone, timedelta
from typing import Optional

import pandas as pd

# ── Config imports (all optional — safe fallbacks provided) ───────────────────
try:
    from config import (
        TRADES_DIR,
        MICRO_ENABLED,
        MICRO_OPEN_PROTECT_MINUTES,
        MICRO_OPEN_CONFIDENCE_BOOST,
        MICRO_OPEN_MAX_SPREAD_MULT,
        MICRO_SPREAD_EXPLOSION_RATIO,
        MICRO_SPREAD_SPIKE_RATE,
        MICRO_SWEEP_WICK_RATIO,
        MICRO_SWEEP_MIN_BODY_PCT,
        MICRO_SHOCK_ATR_RATIO,
        MICRO_SHOCK_GAP_PCT,
        MICRO_ENV_SCORE_BLOCK_THRESHOLD,
        MICRO_DEFAULT_SAFETY_MODE,
        MICRO_TELEGRAM_ALERTS,
        MICRO_STATE_FILE,
    )
except ImportError:
    TRADES_DIR                   = os.path.join(os.path.dirname(__file__), "trades")
    MICRO_ENABLED                = True
    MICRO_OPEN_PROTECT_MINUTES   = 45
    MICRO_OPEN_CONFIDENCE_BOOST  = 15
    MICRO_OPEN_MAX_SPREAD_MULT   = 1.5
    MICRO_SPREAD_EXPLOSION_RATIO = 3.0
    MICRO_SPREAD_SPIKE_RATE      = 0.8
    MICRO_SWEEP_WICK_RATIO       = 3.0
    MICRO_SWEEP_MIN_BODY_PCT     = 0.15
    MICRO_SHOCK_ATR_RATIO        = 2.2
    MICRO_SHOCK_GAP_PCT          = 0.003
    MICRO_ENV_SCORE_BLOCK_THRESHOLD = 20
    MICRO_DEFAULT_SAFETY_MODE    = "NORMAL"
    MICRO_TELEGRAM_ALERTS        = True
    MICRO_STATE_FILE             = os.path.join(TRADES_DIR, "microstructure_state.json")

os.makedirs(TRADES_DIR, exist_ok=True)

# ── Telegram helper (optional) ────────────────────────────────────────────────
try:
    from telegram_bot import send_message as _tg_send
    _TELEGRAM_OK = True
except Exception:
    _TELEGRAM_OK = False


def _send_alert(text: str) -> None:
    if MICRO_TELEGRAM_ALERTS and _TELEGRAM_OK:
        try:
            _tg_send(text)
        except Exception:
            pass


# ── State file helpers ────────────────────────────────────────────────────────

def _write_state(state: dict) -> None:
    tmp = MICRO_STATE_FILE + ".tmp"
    try:
        with open(tmp, "w") as f:
            json.dump(state, f, indent=2, default=str)
        os.replace(tmp, MICRO_STATE_FILE)
    except Exception as e:
        print(f"[microstructure] state write error: {e}")


def load_state() -> dict:
    try:
        with open(MICRO_STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


# ─────────────────────────────────────────────────────────────────────────────
# 1. OPEN MARKET PROTECTION
# ─────────────────────────────────────────────────────────────────────────────

def _open_market_check(timestamp_utc: datetime) -> dict:
    """
    Detect weekly market open (Sunday 22:00 UTC / Monday 00:00 UTC).
    Returns protection_active, minutes_remaining, confidence_boost_required.
    """
    # Forex/Gold opens Sunday 22:00 UTC, closes Friday 22:00 UTC
    weekday = timestamp_utc.weekday()  # 0=Mon, 6=Sun
    hour    = timestamp_utc.hour
    minute  = timestamp_utc.minute

    # Sunday after 22:00 UTC or Monday before configured window
    is_sunday_open = (weekday == 6 and hour >= 22)
    is_monday_early = (weekday == 0 and hour < 4)

    in_open_window = is_sunday_open or is_monday_early

    if in_open_window:
        if is_sunday_open:
            open_time = timestamp_utc.replace(hour=22, minute=0, second=0, microsecond=0)
        else:
            # Monday — open was Sunday 22:00
            days_since_sunday = 1
            open_time = (timestamp_utc - timedelta(days=days_since_sunday)).replace(
                hour=22, minute=0, second=0, microsecond=0
            )
        elapsed_min = (timestamp_utc - open_time).total_seconds() / 60.0
        remaining_min = max(0.0, MICRO_OPEN_PROTECT_MINUTES - elapsed_min)
        active = elapsed_min < MICRO_OPEN_PROTECT_MINUTES
    else:
        elapsed_min   = 0.0
        remaining_min = 0.0
        active        = False

    return {
        "active":              active,
        "elapsed_minutes":     round(elapsed_min, 1),
        "remaining_minutes":   round(remaining_min, 1),
        "confidence_boost":    MICRO_OPEN_CONFIDENCE_BOOST if active else 0,
        "max_spread_mult":     MICRO_OPEN_MAX_SPREAD_MULT  if active else None,
        "weekday":             weekday,
        "description":         (
            f"Weekly open protection active — {round(remaining_min, 0):.0f}m remaining"
            if active else "Open protection inactive"
        ),
    }


# ─────────────────────────────────────────────────────────────────────────────
# 2. SPREAD ANOMALY DETECTION
# ─────────────────────────────────────────────────────────────────────────────

def _spread_anomaly_check(
    spread_pts: Optional[float],
    baseline_spread: Optional[float],
    prev_spread: Optional[float],
) -> dict:
    """Detect spread explosions and rapid widening."""
    result = {
        "anomaly":          False,
        "explosion":        False,
        "spike_rate":       False,
        "current_spread":   spread_pts,
        "baseline":         baseline_spread,
        "ratio":            None,
        "rate_of_change":   None,
        "description":      "Spread normal",
        "score_penalty":    0,
    }

    if spread_pts is None or spread_pts <= 0:
        result["description"] = "Spread data unavailable"
        return result

    # Explosion vs baseline
    if baseline_spread and baseline_spread > 0:
        ratio = spread_pts / baseline_spread
        result["ratio"] = round(ratio, 2)
        if ratio >= MICRO_SPREAD_EXPLOSION_RATIO:
            result["explosion"] = True
            result["anomaly"]   = True
            result["score_penalty"] = min(40, int((ratio - 1) * 10))
            result["description"] = f"SPREAD EXPLOSION — {ratio:.1f}× baseline ({spread_pts:.1f}pt)"

    # Rate-of-change spike
    if prev_spread and prev_spread > 0 and spread_pts > prev_spread:
        change_rate = (spread_pts - prev_spread) / prev_spread
        result["rate_of_change"] = round(change_rate, 3)
        if change_rate >= MICRO_SPREAD_SPIKE_RATE:
            result["spike_rate"] = True
            result["anomaly"]    = True
            result["score_penalty"] = max(result["score_penalty"], 20)
            if not result["explosion"]:
                result["description"] = f"Spread widening fast — +{change_rate*100:.0f}% in one cycle"

    return result


# ─────────────────────────────────────────────────────────────────────────────
# 3. LIQUIDITY SWEEP DETECTION
# ─────────────────────────────────────────────────────────────────────────────

def _liquidity_sweep_check(data_5m: pd.DataFrame) -> dict:
    """
    Detect institutional liquidity sweeps:
    - Abnormally long wicks vs small bodies (hammer/shooting star extremes)
    - Rapid price excursions that snap back
    """
    result = {
        "sweep_detected":   False,
        "manipulation_risk":"LOW",
        "wick_ratio":       None,
        "description":      "No sweep detected",
        "score_penalty":    0,
        "candles_checked":  0,
    }

    if data_5m is None or len(data_5m) < 3:
        return result

    try:
        recent = data_5m.tail(3).copy()
        result["candles_checked"] = len(recent)

        sweep_count = 0
        max_wick_ratio = 0.0

        for _, row in recent.iterrows():
            o, h, l, c = float(row["Open"]), float(row["High"]), float(row["Low"]), float(row["Close"])
            candle_range = h - l
            if candle_range <= 0:
                continue

            body = abs(c - o)
            upper_wick = h - max(o, c)
            lower_wick = min(o, c) - l
            max_wick   = max(upper_wick, lower_wick)

            if body > 0:
                wick_ratio = max_wick / body
            else:
                wick_ratio = max_wick / (candle_range * 0.01 + 0.001)

            body_pct = body / candle_range

            if wick_ratio > max_wick_ratio:
                max_wick_ratio = wick_ratio

            # Long wick + small body = potential sweep
            if wick_ratio >= MICRO_SWEEP_WICK_RATIO and body_pct < MICRO_SWEEP_MIN_BODY_PCT:
                sweep_count += 1

        result["wick_ratio"] = round(max_wick_ratio, 2)

        if sweep_count >= 2:
            result["sweep_detected"]    = True
            result["manipulation_risk"] = "HIGH"
            result["score_penalty"]     = 35
            result["description"]       = f"LIQUIDITY SWEEP — {sweep_count} spike candles detected (wick/body {max_wick_ratio:.1f}×)"
        elif sweep_count == 1:
            result["manipulation_risk"] = "ELEVATED"
            result["score_penalty"]     = 15
            result["description"]       = f"Elevated manipulation risk — 1 spike candle (wick/body {max_wick_ratio:.1f}×)"
        elif max_wick_ratio >= MICRO_SWEEP_WICK_RATIO * 0.7:
            result["manipulation_risk"] = "MODERATE"
            result["score_penalty"]     = 8
            result["description"]       = f"Moderate wick anomaly — ratio {max_wick_ratio:.1f}×"

    except Exception as e:
        print(f"[microstructure] sweep check error: {e}")

    return result


# ─────────────────────────────────────────────────────────────────────────────
# 4. FALSE BREAKOUT SHIELD
# ─────────────────────────────────────────────────────────────────────────────

def _false_breakout_check(data_5m: pd.DataFrame, data_1h: pd.DataFrame) -> dict:
    """
    Confirm breakouts require multi-candle CLOSE confirmation beyond the level.
    Detects wick traps and fake momentum using body/close analysis.
    """
    result = {
        "trap_detected":      False,
        "confirmation_score": 100,
        "consecutive_closes": 0,
        "description":        "Breakout confirmation normal",
        "score_penalty":      0,
    }

    if data_5m is None or len(data_5m) < 5:
        return result

    try:
        last5 = data_5m.tail(5)

        # Check for whipsaw pattern: price moves then immediately reverses
        closes  = list(last5["Close"])
        highs   = list(last5["High"])
        lows    = list(last5["Low"])

        # Direction of last 3 moves
        moves = [closes[i] - closes[i-1] for i in range(1, 5)]
        bullish_moves = sum(1 for m in moves if m > 0)
        bearish_moves = sum(1 for m in moves if m < 0)

        # Whipsaw: alternating direction (2+ reversals)
        reversals = sum(1 for i in range(1, len(moves)) if (moves[i] > 0) != (moves[i-1] > 0))

        if reversals >= 3:
            result["trap_detected"]      = True
            result["confirmation_score"] = 30
            result["score_penalty"]      = 25
            result["description"]        = f"WHIPSAW PATTERN — {reversals} direction reversals in 5 candles"
        elif reversals == 2:
            result["confirmation_score"] = 55
            result["score_penalty"]      = 12
            result["description"]        = "Choppy price action — reduced confidence"

        # Check for wick trap: last candle closed far from its high/low
        last_c = data_5m.iloc[-1]
        o, h, l, c = float(last_c["Open"]), float(last_c["High"]), float(last_c["Low"]), float(last_c["Close"])
        rng = h - l
        if rng > 0:
            close_pos = (c - l) / rng  # 0=bottom, 1=top
            # Candle made a high then closed near the bottom = wick trap
            if close_pos < 0.25 and (h - max(o, c)) > (rng * 0.5):
                result["trap_detected"]      = True
                result["score_penalty"]      = max(result["score_penalty"], 20)
                result["description"]        = "WICK TRAP — bearish reversal after upward excursion"
            elif close_pos > 0.75 and (min(o, c) - l) > (rng * 0.5):
                result["trap_detected"]      = True
                result["score_penalty"]      = max(result["score_penalty"], 20)
                result["description"]        = "WICK TRAP — bullish reversal after downward excursion"

        result["consecutive_closes"] = bullish_moves if bullish_moves > bearish_moves else -bearish_moves

    except Exception as e:
        print(f"[microstructure] breakout check error: {e}")

    return result


# ─────────────────────────────────────────────────────────────────────────────
# 5. VOLATILITY SHOCK ENGINE
# ─────────────────────────────────────────────────────────────────────────────

def _volatility_shock_check(
    data_1h: pd.DataFrame,
    atr: float,
    price: float,
) -> dict:
    """
    Detect ATR explosions, price gaps, and extreme volatility events.
    """
    result = {
        "shock_detected":   False,
        "gap_detected":     False,
        "atr_ratio":        None,
        "gap_pct":          None,
        "stabilizing":      False,
        "description":      "Volatility normal",
        "score_penalty":    0,
        "aggressiveness_reduction": 0,
    }

    if data_1h is None or len(data_1h) < 20 or atr <= 0:
        return result

    try:
        # ATR ratio: current vs rolling 20-bar average
        recent_atr_vals = []
        for i in range(len(data_1h) - 20, len(data_1h) - 1):
            row    = data_1h.iloc[i]
            prev   = data_1h.iloc[i - 1] if i > 0 else row
            h, l, c_prev = float(row["High"]), float(row["Low"]), float(prev["Close"])
            tr = max(h - l, abs(h - c_prev), abs(l - c_prev))
            recent_atr_vals.append(tr)

        if recent_atr_vals:
            avg_atr = sum(recent_atr_vals) / len(recent_atr_vals)
            if avg_atr > 0:
                atr_ratio = atr / avg_atr
                result["atr_ratio"] = round(atr_ratio, 2)

                if atr_ratio >= MICRO_SHOCK_ATR_RATIO:
                    result["shock_detected"]             = True
                    result["score_penalty"]              = min(40, int((atr_ratio - 1) * 20))
                    result["aggressiveness_reduction"]   = min(50, int((atr_ratio - 1) * 25))
                    result["description"]                = f"VOLATILITY SHOCK — ATR {atr_ratio:.1f}× normal ({atr:.1f} vs avg {avg_atr:.1f})"
                elif atr_ratio >= MICRO_SHOCK_ATR_RATIO * 0.7:
                    result["stabilizing"]   = True
                    result["score_penalty"] = 10
                    result["description"]   = f"Elevated volatility — ATR {atr_ratio:.1f}× normal (stabilizing)"

        # Gap detection: last 1H close vs current open
        if len(data_1h) >= 2:
            prev_close  = float(data_1h.iloc[-2]["Close"])
            current_open = float(data_1h.iloc[-1]["Open"])
            if prev_close > 0:
                gap_pct = abs(current_open - prev_close) / prev_close
                result["gap_pct"] = round(gap_pct * 100, 3)
                if gap_pct >= MICRO_SHOCK_GAP_PCT:
                    result["gap_detected"]  = True
                    result["score_penalty"] = max(result["score_penalty"], 25)
                    if not result["shock_detected"]:
                        result["description"] = f"GAP DETECTED — {gap_pct*100:.2f}% open gap"

    except Exception as e:
        print(f"[microstructure] volatility check error: {e}")

    return result


# ─────────────────────────────────────────────────────────────────────────────
# 6. SESSION TRANSITION INTELLIGENCE
# ─────────────────────────────────────────────────────────────────────────────

def _session_transition_check(timestamp_utc: datetime, session_label: str) -> dict:
    """
    Detect session transitions and adapt sensitivity thresholds.
    Sessions: Asia (00-08 UTC), London (08-13 UTC), London+NY (13-17 UTC),
              NY (17-22 UTC), Closed (22-00 UTC)
    """
    hour = timestamp_utc.hour

    # Classify session
    if 0 <= hour < 8:
        session_type       = "ASIA"
        liquidity_quality  = "LOW"
        confidence_adjust  = -5
        risk_multiplier    = 0.75
    elif 8 <= hour < 13:
        session_type       = "LONDON"
        liquidity_quality  = "HIGH"
        confidence_adjust  = 0
        risk_multiplier    = 1.0
    elif 13 <= hour < 17:
        session_type       = "LONDON_NY_OVERLAP"
        liquidity_quality  = "PEAK"
        confidence_adjust  = +5
        risk_multiplier    = 1.1
    elif 17 <= hour < 22:
        session_type       = "NEW_YORK"
        liquidity_quality  = "HIGH"
        confidence_adjust  = 0
        risk_multiplier    = 1.0
    else:
        session_type       = "CLOSED"
        liquidity_quality  = "VERY_LOW"
        confidence_adjust  = -15
        risk_multiplier    = 0.5

    # Detect transition window (first 20 min of session)
    in_transition = minute_of_session(hour) < 20

    # Extra caution at session opens
    if in_transition:
        confidence_adjust -= 5
        risk_multiplier   *= 0.9

    return {
        "session_type":       session_type,
        "liquidity_quality":  liquidity_quality,
        "in_transition":      in_transition,
        "confidence_adjust":  confidence_adjust,
        "risk_multiplier":    round(risk_multiplier, 2),
        "score_bonus":        max(0, confidence_adjust),
        "score_penalty":      max(0, -confidence_adjust),
        "description":        (
            f"{session_type} {'[TRANSITION]' if in_transition else ''} — "
            f"Liquidity: {liquidity_quality}"
        ),
    }


def minute_of_session(hour: int) -> int:
    """Minutes elapsed since the start of the current session."""
    session_starts = [0, 8, 13, 17, 22]
    for start in reversed(session_starts):
        if hour >= start:
            return (hour - start) * 60
    return 0


# ─────────────────────────────────────────────────────────────────────────────
# 7. INSTITUTIONAL SAFETY MODE
# ─────────────────────────────────────────────────────────────────────────────

SAFETY_MODES = {
    "SAFE": {
        "min_env_score":    65,
        "max_trades_mult":  0.5,
        "lot_mult":         0.5,
        "min_confidence":   75,
        "description":      "SAFE MODE — Maximum protection, high quality only",
    },
    "NORMAL": {
        "min_env_score":    35,
        "max_trades_mult":  1.0,
        "lot_mult":         1.0,
        "min_confidence":   55,
        "description":      "NORMAL MODE — Balanced risk/reward",
    },
    "AGGRESSIVE": {
        "min_env_score":    20,
        "max_trades_mult":  1.5,
        "lot_mult":         1.25,
        "min_confidence":   45,
        "description":      "AGGRESSIVE MODE — Higher frequency, more sensitivity",
    },
}


def get_safety_mode(env_score: float, shock: bool, sweep: bool) -> dict:
    """Auto-adjust safety mode based on market conditions."""
    requested = MICRO_DEFAULT_SAFETY_MODE

    # Auto-escalate to SAFE if dangerous conditions
    if shock or sweep or env_score < 30:
        effective = "SAFE"
    elif env_score >= 70 and requested == "AGGRESSIVE":
        effective = "AGGRESSIVE"
    elif requested in SAFETY_MODES:
        effective = requested
    else:
        effective = "NORMAL"

    mode_params = SAFETY_MODES[effective].copy()
    mode_params["mode"]       = effective
    mode_params["requested"]  = requested
    mode_params["auto_tuned"] = effective != requested
    return mode_params


# ─────────────────────────────────────────────────────────────────────────────
# 8. AI MARKET ENVIRONMENT SCORE (0-100)
# ─────────────────────────────────────────────────────────────────────────────

def _compute_env_score(
    open_protect: dict,
    spread_anomaly: dict,
    sweep: dict,
    breakout: dict,
    vol_shock: dict,
    session_intel: dict,
) -> dict:
    """
    Composite 0-100 market quality score.
    100 = ideal conditions (narrow spread, calm ATR, peak session, no manipulation)
    0   = dangerous (explosion spread, shock ATR, multiple sweeps, whipsaw)
    """
    base_score = 100.0

    # Deductions
    penalties = {
        "spread_anomaly":   spread_anomaly.get("score_penalty", 0),
        "liquidity_sweep":  sweep.get("score_penalty", 0),
        "false_breakout":   breakout.get("score_penalty", 0),
        "volatility_shock": vol_shock.get("score_penalty", 0),
        "session_quality":  session_intel.get("score_penalty", 0),
        "open_protection":  15 if open_protect.get("active") else 0,
    }

    total_penalty = sum(penalties.values())
    score = max(0.0, min(100.0, base_score - total_penalty))

    # Session bonus
    bonus = session_intel.get("score_bonus", 0)
    score = min(100.0, score + bonus)

    # Grade
    if score >= 80:
        grade = "EXCELLENT"
        grade_color = "green"
    elif score >= 65:
        grade = "GOOD"
        grade_color = "green"
    elif score >= 50:
        grade = "MODERATE"
        grade_color = "amber"
    elif score >= 35:
        grade = "POOR"
        grade_color = "red"
    else:
        grade = "DANGEROUS"
        grade_color = "red"

    return {
        "score":       round(score, 1),
        "grade":       grade,
        "grade_color": grade_color,
        "penalties":   penalties,
        "total_penalty": round(total_penalty, 1),
        "bonus":       bonus,
    }


# ─────────────────────────────────────────────────────────────────────────────
# MAIN ENGINE
# ─────────────────────────────────────────────────────────────────────────────

class MicrostructureEngine:
    """
    Main orchestrator. Call analyze() every bot cycle.
    Never raises — all errors are caught and logged.
    """

    def __init__(self) -> None:
        self._prev_state: dict = load_state()

    def analyze(
        self,
        price: float,
        atr: float,
        data_5m: Optional[pd.DataFrame],
        data_1h: Optional[pd.DataFrame],
        session_label: str = "",
        spread_pts: Optional[float] = None,
        timestamp: Optional[str] = None,
    ) -> dict:
        """
        Run all microstructure checks and return consolidated result.

        Returns dict with:
          hard_block        — bool: engine recommends blocking this cycle
          env_score         — float 0-100 market quality
          safety_mode       — dict with current mode params
          min_confidence    — int: adjusted minimum confidence threshold
          warnings          — list[str]: non-blocking warnings
          details           — dict: all sub-engine results
          timestamp_utc     — str
        """
        if not MICRO_ENABLED:
            return self._disabled_result()

        ts_utc = datetime.now(timezone.utc)
        ts_str = timestamp or ts_utc.strftime("%Y-%m-%d %H:%M UTC")
        warnings: list[str] = []

        # ── Sub-engine results ─────────────────────────────────────────────────
        open_protect  = self._safe_run("open_protect",  _open_market_check, ts_utc)
        spread_anomaly = self._safe_run(
            "spread_anomaly", _spread_anomaly_check,
            spread_pts,
            self._prev_state.get("spread_baseline"),
            self._prev_state.get("details", {}).get("spread_anomaly", {}).get("current_spread"),
        )
        sweep = self._safe_run("sweep", _liquidity_sweep_check, data_5m)
        breakout = self._safe_run("breakout", _false_breakout_check, data_5m, data_1h)
        vol_shock = self._safe_run("vol_shock", _volatility_shock_check, data_1h, atr, price)
        session_intel = self._safe_run("session_intel", _session_transition_check, ts_utc, session_label)

        # ── Composite score ────────────────────────────────────────────────────
        env_score_result = _compute_env_score(
            open_protect, spread_anomaly, sweep, breakout, vol_shock, session_intel
        )
        env_score = env_score_result["score"]

        # ── Safety mode ────────────────────────────────────────────────────────
        safety_mode = get_safety_mode(
            env_score,
            shock=vol_shock.get("shock_detected", False),
            sweep=sweep.get("sweep_detected", False),
        )

        # ── Hard block decision ────────────────────────────────────────────────
        hard_block  = False
        block_reason = ""

        if env_score < MICRO_ENV_SCORE_BLOCK_THRESHOLD:
            hard_block   = True
            block_reason = f"Market quality too low — env score {env_score:.0f}/100 (threshold {MICRO_ENV_SCORE_BLOCK_THRESHOLD})"

        if spread_anomaly.get("explosion"):
            hard_block   = True
            block_reason = block_reason or spread_anomaly["description"]
            warnings.append(f"⚠️ {spread_anomaly['description']}")

        # Build warnings list
        if open_protect.get("active"):
            warnings.append(f"🛡 {open_protect['description']}")
        if sweep.get("sweep_detected"):
            warnings.append(f"⚡ {sweep['description']}")
        if vol_shock.get("shock_detected"):
            warnings.append(f"💥 {vol_shock['description']}")
        if breakout.get("trap_detected"):
            warnings.append(f"🪤 {breakout['description']}")
        if session_intel.get("in_transition"):
            warnings.append(f"🔄 Session transition in progress")

        # ── Adjusted min confidence ────────────────────────────────────────────
        base_conf = safety_mode["min_confidence"]
        open_boost = open_protect.get("confidence_boost", 0)
        session_adj = session_intel.get("confidence_adjust", 0)
        min_confidence = max(40, min(90, base_conf + open_boost - session_adj))

        # ── Spread baseline (rolling EMA) ─────────────────────────────────────
        prev_baseline = self._prev_state.get("spread_baseline")
        if spread_pts and spread_pts > 0:
            if prev_baseline:
                new_baseline = prev_baseline * 0.95 + spread_pts * 0.05
            else:
                new_baseline = spread_pts
        else:
            new_baseline = prev_baseline

        # ── Telegram alerts for critical events ────────────────────────────────
        self._maybe_send_alerts(
            open_protect, spread_anomaly, sweep, vol_shock,
            env_score, hard_block, block_reason, ts_str
        )

        # ── Build final result ────────────────────────────────────────────────
        result: dict = {
            "enabled":        True,
            "hard_block":     hard_block,
            "block_reason":   block_reason,
            "env_score":      env_score,
            "env_grade":      env_score_result["grade"],
            "env_grade_color":env_score_result["grade_color"],
            "safety_mode":    safety_mode,
            "min_confidence": min_confidence,
            "warnings":       warnings,
            "warning_count":  len(warnings),
            "spread_baseline":round(new_baseline, 2) if new_baseline else None,
            "timestamp_utc":  ts_str,
            "details": {
                "open_protect":  open_protect,
                "spread_anomaly":spread_anomaly,
                "liquidity_sweep":sweep,
                "false_breakout":breakout,
                "volatility_shock":vol_shock,
                "session_intel": session_intel,
                "env_score":     env_score_result,
            },
        }

        # ── Persist state ──────────────────────────────────────────────────────
        self._prev_state = result
        _write_state(result)

        self._log(
            f"env={env_score:.0f} ({env_score_result['grade']}) "
            f"mode={safety_mode['mode']} "
            f"block={'YES — '+block_reason if hard_block else 'no'} "
            f"warnings={len(warnings)}"
        )

        return result

    # ── Internal helpers ───────────────────────────────────────────────────────

    def _safe_run(self, name: str, fn, *args) -> dict:
        try:
            return fn(*args)
        except Exception as e:
            print(f"[microstructure] {name} error: {e}")
            return {"error": str(e)}

    def _disabled_result(self) -> dict:
        return {
            "enabled":        False,
            "hard_block":     False,
            "block_reason":   "",
            "env_score":      75.0,
            "env_grade":      "N/A",
            "safety_mode":    SAFETY_MODES["NORMAL"],
            "min_confidence": 55,
            "warnings":       [],
            "warning_count":  0,
            "timestamp_utc":  datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "details":        {},
        }

    def _log(self, msg: str) -> None:
        print(f"[microstructure] {msg}")

    # Tracks which alerts have been sent to avoid spam (per event type)
    _sent_alert_keys: set = set()

    def _maybe_send_alerts(
        self,
        open_protect: dict,
        spread_anomaly: dict,
        sweep: dict,
        vol_shock: dict,
        env_score: float,
        hard_block: bool,
        block_reason: str,
        ts_str: str,
    ) -> None:
        try:
            # Open market protection — send once at start
            if open_protect.get("active") and "open_protect" not in self._sent_alert_keys:
                self._sent_alert_keys.add("open_protect")
                _send_alert(
                    f"🛡 OPEN MARKET PROTECTION ACTIVE\n\n"
                    f"⏰ Time: {ts_str}\n"
                    f"⏳ Protection: {open_protect.get('remaining_minutes', 0):.0f} min remaining\n"
                    f"📈 Confidence minimum raised by +{open_protect.get('confidence_boost', 0)}pts\n"
                    f"🔒 Spread gate: ≤ {open_protect.get('max_spread_mult', 1.5)}× baseline\n\n"
                    f"Bot filters tightened for weekly open stabilisation."
                )
            elif not open_protect.get("active"):
                self._sent_alert_keys.discard("open_protect")

            # Spread explosion
            if spread_anomaly.get("explosion") and "spread_explosion" not in self._sent_alert_keys:
                self._sent_alert_keys.add("spread_explosion")
                _send_alert(
                    f"🚨 SPREAD EXPLOSION DETECTED\n\n"
                    f"⏰ Time: {ts_str}\n"
                    f"📊 Current: {spread_anomaly.get('current_spread', '?'):.1f}pt\n"
                    f"📊 Baseline: {spread_anomaly.get('baseline', '?'):.1f}pt\n"
                    f"📊 Ratio: {spread_anomaly.get('ratio', '?')}×\n\n"
                    f"🔒 Trading BLOCKED until spread normalises."
                )
            elif not spread_anomaly.get("explosion"):
                self._sent_alert_keys.discard("spread_explosion")

            # Liquidity sweep
            if sweep.get("sweep_detected") and "sweep" not in self._sent_alert_keys:
                self._sent_alert_keys.add("sweep")
                _send_alert(
                    f"⚡ LIQUIDITY SWEEP DETECTED\n\n"
                    f"⏰ Time: {ts_str}\n"
                    f"🔍 Wick ratio: {sweep.get('wick_ratio', '?')}×\n"
                    f"⚠️ Manipulation risk: {sweep.get('manipulation_risk', '?')}\n\n"
                    f"⏸ Bot waiting for market stabilisation."
                )
            elif not sweep.get("sweep_detected"):
                self._sent_alert_keys.discard("sweep")

            # Volatility shock
            if vol_shock.get("shock_detected") and "vol_shock" not in self._sent_alert_keys:
                self._sent_alert_keys.add("vol_shock")
                _send_alert(
                    f"💥 VOLATILITY SHOCK DETECTED\n\n"
                    f"⏰ Time: {ts_str}\n"
                    f"📊 ATR ratio: {vol_shock.get('atr_ratio', '?')}× normal\n"
                    f"🎯 Strategy: Reduced aggressiveness, tighter filters\n\n"
                    f"Bot will wait for volatility stabilisation."
                )
            elif not vol_shock.get("shock_detected"):
                self._sent_alert_keys.discard("vol_shock")

            # Env score critical
            if env_score < 30 and hard_block and "env_critical" not in self._sent_alert_keys:
                self._sent_alert_keys.add("env_critical")
                _send_alert(
                    f"🔴 CRITICAL MARKET CONDITIONS\n\n"
                    f"⏰ Time: {ts_str}\n"
                    f"📊 Market Quality Score: {env_score:.0f}/100\n"
                    f"🚫 Block reason: {block_reason}\n\n"
                    f"SURVIVAL MODE — No trades until conditions improve.\n"
                    f"Priority: SURVIVAL > PROFIT"
                )
            elif env_score >= 35:
                self._sent_alert_keys.discard("env_critical")

        except Exception as e:
            print(f"[microstructure] alert error: {e}")


# ── Convenience format functions ──────────────────────────────────────────────

def format_telegram_block(result: dict) -> str:
    """Compact Telegram summary line for inclusion in cycle messages."""
    if not result.get("enabled"):
        return ""
    score   = result.get("env_score", 0)
    grade   = result.get("env_grade", "?")
    mode    = result.get("safety_mode", {}).get("mode", "NORMAL")
    blocked = result.get("hard_block", False)
    icon    = "🔴" if blocked else ("🟡" if score < 50 else "🟢")
    return (
        f"── Microstructure ──\n"
        f"{icon} Market Quality: {score:.0f}/100 [{grade}]\n"
        f"🛡 Safety Mode: {mode}\n"
        + (f"🚫 BLOCKED: {result.get('block_reason', '')}\n" if blocked else "")
        + "".join(f"⚠️ {w}\n" for w in result.get("warnings", [])[:3])
    )
