"""
execution_intelligence.py
─────────────────────────
Live Execution Intelligence Engine for XAUUSD bot.

Runs immediately before each potential trade to assess real-time execution
quality and decide whether to: EXECUTE / PREMIUM_EXECUTE / WAIT /
REDUCE_LOT / CANCEL / PROTECT_MODE.

Sub-components scored (total 0-100):
  spread         — current vs baseline, widening rate        (0–25)
  tick_velocity  — price movement speed, momentum            (0–15)
  volatility     — ATR ratio, regime-adjusted               (0–20)
  spike_risk     — sudden price moves, gap detection         (0–15)
  session_risk   — proximity to open/close, liquidity window (0–15)
  latency        — MT5 bridge staleness estimate             (0–10)

Decision thresholds:
  < 40  → CANCEL (block execution)
  40–55 → REDUCE_LOT (trade at 50 % lot)
  55–70 → WAIT (defer one cycle)
  70–85 → EXECUTE (normal)
  ≥ 85  → PREMIUM_EXECUTE (may increase lot up to 120 %)

Protect-mode triggers (override score):
  • spread ≥ 3× baseline
  • ATR ratio ≥ 3.0 (violence spike)
  • Session open within 5 min (gap risk window)
  • RSI extreme (< 20 or > 80) with counter-signal

State file: python-app/trades/execution_intelligence.json
"""

from __future__ import annotations

import json
import math
import os
from datetime import datetime, timezone

# ── Paths ─────────────────────────────────────────────────────────────────────

_BOT_DIR    = os.path.dirname(os.path.abspath(__file__))
_TRADES_DIR = os.path.join(_BOT_DIR, "trades")
_EI_FILE    = os.path.join(_TRADES_DIR, "execution_intelligence.json")
_CYCLE_FILE = os.path.join(_TRADES_DIR, "last_cycle.json")
_ADV_FILE   = os.path.join(_TRADES_DIR, "advanced_risk_state.json")
_AI_FILE    = os.path.join(_TRADES_DIR, "ai_calibration.json")
_MT5_FILE   = os.path.join(_TRADES_DIR, "mt5_status.json")

# ── Config ────────────────────────────────────────────────────────────────────

# Spread thresholds (multiples of baseline MAX_SPREAD_POINTS)
SPREAD_EXCELLENT   = 0.50   # ≤ 0.5× baseline → 25 pts
SPREAD_GOOD        = 1.00   # ≤ 1.0× baseline → 20 pts
SPREAD_ACCEPTABLE  = 1.50   # ≤ 1.5× baseline → 12 pts
SPREAD_WARN        = 2.00   # ≤ 2.0× baseline →  5 pts
SPREAD_BLOCK       = 3.00   # > 3.0× baseline → PROTECT_MODE

SPREAD_BASELINE_DEFAULT = 20.0  # pts — fallback if no recorded baseline

# ATR ratio thresholds for volatility scoring
ATR_LOW    = 0.70   # ≤ 0.7 → very calm  → 20 pts
ATR_NORMAL = 1.30   # ≤ 1.3 → normal     → 16 pts
ATR_WARN   = 2.00   # ≤ 2.0 → elevated   →  8 pts
ATR_HIGH   = 3.00   # ≤ 3.0 → spike      →  2 pts
                    # > 3.0 → PROTECT_MODE

# Session proximity (minutes)
SESSION_OPEN_DANGER  = 5    # Within 5 min of open  → protect
SESSION_OPEN_WARN    = 20   # Within 20 min of open → caution
SESSION_CLOSE_WARN   = 30   # Within 30 min of close → caution
SESSION_OPTIMAL_MIN  = 20   # ≥ 20 min from open     → full score

# RSI extremes
RSI_OVERBOUGHT  = 80
RSI_OVERSOLD    = 20

# Decision thresholds
SCORE_CANCEL   = 40
SCORE_REDUCE   = 55
SCORE_WAIT     = 70
SCORE_PREMIUM  = 85

REDUCE_LOT_FACTOR = 0.50   # Multiply lot by this on REDUCE decision
PREMIUM_LOT_BOOST = 1.20   # Multiply lot by this on PREMIUM decision

