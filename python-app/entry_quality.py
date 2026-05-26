"""
entry_quality.py
────────────────
Smart Entry Confirmation Engine — unified 0-100 Entry Quality Score.

Aggregates outputs from ALL existing bot engines into a single professional
entry quality gate before any trade is executed.

Inputs (all optional — engine degrades gracefully when unavailable):
  • Trade setup score      (trade_score.py)
  • Signal filter score    (signal_filter.py)
  • Execution approval     (execution_control.py)
  • Adaptive engine state  (adaptive_engine.py)
  • Local AI result        (local_ai.py)
  • Microstructure state   (microstructure.py)
  • Raw indicators         (price, atr, rsi, ema, session, regime)

15 Factors scored 0–100, weighted to sum 100 pts:
  1.  HTF Trend Alignment      — 1H EMA direction matches signal
  2.  MTF Trend Alignment      — 15M EMA direction matches signal
  3.  M1/M5 Micro Confirmation — Short-timeframe momentum aligns
  4.  EMA Strength             — EMA separation width (trend quality)
  5.  RSI Health               — RSI in healthy zone, not extreme
  6.  ATR / Volatility         — Volatility appropriate (not too low/high)
  7.  Spread Quality           — Spread within normal range
  8.  Risk State Safety        — Drawdown / loss streak headroom
  9.  Anti-Manipulation        — Microstructure env score
  10. Breakout Integrity       — False breakout shield status
  11. Session Quality          — Active, liquid session
  12. Momentum Direction       — RSI directional trend
  13. Multi-factor Confluence  — How many factors agree simultaneously
  14. Local AI Probability     — Statistical AI approval probability
  15. Historical Setup Quality — Win rate in similar historical contexts

Decision tiers:
  0–39   → BLOCKED       — hard block, log reason
  40–69  → NORMAL        — trade allowed, standard sizing
  70–100 → HIGH CONFIDENCE — trade allowed, can apply lot boost

State: trades/entry_quality_state.json
Weights: trades/entry_quality_weights.json  (auto-calibrates from history)
"""

from __future__ import annotations

import json
import math
import os
from datetime import datetime, timezone
from typing import Any, Optional

# ── Config imports ─────────────────────────────────────────────────────────────
try:
    from config import (
        TRADES_DIR,
        EQ_ENABLED,
        EQ_BLOCK_THRESHOLD,
        EQ_HIGH_CONFIDENCE_THRESHOLD,
        EQ_LOT_BOOST_FACTOR,
        EQ_TELEGRAM_ALERTS,
        EQ_STATE_FILE,
        EQ_WEIGHTS_FILE,
        RSI_OVERSOLD,
        RSI_OVERBOUGHT,
    )
except ImportError:
    TRADES_DIR                  = os.path.join(os.path.dirname(__file__), "trades")
    EQ_ENABLED                  = True
    EQ_BLOCK_THRESHOLD          = 40
    EQ_HIGH_CONFIDENCE_THRESHOLD = 70
    EQ_LOT_BOOST_FACTOR         = 1.15
    EQ_TELEGRAM_ALERTS          = True
    EQ_STATE_FILE               = os.path.join(TRADES_DIR, "entry_quality_state.json")
    EQ_WEIGHTS_FILE             = os.path.join(TRADES_DIR, "entry_quality_weights.json")
    RSI_OVERSOLD                = 30
    RSI_OVERBOUGHT              = 70

os.makedirs(TRADES_DIR, exist_ok=True)

# ── Default factor weights (must sum to 100) ────────────────────────────────────
DEFAULT_WEIGHTS: dict[str, float] = {
    "htf_trend":         8.0,   # ─┐
    "mtf_trend":         7.0,   #  │  Trend stack  23 pts
    "micro_confirm":     7.0,   #  │
    "ema_strength":      6.0,   # ─┘  (7+7+6+8 = 28 with rsi)
    "rsi_health":        8.0,   # RSI
    "atr_volatility":    6.0,   # Market conditions
    "spread_quality":    6.0,   # Execution cost
    "risk_safety":       5.0,   # Capital protection
    "anti_manipulation": 10.0,  # ← highest: microstructure guard
    "breakout_integrity": 5.0,  # Fake breakout shield
    "session_quality":   6.0,   # Liquidity
    "momentum":          4.0,   # Directional bias
    "confluences":       6.0,   # Agreement score
    "ai_probability":    9.0,   # Statistical filter
    "historical_quality": 7.0,  # Historical win-rate context
}
# Sum = 8+7+7+6+8+6+6+5+10+5+6+4+6+9+7 = 100

