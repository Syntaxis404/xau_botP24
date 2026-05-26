"""
confidence_tracker.py
─────────────────────
Confidence Evolution System — tracks predicted setup scores vs actual outcomes
to calibrate the precision of the confidence scoring model over time.

For each closed trade, records:
  - predicted_score: the setup quality score computed before the trade
  - actual_result:   WIN (1) or LOSS (0)

Groups predictions into score buckets (0-9, 10-19, ..., 90-100).
For each bucket, tracks:
  - count:             total predictions in this bucket
  - wins:              actual wins
  - actual_win_rate:   wins / count
  - predicted_win_rate: bucket midpoint / 100 (what the score implies)
  - calibration_error: predicted_win_rate - actual_win_rate
                       > 0 means OVERCONFIDENT (score says 80%, reality is 60%)
                       < 0 means UNDERCONFIDENT
  - adjustment:        −calibration_error (scale score down/up)

The calibration is used by the learning engine to suggest adjusting the
minimum confidence threshold.

State: trades/confidence_calibration.json

Safety limits:
  - Minimum 10 predictions per bucket before calibration is considered valid
  - Calibration adjustment capped at ±20 points
  - Exponential decay: old results have less weight (α = 0.95 per new record)

Usage:
    from confidence_tracker import ConfidenceTracker

    tracker = ConfidenceTracker()
    tracker.record(predicted_score=74.0, actual_win=True)
    tracker.record(predicted_score=55.0, actual_win=False)
    tracker.save()
    report = tracker.get_calibration_report()
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any

_CAL_FILE    = os.path.join("trades", "confidence_calibration.json")
_MIN_COUNT   = 10           # min predictions before bucket is reliable
_MAX_ADJ     = 20.0         # max adjustment in score points
_DECAY       = 0.98         # decay factor per new record (EMA-style)


def _now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _bucket_label(score: float) -> str:
    """Map a score to its bucket label, e.g. 74.0 → '70-79'."""
    b = min(9, int(score // 10))
    return f"{b*10}-{b*10+9}"


def _bucket_midpoint(label: str) -> float:
    """Return the midpoint of a bucket, e.g. '70-79' → 75.0."""
    try:
        lo = int(label.split("-")[0])
        return lo + 5.0
    except Exception:
        return 50.0


class ConfidenceTracker:
    """Tracks predicted confidence scores vs actual trade outcomes."""

    def __init__(self) -> None:
        self._data = self._load()

    # ── Persistence ───────────────────────────────────────────────────────────

    def _load(self) -> dict:
        try:
            if os.path.isfile(_CAL_FILE):
                with open(_CAL_FILE) as f:
                    return json.load(f)
        except Exception:
            pass
        return {
            "updated_at":     None,
            "total_records":  0,
            "buckets":        {},
            "overall_error":  None,
            "brier_score":    None,
            "recommendation": None,
        }

    def save(self) -> None:
        os.makedirs("trades", exist_ok=True)
        self._data["updated_at"] = _now_utc()
        tmp = _CAL_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self._data, f, indent=2)
        os.replace(tmp, _CAL_FILE)

    # ── Record a prediction ───────────────────────────────────────────────────

    def record(
        self,
        predicted_score: float,
        actual_win:      bool,
        strategy:        str | None = None,
        session:         str | None = None,
    ) -> None:
        """
        Record one prediction vs outcome.

        predicted_score: setup quality score 0–100
        actual_win:      True = WIN, False = LOSS
        """
        label = _bucket_label(predicted_score)
        buckets: dict[str, Any] = self._data.setdefault("buckets", {})

        if label not in buckets:
            buckets[label] = {
                "label":             label,
                "midpoint":          _bucket_midpoint(label),
                "count":             0,
                "wins":              0,
                "ema_win_rate":      None,   # exponential moving average
                "actual_win_rate":   None,
                "predicted_win_rate": round(_bucket_midpoint(label) / 100, 3),
                "calibration_error": None,
                "adjustment":        None,
                "reliable":          False,
            }

        b = buckets[label]
        b["count"] += 1
        if actual_win:
            b["wins"] += 1

        # Simple win rate
        b["actual_win_rate"] = round(b["wins"] / b["count"], 3)

        # EMA win rate (more responsive to recent history)
        ema = b.get("ema_win_rate")
        outcome = 1.0 if actual_win else 0.0
        if ema is None:
            ema = outcome
        else:
            alpha = 1.0 - _DECAY
            ema = alpha * outcome + (1.0 - alpha) * ema
        b["ema_win_rate"] = round(ema, 3)

        # Calibration error: predicted - actual
        pred = b["predicted_win_rate"]
        actual = b["actual_win_rate"]
        b["calibration_error"] = round(pred - actual, 3)
        b["adjustment"] = round(
            max(-_MAX_ADJ, min(_MAX_ADJ, -b["calibration_error"] * 100)), 1
        )
        b["reliable"] = b["count"] >= _MIN_COUNT

        self._data["total_records"] = self._data.get("total_records", 0) + 1
        self._recompute_overall()

    # ── Aggregates ────────────────────────────────────────────────────────────

    def _recompute_overall(self) -> None:
        buckets = self._data.get("buckets", {})
        reliable = [b for b in buckets.values() if b.get("reliable")]

        if not reliable:
            return

        # Overall calibration error (mean across reliable buckets)
        errors = [b["calibration_error"] for b in reliable if b.get("calibration_error") is not None]
        if errors:
            self._data["overall_error"] = round(sum(errors) / len(errors), 3)

        # Brier score (mean squared error of predicted vs actual)
        brier_sum = 0.0
        n = 0
        for b in buckets.values():
            if b.get("count", 0) > 0:
                brier_sum += b["count"] * (b["predicted_win_rate"] - b["actual_win_rate"]) ** 2
                n += b["count"]
        if n > 0:
            self._data["brier_score"] = round(brier_sum / n, 4)

        # Auto-recommendation
        overall = self._data.get("overall_error", 0.0) or 0.0
        if abs(overall) < 0.05:
            rec = "✅ Score calibration is accurate (error < 5%)"
        elif overall > 0.1:
            rec = (
                f"⚠️ Model is OVERCONFIDENT by {overall*100:.0f}% — "
                "consider raising the minimum confidence threshold"
            )
        elif overall < -0.1:
            rec = (
                f"⚠️ Model is UNDERCONFIDENT by {abs(overall)*100:.0f}% — "
                "consider lowering the minimum confidence threshold"
            )
        else:
            rec = f"ℹ️ Minor calibration error: {overall*100:+.0f}% — monitoring"
        self._data["recommendation"] = rec

    def get_calibration_report(self) -> dict:
        """Return the full calibration state."""
        return dict(self._data)

    def get_adjustment_for_score(self, score: float) -> float:
        """
        Return the calibration adjustment for a given score.
        Positive = score should be higher; negative = should be lower.
        """
        label = _bucket_label(score)
        b = self._data.get("buckets", {}).get(label, {})
        if not b.get("reliable"):
            return 0.0
        return b.get("adjustment", 0.0)


# ── Module-level singleton ────────────────────────────────────────────────────

_tracker: ConfidenceTracker | None = None


def get_tracker() -> ConfidenceTracker:
    global _tracker
    if _tracker is None:
        _tracker = ConfidenceTracker()
    return _tracker


def record_prediction(predicted_score: float, actual_win: bool, **kwargs) -> None:
    """Convenience: record one prediction and auto-save."""
    t = get_tracker()
    t.record(predicted_score, actual_win, **kwargs)
    t.save()