# Session hours (UTC) — mirrors config.py
LONDON_OPEN   = 8
LONDON_CLOSE  = 17
NY_OPEN       = 13
NY_CLOSE      = 21
ASIAN_OPEN    = 0
ASIAN_CLOSE   = 8

# ── Helpers ───────────────────────────────────────────────────────────────────

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read_json(path: str) -> dict:
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return {}


def _write_json(path: str, data: dict) -> None:
    tmp = path + ".tmp"
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(tmp, "w") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, path)
    except Exception:
        try:
            with open(path, "w") as f:
                json.dump(data, f, indent=2)
        except Exception:
            pass


def _session_minutes_from_open(session: str, utc_hour: int, utc_min: int) -> int:
    """Minutes elapsed since session open. Negative = before open."""
    if session == "London":
        return (utc_hour - LONDON_OPEN) * 60 + utc_min
    elif session == "NY":
        return (utc_hour - NY_OPEN) * 60 + utc_min
    elif session == "Asian":
        return (utc_hour - ASIAN_OPEN) * 60 + utc_min
    elif session == "Overlap":
        return (utc_hour - NY_OPEN) * 60 + utc_min
    return 60  # Off-hours: assume mid-session equivalent


def _session_minutes_to_close(session: str, utc_hour: int, utc_min: int) -> int:
    """Minutes remaining until session close. 0 = closed."""
    if session == "London":
        return max(0, (LONDON_CLOSE - utc_hour) * 60 - utc_min)
    elif session == "NY":
        return max(0, (NY_CLOSE - utc_hour) * 60 - utc_min)
    elif session == "Asian":
        return max(0, (ASIAN_CLOSE - utc_hour) * 60 - utc_min)
    elif session == "Overlap":
        return max(0, (NY_CLOSE - utc_hour) * 60 - utc_min)
    return 999  # Off-hours → session close not relevant


# ── Sub-scorers ───────────────────────────────────────────────────────────────

def _score_spread(
    spread_pts: float | None,
    baseline_pts: float,
) -> dict:
    if spread_pts is None or spread_pts <= 0:
        return {
            "score": 15, "max_score": 25,
            "current_spread": None, "baseline_spread": baseline_pts,
            "spread_ratio": None, "status": "UNKNOWN",
            "risk_level": "MEDIUM",
            "detail": "Spread unavailable — using caution score",
            "protect_trigger": False,
        }

    ratio = spread_pts / baseline_pts if baseline_pts > 0 else 1.0

    if ratio <= SPREAD_EXCELLENT:
        score, status, risk = 25, "TIGHT", "VERY_LOW"
        detail = f"Spread {ratio:.2f}× baseline — excellent conditions"
    elif ratio <= SPREAD_GOOD:
        score, status, risk = 20, "NORMAL", "LOW"
        detail = f"Spread {ratio:.2f}× baseline — good conditions"
    elif ratio <= SPREAD_ACCEPTABLE:
        score, status, risk = 12, "WIDE", "MEDIUM"
        detail = f"Spread {ratio:.2f}× baseline — acceptable, monitor"
    elif ratio <= SPREAD_WARN:
        score, status, risk = 5, "VERY_WIDE", "HIGH"
        detail = f"Spread {ratio:.2f}× baseline — elevated risk"
    elif ratio <= SPREAD_BLOCK:
        score, status, risk = 2, "EXTREME", "VERY_HIGH"
        detail = f"Spread {ratio:.2f}× baseline — near block threshold"
    else:
        score, status, risk = 0, "TOXIC", "CRITICAL"
        detail = f"Spread {ratio:.2f}× baseline — PROTECT MODE TRIGGERED"

    return {
        "score": score, "max_score": 25,
        "current_spread": round(spread_pts, 2),
        "baseline_spread": round(baseline_pts, 2),
        "spread_ratio": round(ratio, 3),
        "status": status, "risk_level": risk, "detail": detail,
        "protect_trigger": ratio >= SPREAD_BLOCK,
    }