FACTOR_LABELS: dict[str, str] = {
    "htf_trend":         "HTF Trend (1H)",
    "mtf_trend":         "MTF Trend (15M)",
    "micro_confirm":     "M1/M5 Confirmation",
    "ema_strength":      "EMA Strength",
    "rsi_health":        "RSI Health",
    "atr_volatility":    "ATR / Volatility",
    "spread_quality":    "Spread Quality",
    "risk_safety":       "Risk Headroom",
    "anti_manipulation": "Anti-Manipulation",
    "breakout_integrity":"Breakout Integrity",
    "session_quality":   "Session Quality",
    "momentum":          "Momentum",
    "confluences":       "Confluences",
    "ai_probability":    "AI Probability",
    "historical_quality":"Historical Quality",
}

# ── Telegram helper ────────────────────────────────────────────────────────────
try:
    from telegram_bot import send_message as _tg_send
    _TELEGRAM_OK = True
except Exception:
    _TELEGRAM_OK = False

def _send(text: str) -> None:
    if EQ_TELEGRAM_ALERTS and _TELEGRAM_OK:
        try:
            _tg_send(text)
        except Exception:
            pass

# ── Weight file helpers ────────────────────────────────────────────────────────

def _load_weights() -> dict[str, float]:
    try:
        with open(EQ_WEIGHTS_FILE) as f:
            data = json.load(f)
        weights = data.get("weights", {})
        # Validate — fill any missing keys with defaults and re-normalize
        for k, v in DEFAULT_WEIGHTS.items():
            if k not in weights or not isinstance(weights[k], (int, float)):
                weights[k] = v
        total = sum(weights.values())
        if total > 0:
            factor = 100.0 / total
            weights = {k: round(v * factor, 3) for k, v in weights.items()}
        return weights
    except Exception:
        return dict(DEFAULT_WEIGHTS)


def _save_weights(weights: dict[str, float], calibration_log: list | None = None) -> None:
    tmp = EQ_WEIGHTS_FILE + ".tmp"
    data = {
        "weights":        weights,
        "last_calibrated":datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "calibration_log":calibration_log or [],
    }
    try:
        with open(tmp, "w") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, EQ_WEIGHTS_FILE)
    except Exception as e:
        print(f"[entry_quality] weight save error: {e}")


def _write_state(state: dict) -> None:
    tmp = EQ_STATE_FILE + ".tmp"
    try:
        with open(tmp, "w") as f:
            json.dump(state, f, indent=2, default=str)
        os.replace(tmp, EQ_STATE_FILE)
    except Exception as e:
        print(f"[entry_quality] state write error: {e}")


def load_state() -> dict:
    try:
        with open(EQ_STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}

# ── Individual factor scorers (each returns 0–100) ─────────────────────────────

def _f_htf_trend(signal: str, bullish_1h: bool) -> tuple[float, str]:
    """1H EMA trend aligns with signal direction."""
    if signal == "NO TRADE":
        return 50.0, "No signal"
    aligned = (signal == "BUY" and bullish_1h) or (signal == "SELL" and not bullish_1h)
    return (100.0, "1H trend aligned") if aligned else (0.0, "1H trend OPPOSING signal")


def _f_mtf_trend(signal: str, bullish_15m: bool) -> tuple[float, str]:
    """15M EMA trend aligns with signal direction."""
    if signal == "NO TRADE":
        return 50.0, "No signal"
    aligned = (signal == "BUY" and bullish_15m) or (signal == "SELL" and not bullish_15m)
    return (100.0, "15M trend aligned") if aligned else (0.0, "15M trend OPPOSING signal")


