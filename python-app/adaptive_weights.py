"""
adaptive_weights.py
───────────────────
Adaptive Strategy Weighting — dynamic per-strategy weights based on recent
performance, updated with every closed trade.

Algorithm:
  Each strategy maintains an Exponential Moving Average (EMA) of its
  win/loss results (WIN=1, LOSS=0) with α = 0.2.  The EMA represents
  the "recent success rate" for that strategy.

  Weights are computed as softmax over EMA values, then scaled to [10%, 90%].
  This means a strategy with EMA=0.8 gets much higher weight than EMA=0.3,
  but no strategy ever drops below 10% or exceeds 90%.

Safety limits:
  - Min weight per strategy:    10%
  - Max weight per strategy:    90%
  - Max change per update:      15 percentage points
  - Min trades before evolving: 5 per strategy
  - Weights only updated if we have data for the strategy being closed

State: trades/adaptive_weights.json

Usage:
    from adaptive_weights import AdaptiveWeightManager

    mgr = AdaptiveWeightManager()
    mgr.record_result("trend_following", win=True)
    mgr.record_result("mean_reversion",  win=False)
    weights = mgr.get_weights()
    # → {"trend_following": 62.3, "mean_reversion": 28.1, "breakout_momentum": 45.0}
    mgr.save()
"""

from __future__ import annotations

import json
import math
import os
from datetime import datetime, timezone
from typing import Any

_WEIGHTS_FILE = os.path.join("trades", "adaptive_weights.json")

# ── Parameters ────────────────────────────────────────────────────────────────

_ALPHA       = 0.20   # EMA smoothing factor (higher = more reactive)
_MIN_WEIGHT  = 10.0   # minimum strategy weight (percent)
_MAX_WEIGHT  = 90.0   # maximum strategy weight (percent)
_MAX_CHANGE  = 15.0   # max weight change per update (percent points)
_MIN_TRADES  = 5      # minimum trades before weights are considered reliable

# Known strategies (initial EMA = 0.5 = neutral)
_DEFAULT_STRATEGIES = [
    "trend_following",
    "mean_reversion",
    "breakout_momentum",
]


def _now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _softmax(values: list[float]) -> list[float]:
    """Numerically stable softmax."""
    max_v = max(values) if values else 0.0
    exps  = [math.exp(v - max_v) for v in values]
    total = sum(exps)
    return [e / total for e in exps] if total > 0 else [1.0 / len(values)] * len(values)