def _score_volatility(
    atr: float | None,
    atr_ratio: float | None,
    regime: str,
    volatility: str,
) -> dict:
    if atr is None or atr_ratio is None:
        return {
            "score": 10, "max_score": 20,
            "atr": atr, "atr_ratio": atr_ratio,
            "regime": regime, "volatility": volatility,
            "risk_level": "MEDIUM", "detail": "ATR unavailable — caution",
            "protect_trigger": False,
        }

    if atr_ratio <= ATR_LOW:
        score, risk = 20, "VERY_LOW"
        detail = f"ATR ratio {atr_ratio:.2f}× — very calm, optimal execution"
    elif atr_ratio <= ATR_NORMAL:
        score, risk = 16, "LOW"
        detail = f"ATR ratio {atr_ratio:.2f}× — normal volatility"
    elif atr_ratio <= ATR_WARN:
        score, risk = 8, "MEDIUM"
        detail = f"ATR ratio {atr_ratio:.2f}× — elevated, reduce if needed"
    elif atr_ratio <= ATR_HIGH:
        score, risk = 2, "HIGH"
        detail = f"ATR ratio {atr_ratio:.2f}× — spike risk, caution"
    else:
        score, risk = 0, "CRITICAL"
        detail = f"ATR ratio {atr_ratio:.2f}× — EXTREME VOLATILITY, protect mode"

    # Regime bonus: trending market with normal ATR → bonus +2
    if regime in ("Trending", "Strong Trend") and atr_ratio <= ATR_NORMAL:
        score = min(score + 2, 20)

    return {
        "score": score, "max_score": 20,
        "atr": round(atr, 2) if atr else None,
        "atr_ratio": round(atr_ratio, 3),
        "regime": regime, "volatility": volatility,
        "risk_level": risk, "detail": detail,
        "protect_trigger": atr_ratio >= ATR_HIGH,
    }


def _score_tick_velocity(
    price: float | None,
    atr: float | None,
    last_price: float | None,
    regime: str,
) -> dict:
    """
    Approximate tick velocity from the price move since last cycle.
    In paper mode, each cycle is ~5-15 minutes, so velocity is relative.
    """
    if price is None or atr is None or atr <= 0:
        return {
            "score": 8, "max_score": 15,
            "velocity": "UNKNOWN", "price_move_pts": None,
            "price_move_atr": None, "risk_level": "MEDIUM",
            "detail": "Tick velocity unknown — using caution",
        }

    price_move = abs(price - last_price) if last_price and last_price > 0 else 0.0
    move_atr   = price_move / atr if atr > 0 else 0.0

    if move_atr <= 0.05:
        score, vel, risk = 15, "VERY_SLOW", "VERY_LOW"
        detail = f"Price move {price_move:.2f} pts — minimal drift, tight book"
    elif move_atr <= 0.20:
        score, vel, risk = 13, "SLOW", "LOW"
        detail = f"Price move {price_move:.2f} pts — slow, ideal for entry"
    elif move_atr <= 0.50:
        score, vel, risk = 10, "NORMAL", "LOW"
        detail = f"Price move {price_move:.2f} pts — normal tick velocity"
    elif move_atr <= 1.00:
        score, vel, risk = 6, "FAST", "MEDIUM"
        detail = f"Price move {price_move:.2f} pts — fast movement, watch fill"
    elif move_atr <= 2.00:
        score, vel, risk = 2, "VERY_FAST", "HIGH"
        detail = f"Price move {price_move:.2f} pts — aggressive momentum"
    else:
        score, vel, risk = 0, "HYPER", "CRITICAL"
        detail = f"Price move {price_move:.2f} pts — violent move, possible spike"

    return {
        "score": score, "max_score": 15,
        "velocity": vel,
        "price_move_pts": round(price_move, 2),
        "price_move_atr": round(move_atr, 3),
        "risk_level": risk, "detail": detail,
    }