def _f_micro_confirm(filter_result: dict | None, signal: str) -> tuple[float, str]:
    """M1/M5 micro-confirmation from signal_filter composite score."""
    if not filter_result:
        return 50.0, "Filter data unavailable"
    score = filter_result.get("composite_score", 50)
    if signal == "NO TRADE":
        return 50.0, "No signal to confirm"
    if not filter_result.get("allowed", True):
        reasons = "; ".join(filter_result.get("block_reasons", ["blocked"])[:2])
        return max(0.0, float(score) * 0.3), f"Blocked — {reasons}"
    return min(100.0, float(score)), f"Filter score {score}/100"


def _f_ema_strength(ema50_1h: float, ema200_1h: float, price: float) -> tuple[float, str]:
    """EMA separation as % of price — measures trend quality."""
    if price <= 0 or ema200_1h <= 0:
        return 50.0, "EMA data unavailable"
    sep_pct = abs(ema50_1h - ema200_1h) / ema200_1h * 100
    # <0.1% = compressed/flat, 0.1-0.5% = developing, >0.5% = strong
    if sep_pct >= 0.5:
        return 100.0, f"Strong trend — EMA sep {sep_pct:.2f}%"
    elif sep_pct >= 0.3:
        return 75.0, f"Developing trend — EMA sep {sep_pct:.2f}%"
    elif sep_pct >= 0.15:
        return 50.0, f"Weak trend — EMA sep {sep_pct:.2f}%"
    else:
        return 20.0, f"Flat/compressed — EMA sep {sep_pct:.2f}%"


def _f_rsi_health(rsi_5m: float, signal: str) -> tuple[float, str]:
    """RSI in healthy zone for the signal direction (not overbought for BUY etc.)."""
    if rsi_5m is None:
        return 50.0, "RSI unavailable"
    rsi = float(rsi_5m)
    if signal == "BUY":
        if rsi < RSI_OVERSOLD:
            return 100.0, f"RSI oversold {rsi:.1f} — ideal BUY zone"
        elif rsi <= 50:
            return 70.0, f"RSI healthy {rsi:.1f} for BUY"
        elif rsi <= 65:
            return 45.0, f"RSI elevated {rsi:.1f} — less ideal"
        else:
            return 10.0, f"RSI overbought {rsi:.1f} — risky BUY"
    elif signal == "SELL":
        if rsi > RSI_OVERBOUGHT:
            return 100.0, f"RSI overbought {rsi:.1f} — ideal SELL zone"
        elif rsi >= 50:
            return 70.0, f"RSI healthy {rsi:.1f} for SELL"
        elif rsi >= 35:
            return 45.0, f"RSI depressed {rsi:.1f} — less ideal"
        else:
            return 10.0, f"RSI oversold {rsi:.1f} — risky SELL"
    else:
        # NO TRADE — RSI middle = healthy
        dist = abs(rsi - 50)
        return max(20.0, 100.0 - dist * 1.5), f"RSI {rsi:.1f}"


def _f_atr_volatility(atr_ratio: float, volatility: str) -> tuple[float, str]:
    """ATR within appropriate range — not too calm, not shocked."""
    if volatility == "Low":
        return 40.0, f"Low volatility — spread dominates (ATR ×{atr_ratio:.1f})"
    elif volatility == "High":
        if atr_ratio >= 2.0:
            return 20.0, f"SHOCK volatility — ATR ×{atr_ratio:.1f} (too wide SL)"
        return 55.0, f"High volatility — wider stops needed (ATR ×{atr_ratio:.1f})"
    else:
        if 0.8 <= atr_ratio <= 1.5:
            return 90.0, f"Normal ATR (×{atr_ratio:.1f}) — ideal"
        elif atr_ratio < 0.8:
            return 55.0, f"Below-average ATR (×{atr_ratio:.1f})"
        else:
            return 60.0, f"Above-average ATR (×{atr_ratio:.1f})"