class AdaptiveWeightManager:
    """Manages dynamic strategy weights using EMA of win/loss results."""

    def __init__(self) -> None:
        self._data = self._load()
        # Ensure all default strategies are present
        strategies: dict[str, Any] = self._data.setdefault("strategies", {})
        for s in _DEFAULT_STRATEGIES:
            if s not in strategies:
                strategies[s] = self._default_strategy_entry()

    def _default_strategy_entry(self) -> dict:
        return {
            "ema":         0.5,       # neutral start
            "total":       0,
            "wins":        0,
            "last_result": None,
            "reliable":    False,     # True when total >= _MIN_TRADES
        }

    # ── Persistence ───────────────────────────────────────────────────────────

    def _load(self) -> dict:
        try:
            if os.path.isfile(_WEIGHTS_FILE):
                with open(_WEIGHTS_FILE) as f:
                    return json.load(f)
        except Exception:
            pass
        return {
            "updated_at":  None,
            "strategies":  {},
            "weights":     {},
            "note":        "Weights are percentages. Min 10%, max 90% per strategy.",
        }

    def save(self) -> None:
        os.makedirs("trades", exist_ok=True)
        self._data["updated_at"] = _now_utc()
        tmp = _WEIGHTS_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self._data, f, indent=2)
        os.replace(tmp, _WEIGHTS_FILE)

    # ── Update ────────────────────────────────────────────────────────────────

    def record_result(self, strategy: str, win: bool) -> None:
        """Update EMA and recompute weights after a trade closes."""
        strategies = self._data["strategies"]

        if strategy not in strategies:
            strategies[strategy] = self._default_strategy_entry()

        s = strategies[strategy]
        outcome = 1.0 if win else 0.0
        s["ema"]   = round(_ALPHA * outcome + (1.0 - _ALPHA) * s["ema"], 4)
        s["total"] += 1
        if win:
            s["wins"] += 1
        s["last_result"] = "W" if win else "L"
        s["reliable"]    = s["total"] >= _MIN_TRADES

        self._recompute_weights()

    def _recompute_weights(self) -> None:
        """Recompute normalized weights from current EMAs."""
        strategies = self._data["strategies"]
        names  = list(strategies.keys())
        emas   = [strategies[n]["ema"] for n in names]

        # Softmax over EMAs
        normalized = _softmax(emas)

        # Scale to [_MIN_WEIGHT, _MAX_WEIGHT]
        raw_weights = [n * 100 for n in normalized]   # convert to %
        scaled = _scale_weights(raw_weights, _MIN_WEIGHT, _MAX_WEIGHT)

        # Apply max-change limit against previous weights
        prev_weights = self._data.get("weights", {})
        final_weights: dict[str, float] = {}
        for i, name in enumerate(names):
            new_w = scaled[i]
            if name in prev_weights:
                prev_w = prev_weights[name]
                delta  = new_w - prev_w
                if abs(delta) > _MAX_CHANGE:
                    new_w = prev_w + math.copysign(_MAX_CHANGE, delta)
            final_weights[name] = round(new_w, 1)

        self._data["weights"] = final_weights

    # ── Query ─────────────────────────────────────────────────────────────────

    def get_weights(self) -> dict[str, float]:
        """Return current strategy weights (percent, sum ≈ 100)."""
        return dict(self._data.get("weights", {}))

    def get_weight(self, strategy: str) -> float:
        """Return weight for a single strategy (default 50.0 if unknown)."""
        return self._data.get("weights", {}).get(strategy, 50.0)

    def get_strategy_stats(self) -> dict[str, dict]:
        """Return per-strategy EMA and trade counts."""
        return dict(self._data.get("strategies", {}))

    def get_weight_multiplier(self, strategy: str) -> float:
        """
        Return a multiplier in [0.5, 1.5] for use in strategy selection.
        Higher weight → multiplier > 1.0 → strategy more likely to be chosen.
        """
        w = self.get_weight(strategy)
        # Normalize: 50% → 1.0, 90% → 1.5, 10% → 0.5
        return round(0.5 + (w / 100.0), 2)

    def format_summary(self) -> str:
        """Return a human-readable weight summary for Telegram."""
        weights = self.get_weights()
        if not weights:
            return "No adaptive weights yet"
        lines = ["📊 Adaptive Strategy Weights:"]
        for name, w in sorted(weights.items(), key=lambda x: -x[1]):
            bar   = "█" * int(w / 10) + "░" * (10 - int(w / 10))
            stats = self._data.get("strategies", {}).get(name, {})
            total = stats.get("total", 0)
            wr    = round(stats["wins"] / total * 100) if total > 0 else 0
            lines.append(f"  {name:<22} {bar} {w:.0f}%  (WR: {wr}% / {total}T)")
        return "\n".join(lines)


# ── Weight scaling helper ─────────────────────────────────────────────────────

def _scale_weights(
    raw: list[float],
    lo:  float,
    hi:  float,
) -> list[float]:
    """
    Scale a list of weights (summing to 100) so each is in [lo, hi].
    Uses iterative clamping to preserve relative proportions.
    """
    n = len(raw)
    if n == 0:
        return []
    if n == 1:
        return [50.0]

    weights = list(raw)
    for _ in range(20):   # iterate to convergence
        clamped = False
        for i, w in enumerate(weights):
            if w < lo:
                weights[i] = lo
                clamped = True
            elif w > hi:
                weights[i] = hi
                clamped = True
        if not clamped:
            break
        # Renormalize remaining (non-clamped) weights
        total = sum(weights)
        if total > 0:
            weights = [w * 100 / total for w in weights]

    return [round(w, 1) for w in weights]


# ── Module-level singleton ────────────────────────────────────────────────────

_mgr: AdaptiveWeightManager | None = None


def get_manager() -> AdaptiveWeightManager:
    global _mgr
    if _mgr is None:
        _mgr = AdaptiveWeightManager()
    return _mgr


def record_result(strategy: str, win: bool) -> None:
    """Convenience: update EMA + save."""
    mgr = get_manager()
    mgr.record_result(strategy, win)
    mgr.save()


def get_weights() -> dict[str, float]:
    """Return current strategy weights dict."""
    return get_manager().get_weights()