def _score_spike_risk(
    price: float | None,
    rsi_5m: float | None,
    signal: str,
    atr: float | None,
    last_price: float | None,
    session: str,
) -> dict:
    if price is None:
        return {
            "score": 10, "max_score": 15,
            "detected": False, "spike_type": None,
            "rsi_extreme": False, "gap_detected": False,
            "risk_level": "MEDIUM", "detail": "Price unavailable",
        }

    score = 15
    risks = []
    spike_types = []
    rsi_extreme = False
    gap_detected = False

    # RSI extremes against signal
    if rsi_5m is not None:
        if signal == "BUY" and rsi_5m >= RSI_OVERBOUGHT:
            score -= 8
            rsi_extreme = True
            spike_types.append("RSI_OVERBOUGHT_ENTRY")
            risks.append(f"RSI {rsi_5m:.0f} overbought entering BUY")
        elif signal == "SELL" and rsi_5m <= RSI_OVERSOLD:
            score -= 8
            rsi_extreme = True
            spike_types.append("RSI_OVERSOLD_ENTRY")
            risks.append(f"RSI {rsi_5m:.0f} oversold entering SELL")

    # Sudden price gap detection (> 1× ATR move from last price)
    if last_price and atr and atr > 0:
        move = abs(price - last_price)
        if move >= 1.5 * atr:
            score -= 10
            gap_detected = True
            spike_types.append("PRICE_GAP")
            risks.append(f"Gap detected: {move:.2f} pts (1.5× ATR)")
        elif move >= 0.8 * atr:
            score -= 4
            spike_types.append("PRICE_JUMP")
            risks.append(f"Price jump: {move:.2f} pts (0.8× ATR)")

    # Asian session spike risk (low liquidity → larger slippage on spikes)
    if session in ("Asian", "Off"):
        score -= 3
        risks.append(f"{session} session — low liquidity spike risk")

    score = max(0, score)
    detected = len(spike_types) > 0
    risk_level = "LOW" if score >= 12 else "MEDIUM" if score >= 6 else "HIGH"
    detail = "; ".join(risks) if risks else "No spike risk detected"

    return {
        "score": score, "max_score": 15,
        "detected": detected,
        "spike_type": ", ".join(spike_types) if spike_types else None,
        "rsi_extreme": rsi_extreme,
        "gap_detected": gap_detected,
        "risk_level": risk_level,
        "detail": detail,
    }


def _score_session_risk(
    session: str,
    utc_hour: int,
    utc_min: int,
) -> dict:
    min_from_open  = _session_minutes_from_open(session, utc_hour, utc_min)
    min_to_close   = _session_minutes_to_close(session, utc_hour, utc_min)

    protect_trigger = False
    risks = []
    score = 15

    if session in ("Off", "Unknown"):
        score = 3
        risks.append("Off-hours: low liquidity, wide spreads")
        risk_level = "HIGH"
        detail = "Off-hours — minimal liquidity"
    elif min_from_open <= SESSION_OPEN_DANGER:
        protect_trigger = True
        score = 1
        risks.append(f"Session just opened ({min_from_open:.0f}min ago) — gap risk window")
        risk_level = "CRITICAL"
        detail = f"PROTECT: Session open gap window ({min_from_open:.0f}min)"
    elif min_from_open <= SESSION_OPEN_WARN:
        score -= 7
        risks.append(f"Near session open ({min_from_open:.0f}min elapsed) — spread may be wide")
        risk_level = "HIGH"
        detail = f"Near session open — caution ({min_from_open:.0f}min elapsed)"
    elif min_to_close <= 15:
        score -= 8
        risks.append(f"Session closing in {min_to_close:.0f}min — liquidity draining")
        risk_level = "HIGH"
        detail = f"Near session close ({min_to_close:.0f}min remaining)"
    elif min_to_close <= SESSION_CLOSE_WARN:
        score -= 3
        risks.append(f"Approaching session close ({min_to_close:.0f}min)")
        risk_level = "MEDIUM"
        detail = f"Session closing in {min_to_close:.0f}min"
    else:
        risk_level = "LOW" if session in ("London", "NY", "Overlap") else "MEDIUM"
        detail = f"{session} mid-session — optimal execution window"

    # Bonus for peak sessions
    if session in ("Overlap",) and score >= 10:
        score = min(score + 2, 15)
        detail = f"London/NY overlap — peak liquidity · {detail}"

    score = max(0, score)
    return {
        "score": score, "max_score": 15,
        "session": session,
        "minutes_from_open": max(0, min_from_open),
        "minutes_to_close": min_to_close,
        "risk_level": risk_level,
        "detail": detail,
        "protect_trigger": protect_trigger,
        "risks": risks,
    }


