"""
filter_evolution.py
───────────────────
Smart Filter Evolution — gradually adjusts signal filter thresholds based on
statistical feedback from the learning engine.

IMPORTANT: This module evolves parameters INCREMENTALLY with hard safety limits.
It is NOT allowed to make sudden changes. All adjustments:
  - Are capped at ±5% of the current value per evolution cycle
  - Respect hard minimum/maximum bounds
  - Require statistical confidence (min N trades per analysis)
  - Are stored in a separate file (never modify config.py)

The evolved values act as an OVERRIDE LAYER on top of config.py defaults.
Both bot engines (paper_trading, mt5_trading) check this file FIRST and
fall back to config.py if no evolved value exists.

Parameters tracked:
  min_confidence_score    [30, 90]     minimum setup score to trade
  rsi_oversold_buy        [20, 45]     RSI threshold for BUY signal
  rsi_overbought_sell     [55, 80]     RSI threshold for SELL signal
  min_atr_factor          [0.3, 2.5]   minimum ATR multiplier
  max_spread_tolerance    [0.5, 3.0]   spread tolerance as multiple of baseline
  session_weights         dict         session preference weights [0.1, 1.0]

State: trades/filter_evolution.json

Usage:
    from filter_evolution import FilterEvolution

    fe = FilterEvolution()
    fe.evolve_from_learning()   # run after learning_engine.run_learning_cycle()
    params = fe.get_all()
    min_score = params.get("min_confidence_score", 55)
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any

_FILTER_FILE = os.path.join("trades", "filter_evolution.json")

# ── Safety bounds ─────────────────────────────────────────────────────────────

_BOUNDS: dict[str, tuple[float, float]] = {
    "min_confidence_score": (30.0,  90.0),
    "rsi_oversold_buy":     (20.0,  45.0),
    "rsi_overbought_sell":  (55.0,  80.0),
    "min_atr_factor":       (0.3,   2.5),
    "max_spread_tolerance": (0.5,   3.0),
}

# ── Defaults (must match config.py) ──────────────────────────────────────────

_DEFAULTS: dict[str, float] = {
    "min_confidence_score": 55.0,
    "rsi_oversold_buy":     30.0,
    "rsi_overbought_sell":  70.0,
    "min_atr_factor":       0.5,
    "max_spread_tolerance": 1.0,
}

_MAX_STEP   = 0.05   # max fractional change per evolution cycle (5%)
_MIN_TRADES = 20     # minimum total trades before filter evolution


def _now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _step(current: float, target: float, param: str) -> float:
    """Move current toward target by at most _MAX_STEP fraction."""
    lo, hi   = _BOUNDS.get(param, (current * 0.5, current * 2))
    max_delta = abs(current) * _MAX_STEP
    delta     = target - current
    if abs(delta) > max_delta:
        delta = max_delta if delta > 0 else -max_delta
    return _clamp(current + delta, lo, hi)


class FilterEvolution:
    """Manages gradually-evolved filter thresholds."""

    def __init__(self) -> None:
        self._data = self._load()

    def _load(self) -> dict:
        try:
            if os.path.isfile(_FILTER_FILE):
                with open(_FILTER_FILE) as f:
                    return json.load(f)
        except Exception:
            pass
        return {
            "updated_at":       None,
            "evolution_cycles": 0,
            "total_trades_seen": 0,
            "params":           dict(_DEFAULTS),
            "history":          [],
            "note": (
                "Filter values evolve gradually based on real trade outcomes. "
                "Hard bounds prevent extreme adjustments."
            ),
        }

    def save(self) -> None:
        os.makedirs("trades", exist_ok=True)
        self._data["updated_at"] = _now_utc()
        tmp = _FILTER_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self._data, f, indent=2)
        os.replace(tmp, _FILTER_FILE)

    # ── Query ─────────────────────────────────────────────────────────────────

    def get(self, param: str) -> float:
        """Return the evolved value for a parameter, or its default."""
        return self._data["params"].get(param, _DEFAULTS.get(param, 0.0))

    def get_all(self) -> dict[str, float]:
        """Return all evolved parameter values."""
        return dict(self._data["params"])

    def get_with_defaults(self) -> dict[str, Any]:
        """Return all parameters with metadata."""
        params = {}
        for k, default in _DEFAULTS.items():
            current = self._data["params"].get(k, default)
            lo, hi  = _BOUNDS.get(k, (0, 9999))
            drift   = round(current - default, 2)
            params[k] = {
                "current": round(current, 2),
                "default": default,
                "drift":   drift,
                "drift_pct": round(drift / default * 100, 1) if default != 0 else 0,
                "bounds": [lo, hi],
                "evolved": abs(drift) > 0.01,
            }
        return params

    # ── Evolution ─────────────────────────────────────────────────────────────

    def evolve_from_learning(self, learning_state: dict | None = None) -> dict[str, Any]:
        """
        Apply one evolution step based on the latest learning engine output.

        Returns a dict describing what changed.
        """
        # Load learning state if not provided
        if learning_state is None:
            try:
                from learning_engine import get_state
                learning_state = get_state()
            except Exception:
                learning_state = {}

        total_trades = learning_state.get("total_analyzed", 0)
        if total_trades < _MIN_TRADES:
            return {
                "evolved": False,
                "reason":  f"Only {total_trades} trades — need {_MIN_TRADES} minimum",
                "changes": [],
            }

        suggestions = learning_state.get("filter_suggestions", {})
        params      = self._data["params"]
        changes: list[dict] = []

        # ── Apply each suggestion with safety step ─────────────────────────
        for param, suggestion in suggestions.items():
            if param not in _BOUNDS:
                continue   # unknown parameter — skip
            if suggestion.get("confidence") not in ("high", "medium", None):
                continue   # low confidence — skip

            current   = params.get(param, _DEFAULTS.get(param, 0.0))
            suggested = float(suggestion.get("suggested", current))
            new_val   = _step(current, suggested, param)

            if abs(new_val - current) > 0.001:
                params[param] = round(new_val, 3)
                changes.append({
                    "param":     param,
                    "old":       round(current, 3),
                    "new":       round(new_val, 3),
                    "target":    round(suggested, 3),
                    "reason":    suggestion.get("reason", ""),
                })

        # ── Also evolve min_confidence from score analysis ─────────────────
        by_score = learning_state.get("patterns", {}).get("by_score", {})
        overall_wr = learning_state.get("summary", {}).get("overall_wr")
        if by_score and overall_wr is not None:
            # Find lowest score bucket where WR beats overall
            profitable = []
            for bucket, d in by_score.items():
                wr = d.get("win_rate")
                if wr is not None and wr > overall_wr and d.get("total", 0) >= 5:
                    try:
                        profitable.append(int(bucket.split("-")[0]))
                    except Exception:
                        pass
            if profitable:
                optimal = float(min(profitable))
                current = params.get("min_confidence_score", _DEFAULTS["min_confidence_score"])
                new_val = _step(current, optimal, "min_confidence_score")
                if abs(new_val - current) > 0.01:
                    params["min_confidence_score"] = round(new_val, 1)
                    changes.append({
                        "param":  "min_confidence_score",
                        "old":    round(current, 1),
                        "new":    round(new_val, 1),
                        "target": optimal,
                        "reason": "Score analysis: below this threshold WR drops",
                    })

        # Track evolution history
        if changes:
            self._data["evolution_cycles"] = self._data.get("evolution_cycles", 0) + 1
            self._data["total_trades_seen"] = total_trades
            history = self._data.get("history", [])
            history.append({
                "ts":      _now_utc(),
                "changes": changes,
                "trades":  total_trades,
            })
            self._data["history"] = history[-50:]   # keep last 50 cycles
            self.save()
            print(
                f"[FilterEvolution] Cycle #{self._data['evolution_cycles']}: "
                f"{len(changes)} parameter(s) evolved"
            )
        else:
            print("[FilterEvolution] No changes needed this cycle")

        return {
            "evolved":  len(changes) > 0,
            "cycles":   self._data.get("evolution_cycles", 0),
            "changes":  changes,
        }

    def reset_to_defaults(self) -> None:
        """Emergency: reset all parameters to config.py defaults."""
        self._data["params"] = dict(_DEFAULTS)
        self._data["history"].append({
            "ts":    _now_utc(),
            "event": "RESET_TO_DEFAULTS",
        })
        self.save()
        print("[FilterEvolution] ⚠️ Reset to defaults")


# ── Module-level singleton ────────────────────────────────────────────────────

_fe: FilterEvolution | None = None


def get_filter_evolution() -> FilterEvolution:
    global _fe
    if _fe is None:
        _fe = FilterEvolution()
    return _fe


def get_evolved_param(name: str) -> float | None:
    """Return an evolved parameter value, or None to use config.py default."""
    fe = get_filter_evolution()
    val = fe.get(name)
    default = _DEFAULTS.get(name)
    if default is not None and abs(val - default) < 0.001:
        return None   # not evolved — caller should use config default
    return val