def _f_spread_quality(spread_pts: float | None, baseline: float | None) -> tuple[float, str]:
    """Spread relative to baseline — low spread = better fills."""
    if spread_pts is None or spread_pts <= 0:
        return 65.0, "Spread data unavailable"
    if baseline and baseline > 0:
        ratio = spread_pts / baseline
        if ratio <= 1.0:
            return 100.0, f"Tight spread {spread_pts:.1f}pt (×{ratio:.2f} baseline)"
        elif ratio <= 1.5:
            return 75.0, f"Normal spread {spread_pts:.1f}pt (×{ratio:.2f})"
        elif ratio <= 2.0:
            return 45.0, f"Wide spread {spread_pts:.1f}pt (×{ratio:.2f})"
        else:
            return 10.0, f"Abnormal spread {spread_pts:.1f}pt (×{ratio:.2f})"
    else:
        # No baseline — use absolute
        if spread_pts <= 2.0:
            return 90.0, f"Low spread {spread_pts:.1f}pt"
        elif spread_pts <= 5.0:
            return 65.0, f"Moderate spread {spread_pts:.1f}pt"
        else:
            return 30.0, f"High spread {spread_pts:.1f}pt"


def _f_risk_safety(risk_state: dict | None) -> tuple[float, str]:
    """Risk engine headroom — drawdown and losing streak safety."""
    if not risk_state:
        return 70.0, "Risk state unavailable"
    losses = int(risk_state.get("consecutive_losses", 0))
    daily_pnl = float(risk_state.get("daily_pnl", 0.0))
    trades_today = int(risk_state.get("trades_today", 0))
    balance = float(risk_state.get("balance", 10000.0))

    score = 100.0
    detail_parts = []

    # Losing streak penalty
    if losses >= 3:
        score -= 40
        detail_parts.append(f"Loss streak ×{losses}")
    elif losses >= 2:
        score -= 20
        detail_parts.append(f"Loss streak ×{losses}")
    elif losses >= 1:
        score -= 8
        detail_parts.append(f"1 recent loss")

    # Daily P&L penalty
    if balance > 0 and daily_pnl < 0:
        daily_loss_pct = abs(daily_pnl) / balance * 100
        if daily_loss_pct >= 3.0:
            score -= 30
            detail_parts.append(f"Daily loss −{daily_loss_pct:.1f}%")
        elif daily_loss_pct >= 1.5:
            score -= 15
            detail_parts.append(f"Daily loss −{daily_loss_pct:.1f}%")
        elif daily_loss_pct >= 0.5:
            score -= 5

    # Trade count
    if trades_today >= 4:
        score -= 10
        detail_parts.append(f"{trades_today} trades today")

    score = max(0.0, min(100.0, score))
    detail = ", ".join(detail_parts) if detail_parts else f"Risk headroom healthy (L×{losses})"
    return score, detail


def _f_anti_manipulation(micro_result: dict | None) -> tuple[float, str]:
    """Microstructure environment quality score."""
    if not micro_result or not micro_result.get("enabled"):
        return 70.0, "Microstructure data unavailable"
    env_score = float(micro_result.get("env_score", 70))
    grade = micro_result.get("env_grade", "?")
    warnings = micro_result.get("warning_count", 0)
    detail = f"Market quality {env_score:.0f}/100 [{grade}]"
    if warnings:
        detail += f" — {warnings} active warnings"
    return min(100.0, env_score), detail


def _f_breakout_integrity(micro_result: dict | None) -> tuple[float, str]:
    """False breakout shield status from microstructure engine."""
    if not micro_result:
        return 70.0, "No microstructure data"
    details = micro_result.get("details") or {}
    fb = details.get("false_breakout") or {}
    if fb.get("trap_detected"):
        score = max(0.0, float(fb.get("confirmation_score", 30)))
        return score, f"TRAP DETECTED — {fb.get('description', 'unknown')}"
    conf = float(fb.get("confirmation_score", 100))
    return min(100.0, conf), f"Breakout clean (conf {conf:.0f}/100)"


def _f_session_quality(micro_result: dict | None, session_label: str) -> tuple[float, str]:
    """Session liquidity and transition status."""
    if micro_result:
        details = micro_result.get("details") or {}
        si = details.get("session_intel") or {}
        liq = si.get("liquidity_quality", "")
        scores = {"PEAK": 100.0, "HIGH": 80.0, "LOW": 45.0, "VERY_LOW": 15.0}
        base = scores.get(liq, 65.0)
        if si.get("in_transition"):
            base = max(20.0, base - 20)
        return base, f"{liq or session_label} {'[TRANSITION]' if si.get('in_transition') else ''}"
    # Fallback to session label
    if "London" in session_label and "New York" in session_label:
        return 95.0, "London+NY overlap — peak liquidity"
    elif "London" in session_label or "New York" in session_label:
        return 80.0, f"{session_label} — active session"
    elif "Asia" in session_label:
        return 45.0, "Asia — lower XAUUSD liquidity"
    return 30.0, f"Low-activity session ({session_label})"