def _score_latency(last_cycle_ts: str | None) -> dict:
    """
    Estimate bridge latency from cycle data freshness.
    In paper mode: data age = proxy for execution latency.
    In live MT5 mode: could be replaced with real latency measurement.
    """
    if last_cycle_ts is None:
        return {
            "score": 5, "max_score": 10,
            "estimated_ms": None, "data_age_seconds": None,
            "bridge_status": "UNKNOWN", "risk_level": "MEDIUM",
            "detail": "Cycle timestamp unavailable",
        }

    try:
        ts = datetime.fromisoformat(last_cycle_ts.replace("Z", "+00:00"))
        age_s = (datetime.now(timezone.utc) - ts).total_seconds()
    except Exception:
        age_s = 999

    # Convert data age to estimated execution latency risk
    if age_s <= 30:
        score, status, risk = 10, "EXCELLENT", "VERY_LOW"
        est_ms = 50
        detail = f"Data {age_s:.0f}s fresh — latency negligible"
    elif age_s <= 120:
        score, status, risk = 8, "GOOD", "LOW"
        est_ms = 100 + int(age_s)
        detail = f"Data {age_s:.0f}s old — good bridge responsiveness"
    elif age_s <= 300:
        score, status, risk = 5, "DEGRADED", "MEDIUM"
        est_ms = 500 + int(age_s * 2)
        detail = f"Data {age_s:.0f}s old — bridge may be slow"
    elif age_s <= 600:
        score, status, risk = 2, "LAGGING", "HIGH"
        est_ms = 2000
        detail = f"Data {age_s:.0f}s stale — bridge connectivity concern"
    else:
        score, status, risk = 0, "DISCONNECTED", "CRITICAL"
        est_ms = 9999
        detail = f"Data {age_s:.0f}s stale — bridge likely disconnected"

    return {
        "score": score, "max_score": 10,
        "estimated_ms": est_ms,
        "data_age_seconds": round(age_s, 1),
        "bridge_status": status,
        "risk_level": risk,
        "detail": detail,
    }


def _estimate_liquidity(
    session: str,
    spread_ratio: float | None,
    atr_ratio: float | None,
) -> dict:
    """
    Simulated market depth / liquidity tier.
    Based on session, spread, and volatility — proxy for real depth.
    """
    session_liquidity = {
        "Overlap": "VERY_HIGH",
        "London":  "HIGH",
        "NY":      "HIGH",
        "Asian":   "LOW",
        "Off":     "VERY_LOW",
    }.get(session, "MEDIUM")

    # Spread-adjusted tier
    if spread_ratio is not None:
        if spread_ratio > 2.0:
            session_liquidity = "LOW" if session_liquidity in ("VERY_HIGH", "HIGH") else "VERY_LOW"
        elif spread_ratio < 0.8:
            # Tight spread → depth is even better
            if session_liquidity == "HIGH":
                session_liquidity = "VERY_HIGH"

    # ATR-adjusted (high vol → depth shallower)
    if atr_ratio is not None and atr_ratio > 2.0:
        session_liquidity = {
            "VERY_HIGH": "HIGH",
            "HIGH":      "MEDIUM",
            "MEDIUM":    "LOW",
            "LOW":       "VERY_LOW",
            "VERY_LOW":  "VERY_LOW",
        }.get(session_liquidity, "LOW")

    slippage_risk = {
        "VERY_HIGH": "MINIMAL",
        "HIGH":      "LOW",
        "MEDIUM":    "MODERATE",
        "LOW":       "HIGH",
        "VERY_LOW":  "SEVERE",
    }.get(session_liquidity, "MODERATE")

    depth_tiers = {
        "VERY_HIGH": "Institutional depth — minimal market impact",
        "HIGH":      "Deep market — good fill quality",
        "MEDIUM":    "Normal depth — standard slippage expected",
        "LOW":       "Shallow market — wider fills likely",
        "VERY_LOW":  "Thin book — significant slippage risk",
    }

    return {
        "liquidity_tier": session_liquidity,
        "slippage_risk": slippage_risk,
        "depth_description": depth_tiers.get(session_liquidity, ""),
        "simulated_depth": session_liquidity,
    }


