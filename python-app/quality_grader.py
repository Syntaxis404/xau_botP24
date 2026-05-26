"""
quality_grader.py
─────────────────
Operation Quality Grading — assigns A+/A/B/C/D grades to every closed trade.

Grade is computed from 6 weighted dimensions:

  Score quality    30%  — setup quality score (0–100)
  Result           30%  — WIN adds +30, LOSS subtracts based on R:R respect
  Regime fit       15%  — regime matched strategy expectations
  Session quality  10%  — London/New_York preferred
  Spread quality   10%  — low spread = quality execution
  Execution        5%   — latency, slippage

Grade thresholds:
  A+ ≥ 85   "Excellent — textbook execution"
  A  ≥ 70   "Good — solid technical setup"
  B  ≥ 55   "Acceptable — met minimum criteria"
  C  ≥ 40   "Below average — marginal conditions"
  D  < 40   "Poor — should not have been taken"

Aggregate grades are saved to trades/quality_grades.json.

Usage:
    from quality_grader import grade_trade, get_stats

    grade_result = grade_trade(
        result="WIN", score=74.0, regime="Trending Up",
        strategy="trend_following", session="London",
        spread_pts=12.5, pnl_usd=14.85, sl_dist=12.0, tp_dist=30.0,
    )
    print(grade_result["grade"])  # "A"
    print(grade_result["points"]) # 72.5
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any

_GRADES_FILE = os.path.join("trades", "quality_grades.json")

# ── Grade thresholds ──────────────────────────────────────────────────────────

_THRESHOLDS = [
    (85, "A+", "Excellent — textbook execution"),
    (70, "A",  "Good — solid technical setup"),
    (55, "B",  "Acceptable — met minimum criteria"),
    (40, "C",  "Below average — marginal conditions"),
    (0,  "D",  "Poor — should not have been taken"),
]

# ── Session quality map ───────────────────────────────────────────────────────

_SESSION_QUALITY = {
    "London":   1.0,
    "New_York": 0.9,
    "New York": 0.9,
    "London-NY Overlap": 1.0,
    "Asian":    0.4,
    "Off":      0.2,
    "Unknown":  0.5,
}

# ── Regime × strategy fit matrix ─────────────────────────────────────────────

_REGIME_STRATEGY_FIT: dict[str, dict[str, float]] = {
    "Trending Up": {
        "trend_following":    1.0,
        "breakout_momentum":  0.8,
        "mean_reversion":     0.3,
    },
    "Trending Down": {
        "trend_following":    1.0,
        "breakout_momentum":  0.8,
        "mean_reversion":     0.3,
    },
    "Ranging": {
        "mean_reversion":     1.0,
        "trend_following":    0.3,
        "breakout_momentum":  0.5,
    },
    "Unknown": {
        "trend_following":    0.6,
        "mean_reversion":     0.6,
        "breakout_momentum":  0.6,
    },
}


def _get_regime_fit(regime: str, strategy: str) -> float:
    regime_map = _REGIME_STRATEGY_FIT.get(regime, _REGIME_STRATEGY_FIT["Unknown"])
    # Try exact match, then partial match
    if strategy in regime_map:
        return regime_map[strategy]
    for k, v in regime_map.items():
        if k in strategy or strategy in k:
            return v
    return 0.6   # neutral default


def _spread_quality(spread_pts: float | None) -> float:
    """Convert spread_pts to a quality factor [0, 1]."""
    if spread_pts is None:
        return 0.7   # assume moderate
    if spread_pts <= 10:
        return 1.0
    if spread_pts <= 20:
        return 0.85
    if spread_pts <= 35:
        return 0.65
    if spread_pts <= 50:
        return 0.45
    return 0.2


def _result_factor(result: str, pnl_usd: float, sl_dist: float, tp_dist: float) -> float:
    """Score the result based on outcome and R:R discipline."""
    if result == "WIN":
        # Full credit if TP was well-placed (RR ≥ 1.5)
        rr = tp_dist / sl_dist if sl_dist > 0 else 1.0
        return min(1.0, 0.7 + 0.2 * min(rr, 2.0))
    elif result == "LOSS":
        # Partial credit — SL respected = still disciplined
        # If loss is close to expected (hit SL), give moderate credit
        expected_loss = sl_dist * 100 * 0.05   # rough estimate
        if pnl_usd < 0 and abs(pnl_usd) <= expected_loss * 1.5:
            return 0.3   # respected stop
        return 0.1   # runaway or excessive loss
    return 0.5


def _score_quality(score: float | None) -> float:
    """Normalize setup score 0–100 to [0, 1]."""
    if score is None:
        return 0.5
    return min(1.0, max(0.0, score / 100.0))


# ── Core grading function ─────────────────────────────────────────────────────

def grade_trade(
    *,
    result:     str,
    score:      float | None = None,
    regime:     str          = "Unknown",
    strategy:   str          = "unknown",
    session:    str          = "Unknown",
    spread_pts: float | None = None,
    pnl_usd:    float        = 0.0,
    sl_dist:    float        = 10.0,    # distance entry → SL in pts
    tp_dist:    float        = 20.0,    # distance entry → TP in pts
    latency_ms: float | None = None,
) -> dict:
    """
    Grade a closed trade.

    Returns:
        {
          "grade":       "A",
          "label":       "Good — solid technical setup",
          "points":      72.5,     # raw score 0-100
          "components":  {...},    # breakdown per dimension
        }
    """
    # ── Dimension scores (each 0–1) ───────────────────────────────────────────
    d_score    = _score_quality(score)
    d_result   = _result_factor(result, pnl_usd, sl_dist, tp_dist)
    d_regime   = _get_regime_fit(regime, strategy)
    d_session  = _SESSION_QUALITY.get(session, 0.5)
    d_spread   = _spread_quality(spread_pts)
    d_exec     = 1.0 if (latency_ms is None or latency_ms < 100) else max(0.3, 1.0 - latency_ms / 1000)

    # ── Weighted sum → 0–100 ─────────────────────────────────────────────────
    points = (
        d_score   * 30.0 +
        d_result  * 30.0 +
        d_regime  * 15.0 +
        d_session * 10.0 +
        d_spread  * 10.0 +
        d_exec    *  5.0
    )
    points = round(points, 1)

    # ── Grade lookup ──────────────────────────────────────────────────────────
    grade = "D"
    label = "Poor — should not have been taken"
    for threshold, g, lbl in _THRESHOLDS:
        if points >= threshold:
            grade, label = g, lbl
            break

    return {
        "grade":  grade,
        "label":  label,
        "points": points,
        "components": {
            "score_quality":  round(d_score   * 30, 1),
            "result":         round(d_result  * 30, 1),
            "regime_fit":     round(d_regime  * 15, 1),
            "session_quality":round(d_session * 10, 1),
            "spread_quality": round(d_spread  * 10, 1),
            "execution":      round(d_exec    *  5, 1),
        },
    }


# ── Aggregate stats ───────────────────────────────────────────────────────────

def _load_grades() -> dict:
    try:
        with open(_GRADES_FILE) as f:
            return json.load(f)
    except Exception:
        return {
            "updated_at": None,
            "total_graded": 0,
            "distribution": {"A+": 0, "A": 0, "B": 0, "C": 0, "D": 0},
            "avg_points": 0.0,
            "recent": [],
        }


def record_grade(grade_result: dict, context: dict | None = None) -> None:
    """Append a grade to the aggregate stats file."""
    os.makedirs("trades", exist_ok=True)
    data = _load_grades()

    data["total_graded"] = data.get("total_graded", 0) + 1
    dist = data.setdefault("distribution", {"A+": 0, "A": 0, "B": 0, "C": 0, "D": 0})
    g = grade_result.get("grade", "D")
    dist[g] = dist.get(g, 0) + 1

    # Rolling average of points
    n = data["total_graded"]
    old_avg = data.get("avg_points", 0.0)
    data["avg_points"] = round(old_avg + (grade_result["points"] - old_avg) / n, 2)

    # Keep last 100 recent grades
    recent = data.get("recent", [])
    entry: dict[str, Any] = {
        "grade":  g,
        "points": grade_result["points"],
        "ts":     datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    if context:
        entry["strategy"] = context.get("strategy")
        entry["session"]  = context.get("session")
        entry["result"]   = context.get("result")
    recent.append(entry)
    data["recent"] = recent[-100:]
    data["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    tmp = _GRADES_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, _GRADES_FILE)


def get_stats() -> dict:
    """Return aggregate quality grade statistics."""
    return _load_grades()