def _f_momentum(rsi_5m: float, signal: str) -> tuple[float, str]:
    """RSI directional trend momentum aligning with signal."""
    rsi = float(rsi_5m) if rsi_5m is not None else 50.0
    # Momentum = how strongly RSI supports the signal direction
    if signal == "BUY":
        # RSI rising from below midpoint = good momentum
        momentum_score = max(0.0, min(100.0, (50 - rsi) * 2 + 50)) if rsi < 50 else max(0.0, 100 - (rsi - 50) * 2)
        return momentum_score, f"BUY momentum RSI {rsi:.1f}"
    elif signal == "SELL":
        momentum_score = max(0.0, min(100.0, (rsi - 50) * 2 + 50)) if rsi > 50 else max(0.0, 100 - (50 - rsi) * 2)
        return momentum_score, f"SELL momentum RSI {rsi:.1f}"
    return 50.0, f"RSI {rsi:.1f} (no direction)"


def _f_confluences(
    bullish_1h: bool, bullish_15m: bool, signal: str,
    filter_allowed: bool, exec_approved: bool, ai_approved: bool,
    micro_ok: bool, rsi_aligned: bool,
) -> tuple[float, str]:
    """Count how many independent factors simultaneously agree with the signal."""
    if signal == "NO TRADE":
        return 50.0, "No signal — confluence N/A"

    bull = signal == "BUY"
    checks = [
        ("1H trend",   (bullish_1h and bull) or (not bullish_1h and not bull)),
        ("15M trend",  (bullish_15m and bull) or (not bullish_15m and not bull)),
        ("Signal filter", filter_allowed),
        ("Exec gate",  exec_approved),
        ("AI approval",ai_approved),
        ("Micro clean",micro_ok),
        ("RSI zone",   rsi_aligned),
    ]
    passing = [(name, ok) for name, ok in checks if ok]
    total   = len(checks)
    count   = len(passing)
    pct     = count / total

    score = min(100.0, pct * 100)
    return score, f"{count}/{total} confluences ({', '.join(n for n,_ in passing[:3])})"


def _f_ai_probability(ai_result: dict | None) -> tuple[float, str]:
    """Local AI trade probability score."""
    if not ai_result:
        return 65.0, "AI result unavailable"
    trade_filter = ai_result.get("trade_filter") or {}
    prob = trade_filter.get("probability_score")
    if prob is None:
        return 65.0, "AI probability not computed"
    prob = float(prob)
    recommendation = trade_filter.get("recommendation", "")
    return min(100.0, prob), f"AI prob {prob:.0f}%{' — ' + recommendation[:40] if recommendation else ''}"


def _f_historical_quality(
    ai_result: dict | None,
    setup_score: float,
    session_label: str,
    regime: str,
) -> tuple[float, str]:
    """Historical win rate in similar context (from AI optimizer data)."""
    if ai_result:
        optimizer = ai_result.get("optimizer") or {}
        recs = optimizer.get("recommendations") or []
        if recs:
            # Use the first recommendation's implied quality
            first_rec = recs[0] if isinstance(recs[0], str) else str(recs[0])
            if "strong" in first_rec.lower() or "excellent" in first_rec.lower():
                return 85.0, f"Historical context: favourable ({regime})"
            elif "avoid" in first_rec.lower() or "caution" in first_rec.lower():
                return 30.0, f"Historical context: caution ({regime})"
    # Fallback: scale from the setup_score (trade_score.py output)
    hist_score = max(0.0, min(100.0, float(setup_score) * 1.1))
    return hist_score, f"Historical proxy: setup {setup_score:.0f}/100 in {regime}"


# ── Adaptive weight calibration ─────────────────────────────────────────────────