# ── Main engine ───────────────────────────────────────────────────────────────

class ExecutionIntelligenceEngine:

    def assess(
        self,
        signal: str,
        price: float | None,
        atr: float | None,
        spread_pts: float | None,
        spread_baseline: float | None,
        session: str,
        regime: str,
        volatility: str,
        rsi_5m: float | None,
        atr_ratio: float | None,
        timestamp: str | None = None,
        risk_state: dict | None = None,
        adaptive_state: dict | None = None,
        ai_result: dict | None = None,
        last_cycle_ts: str | None = None,
        last_price: float | None = None,
    ) -> dict:
        """
        Full execution quality assessment.
        Writes result to execution_intelligence.json and returns it.
        """
        now = _now_iso()
        utc_now = datetime.now(timezone.utc)
        utc_hour, utc_min = utc_now.hour, utc_now.minute

        baseline = spread_baseline or SPREAD_BASELINE_DEFAULT

        # ── Sub-component scoring ────────────────────────────────────────────

        s_spread   = _score_spread(spread_pts, baseline)
        s_vol      = _score_volatility(atr, atr_ratio, regime, volatility)
        s_tick     = _score_tick_velocity(price, atr, last_price, regime)
        s_spike    = _score_spike_risk(price, rsi_5m, signal, atr, last_price, session)
        s_session  = _score_session_risk(session, utc_hour, utc_min)
        s_latency  = _score_latency(last_cycle_ts)

        # ── Protect-mode check (overrides score) ─────────────────────────────

        protect_trigger = (
            s_spread["protect_trigger"]
            or s_vol["protect_trigger"]
            or s_session["protect_trigger"]
        )
        protect_reasons = []
        if s_spread["protect_trigger"]:
            protect_reasons.append(f"Spread {s_spread.get('spread_ratio', '?'):.1f}× baseline — toxic")
        if s_vol["protect_trigger"]:
            protect_reasons.append(f"ATR {s_vol.get('atr_ratio', '?'):.1f}× — extreme spike")
        if s_session["protect_trigger"]:
            protect_reasons.append(f"Session open gap window ({s_session.get('minutes_from_open', 0):.0f}min)")

        # ── Total score ───────────────────────────────────────────────────────

        total_score = (
            s_spread["score"]
            + s_vol["score"]
            + s_tick["score"]
            + s_spike["score"]
            + s_session["score"]
            + s_latency["score"]
        )
        total_score = max(0, min(100, total_score))

        # Override to 0 on protect trigger
        if protect_trigger:
            total_score = 0

        # ── Grade & decision ──────────────────────────────────────────────────

        if protect_trigger:
            grade    = "PROTECT"
            decision = "PROTECT_MODE"
            reason   = "Protect mode: " + "; ".join(protect_reasons)
            lot_factor = 0.0  # no trade
        elif total_score < SCORE_CANCEL:
            grade    = "CRITICAL"
            decision = "CANCEL"
            reason   = f"Execution quality critical ({total_score}/100) — blocking trade"
            lot_factor = 0.0
        elif total_score < SCORE_REDUCE:
            grade    = "POOR"
            decision = "REDUCE_LOT"
            reason   = f"Execution quality poor ({total_score}/100) — reducing lot 50 %"
            lot_factor = REDUCE_LOT_FACTOR
        elif total_score < SCORE_WAIT:
            grade    = "FAIR"
            decision = "WAIT"
            reason   = f"Execution quality fair ({total_score}/100) — deferring one cycle"
            lot_factor = 0.0
        elif total_score < SCORE_PREMIUM:
            grade    = "GOOD"
            decision = "EXECUTE"
            reason   = f"Execution quality good ({total_score}/100) — normal execution"
            lot_factor = 1.0
        else:
            grade    = "PREMIUM"
            decision = "PREMIUM_EXECUTE"
            reason   = f"Execution quality premium ({total_score}/100) — optimal conditions"
            lot_factor = PREMIUM_LOT_BOOST

        # ── Risk factors list ────────────────────────────────────────────────

        risk_factors = []
        if s_spread["risk_level"] in ("HIGH", "VERY_HIGH", "CRITICAL"):
            risk_factors.append(s_spread["detail"])
        if s_vol["risk_level"] in ("HIGH", "CRITICAL"):
            risk_factors.append(s_vol["detail"])
        if s_tick["risk_level"] in ("HIGH", "CRITICAL"):
            risk_factors.append(s_tick["detail"])
        if s_spike["detected"]:
            risk_factors.append(s_spike["detail"])
        if s_session["risks"]:
            risk_factors.extend(s_session["risks"])
        if s_latency["risk_level"] in ("HIGH", "CRITICAL"):
            risk_factors.append(s_latency["detail"])

        # ── Recommendations ───────────────────────────────────────────────────

        recommendations = []
        if s_spread.get("spread_ratio", 0) > 1.5:
            recommendations.append("Wait for spread to tighten before entry")
        if s_vol.get("atr_ratio", 1) > 1.5:
            recommendations.append("Consider tighter SL — elevated volatility")
        if s_tick.get("velocity") in ("FAST", "VERY_FAST"):
            recommendations.append("Use limit order if possible to reduce slippage")
        if s_session["risk_level"] in ("HIGH", "CRITICAL"):
            recommendations.append(f"Wait for session stabilization ({s_session['detail']})")
        if s_latency["risk_level"] in ("HIGH", "CRITICAL"):
            recommendations.append("Check MT5 bridge connectivity")
        if not recommendations:
            recommendations.append("Conditions optimal — proceed with confidence")

        # ── Liquidity estimate ────────────────────────────────────────────────

        spread_ratio = s_spread.get("spread_ratio")
        liquidity = _estimate_liquidity(session, spread_ratio, atr_ratio)

        # ── Assemble result ───────────────────────────────────────────────────

        result = {
            "timestamp":         now,
            "signal":            signal,
            "price":             round(price, 2) if price else None,
            "decision":          decision,
            "decision_reason":   reason,
            "execution_score":   total_score,
            "score_grade":       grade,
            "lot_factor":        lot_factor,
            "protect_mode_active": protect_trigger,
            "protect_mode_reason": "; ".join(protect_reasons) if protect_reasons else None,
            "components": {
                "spread":       s_spread,
                "volatility":   s_vol,
                "tick_velocity": s_tick,
                "spike_risk":   s_spike,
                "session_risk": s_session,
                "latency":      s_latency,
            },
            "liquidity":      liquidity,
            "risk_factors":   risk_factors,
            "recommendations": recommendations,
            "market_conditions": {
                "session":    session,
                "regime":     regime,
                "volatility": volatility,
                "liquidity":  liquidity["liquidity_tier"],
                "spread_pts": round(spread_pts, 2) if spread_pts else None,
                "atr":        round(atr, 2) if atr else None,
                "atr_ratio":  round(atr_ratio, 3) if atr_ratio else None,
                "rsi_5m":     rsi_5m,
                "utc_hour":   utc_hour,
            },
        }

        _write_json(_EI_FILE, result)
        return result

    def get_last(self) -> dict:
        return _read_json(_EI_FILE)


# ── Module-level singleton ────────────────────────────────────────────────────

_engine: ExecutionIntelligenceEngine | None = None


def get_engine() -> ExecutionIntelligenceEngine:
    global _engine
    if _engine is None:
        _engine = ExecutionIntelligenceEngine()
    return _engine


def assess(**kwargs) -> dict:
    """Convenience function: assess execution quality and return result."""
    return get_engine().assess(**kwargs)