def calibrate_weights_from_history(closed_trades: list) -> dict[str, float]:
    """
    Update factor weights based on which factors predicted winning trades.
    Uses simplified correlation: factors with higher scores in winning trades
    get a small weight boost (max ±2% per calibration round).
    """
    weights = _load_weights()
    if len(closed_trades) < 10:
        return weights

    winning = [t for t in closed_trades if t.get("result") == "WIN"]
    losing  = [t for t in closed_trades if t.get("result") == "LOSS"]

    if not winning or not losing:
        return weights

    # Look for entry_quality_factors stored on closed trades
    win_factors:  dict[str, list] = {k: [] for k in DEFAULT_WEIGHTS}
    loss_factors: dict[str, list] = {k: [] for k in DEFAULT_WEIGHTS}

    for t in winning[-30:]:
        for k in DEFAULT_WEIGHTS:
            v = t.get(f"eq_{k}")
            if v is not None:
                win_factors[k].append(float(v))

    for t in losing[-30:]:
        for k in DEFAULT_WEIGHTS:
            v = t.get(f"eq_{k}")
            if v is not None:
                loss_factors[k].append(float(v))

    calibration_log = []
    for k in DEFAULT_WEIGHTS:
        if not win_factors[k] or not loss_factors[k]:
            continue
        win_avg  = sum(win_factors[k]) / len(win_factors[k])
        loss_avg = sum(loss_factors[k]) / len(loss_factors[k])
        diff     = win_avg - loss_avg

        # If winners scored significantly higher on this factor → boost weight
        if diff > 10:
            adjustment = min(2.0, diff * 0.05)
            weights[k] = min(20.0, weights[k] + adjustment)
            calibration_log.append(f"{k}: +{adjustment:.2f} (win_avg={win_avg:.0f} loss_avg={loss_avg:.0f})")
        elif diff < -10:
            adjustment = min(2.0, abs(diff) * 0.05)
            weights[k] = max(2.0, weights[k] - adjustment)
            calibration_log.append(f"{k}: -{adjustment:.2f}")

    # Re-normalize to 100
    total = sum(weights.values())
    if total > 0:
        weights = {k: round(v * 100.0 / total, 3) for k, v in weights.items()}

    _save_weights(weights, calibration_log)
    return weights


# ── Main Engine ─────────────────────────────────────────────────────────────────

class EntryQualityEngine:
    """
    Call evaluate() every cycle to get the unified Entry Quality Score.
    Never raises — all errors caught internally.
    """

    def evaluate(
        self,
        *,
        signal: str,
        price: float,
        atr: float,
        rsi_5m: float,
        bullish_1h: bool,
        bullish_15m: bool,
        ema50_1h: float,
        ema200_1h: float,
        atr_ratio: float,
        volatility: str,
        session_label: str,
        regime: str,
        # From existing engines (all optional)
        filter_result: Optional[dict] = None,
        setup_score: float = 50.0,
        exec_approved: bool = True,
        adaptive_state: Optional[dict] = None,
        ai_result: Optional[dict] = None,
        micro_result: Optional[dict] = None,
        risk_state: Optional[dict] = None,
        spread_pts: Optional[float] = None,
        spread_baseline: Optional[float] = None,
        closed_trades: Optional[list] = None,
        timestamp: Optional[str] = None,
    ) -> dict:

        if not EQ_ENABLED:
            return self._disabled_result(signal)

        ts = timestamp or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

        try:
            weights = _load_weights()
            return self._compute(
                signal=signal, price=price, atr=atr, rsi_5m=rsi_5m,
                bullish_1h=bullish_1h, bullish_15m=bullish_15m,
                ema50_1h=ema50_1h, ema200_1h=ema200_1h,
                atr_ratio=atr_ratio, volatility=volatility,
                session_label=session_label, regime=regime,
                filter_result=filter_result, setup_score=setup_score,
                exec_approved=exec_approved, adaptive_state=adaptive_state,
                ai_result=ai_result, micro_result=micro_result,
                risk_state=risk_state, spread_pts=spread_pts,
                spread_baseline=spread_baseline,
                closed_trades=closed_trades or [],
                weights=weights, ts=ts,
            )
        except Exception as e:
            print(f"[entry_quality] evaluate error: {e}")
            return self._error_result(str(e), signal, ts)

    def _compute(
        self, *, signal, price, atr, rsi_5m, bullish_1h, bullish_15m,
        ema50_1h, ema200_1h, atr_ratio, volatility, session_label, regime,
        filter_result, setup_score, exec_approved, adaptive_state,
        ai_result, micro_result, risk_state, spread_pts, spread_baseline,
        closed_trades, weights, ts,
    ) -> dict:

        # ── Compute all 15 factor scores ──────────────────────────────────────
        rsi = float(rsi_5m) if rsi_5m is not None else 50.0
        rsi_aligned_buy  = rsi <= 50
        rsi_aligned_sell = rsi >= 50
        rsi_aligned = (signal == "BUY" and rsi_aligned_buy) or (signal == "SELL" and rsi_aligned_sell)

        filter_allowed = filter_result.get("allowed", True) if filter_result else True
        ai_approved_flag = (
            (ai_result.get("trade_filter") or {}).get("probability_score", 50) >= 42
        ) if ai_result else True
        micro_clean = not (micro_result or {}).get("hard_block", False)

        raw: dict[str, tuple[float, str]] = {
            "htf_trend":         _f_htf_trend(signal, bullish_1h),
            "mtf_trend":         _f_mtf_trend(signal, bullish_15m),
            "micro_confirm":     _f_micro_confirm(filter_result, signal),
            "ema_strength":      _f_ema_strength(ema50_1h, ema200_1h, price),
            "rsi_health":        _f_rsi_health(rsi, signal),
            "atr_volatility":    _f_atr_volatility(atr_ratio, volatility),
            "spread_quality":    _f_spread_quality(spread_pts, spread_baseline),
            "risk_safety":       _f_risk_safety(risk_state),
            "anti_manipulation": _f_anti_manipulation(micro_result),
            "breakout_integrity":_f_breakout_integrity(micro_result),
            "session_quality":   _f_session_quality(micro_result, session_label),
            "momentum":          _f_momentum(rsi, signal),
            "confluences":       _f_confluences(
                bullish_1h, bullish_15m, signal,
                filter_allowed, exec_approved, ai_approved_flag,
                micro_clean, rsi_aligned,
            ),
            "ai_probability":    _f_ai_probability(ai_result),
            "historical_quality":_f_historical_quality(ai_result, setup_score, session_label, regime),
        }

        # ── Weighted score ────────────────────────────────────────────────────
        total_weight = sum(weights.values())
        weighted_sum = sum(raw[k][0] * weights.get(k, DEFAULT_WEIGHTS[k]) for k in raw)
        final_score  = round(weighted_sum / total_weight, 1) if total_weight > 0 else 50.0
        final_score  = max(0.0, min(100.0, final_score))

        # ── Tier classification ───────────────────────────────────────────────
        if final_score >= EQ_HIGH_CONFIDENCE_THRESHOLD:
            tier        = "HIGH_CONFIDENCE"
            tier_label  = "High Confidence"
            tier_color  = "green"
            hard_block  = False
        elif final_score >= EQ_BLOCK_THRESHOLD:
            tier        = "NORMAL"
            tier_label  = "Normal"
            tier_color  = "amber"
            hard_block  = False
        else:
            tier        = "BLOCKED"
            tier_label  = "Blocked"
            tier_color  = "red"
            hard_block  = True

        # ── Lot adjustment recommendation ─────────────────────────────────────
        lot_boost = EQ_LOT_BOOST_FACTOR if tier == "HIGH_CONFIDENCE" else 1.0
        if adaptive_state:
            _adp_mult = float(adaptive_state.get("lot_multiplier", 1.0))
            lot_boost = round(lot_boost * _adp_mult, 3)

        # ── Build factor breakdown ────────────────────────────────────────────
        factors = {}
        for k, (score, detail) in raw.items():
            factors[k] = {
                "score":   round(score, 1),
                "detail":  detail,
                "weight":  round(weights.get(k, DEFAULT_WEIGHTS[k]), 2),
                "label":   FACTOR_LABELS[k],
                "contribution": round(score * weights.get(k, DEFAULT_WEIGHTS[k]) / total_weight, 2),
            }

        # ── Top accept / reject reasons ───────────────────────────────────────
        sorted_factors = sorted(factors.values(), key=lambda x: x["score"])
        weak_factors  = [f for f in sorted_factors if f["score"] < 40][:3]
        strong_factors= [f for f in reversed(sorted_factors) if f["score"] >= 75][:3]

        block_reasons  = [f["detail"] for f in weak_factors]  if weak_factors   else []
        accept_reasons = [f["detail"] for f in strong_factors] if strong_factors else []

        explanation = self._build_explanation(
            tier, final_score, signal, block_reasons, accept_reasons
        )

        # ── Adaptive calibration (runs every 20 calls if enough trades) ──────
        if len(closed_trades) > 0 and len(closed_trades) % 20 == 0:
            try:
                calibrate_weights_from_history(closed_trades)
            except Exception as ce:
                print(f"[entry_quality] calibration error (non-fatal): {ce}")

        # ── Result ────────────────────────────────────────────────────────────
        result = {
            "enabled":       True,
            "signal":        signal,
            "score":         final_score,
            "tier":          tier,
            "tier_label":    tier_label,
            "tier_color":    tier_color,
            "hard_block":    hard_block,
            "lot_boost":     lot_boost,
            "explanation":   explanation,
            "block_reasons": block_reasons,
            "accept_reasons":accept_reasons,
            "factors":       factors,
            "weights_used":  {k: round(v, 2) for k, v in weights.items()},
            "timestamp_utc": ts,
        }

        _write_state(result)
        self._log(result)
        return result

    def _build_explanation(
        self, tier: str, score: float, signal: str,
        block_reasons: list, accept_reasons: list,
    ) -> str:
        if tier == "BLOCKED":
            reasons = "; ".join(block_reasons[:2]) if block_reasons else "Multiple weak conditions"
            return f"Trade BLOCKED (score {score:.0f}/100) — {reasons}"
        elif tier == "HIGH_CONFIDENCE":
            strengths = "; ".join(accept_reasons[:2]) if accept_reasons else "Strong confluence"
            return f"HIGH CONFIDENCE {signal} (score {score:.0f}/100) — {strengths}"
        else:
            strengths = "; ".join(accept_reasons[:1]) if accept_reasons else "Conditions met"
            return f"Normal entry approved (score {score:.0f}/100) — {strengths}"

    def _log(self, result: dict) -> None:
        tier  = result["tier"]
        score = result["score"]
        icon  = "🔴" if tier == "BLOCKED" else ("🟢" if tier == "HIGH_CONFIDENCE" else "🟡")
        print(
            f"[EntryQuality] {icon} {tier} {score:.0f}/100 "
            f"signal={result['signal']} lot_boost={result['lot_boost']}"
        )

    def _disabled_result(self, signal: str) -> dict:
        return {
            "enabled":    False,
            "signal":     signal,
            "score":      65.0,
            "tier":       "NORMAL",
            "tier_label": "Normal",
            "tier_color": "amber",
            "hard_block": False,
            "lot_boost":  1.0,
            "explanation":"Entry quality engine disabled",
            "block_reasons":  [],
            "accept_reasons": [],
            "factors":    {},
            "weights_used":{},
            "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        }

    def _error_result(self, error: str, signal: str, ts: str) -> dict:
        return {
            "enabled":    True,
            "signal":     signal,
            "score":      50.0,
            "tier":       "NORMAL",
            "tier_label": "Normal (engine error)",
            "tier_color": "amber",
            "hard_block": False,
            "lot_boost":  1.0,
            "explanation":f"Engine error — {error}",
            "block_reasons":  [error],
            "accept_reasons": [],
            "factors":    {},
            "weights_used":{},
            "timestamp_utc": ts,
        }


# ── Convenience helpers ────────────────────────────────────────────────────────

def format_telegram_block(result: dict) -> str:
    if not result.get("enabled"):
        return ""
    score = result.get("score", 0)
    tier  = result.get("tier", "NORMAL")
    icon  = "🔴" if tier == "BLOCKED" else ("🟢" if tier == "HIGH_CONFIDENCE" else "🟡")
    expl  = result.get("explanation", "")
    block_reasons = result.get("block_reasons", [])
    return (
        f"── Entry Quality ──\n"
        f"{icon} Score: {score:.0f}/100 [{tier}]\n"
        f"📋 {expl}\n"
        + ("".join(f"⛔ {r}\n" for r in block_reasons[:2]) if block_reasons else "")
    )
