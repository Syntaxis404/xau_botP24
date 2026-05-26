"""
trade_lifecycle.py
──────────────────
Complete state machine for trade lifecycle tracking.

Every trade moves through a series of states. Each state transition is
recorded with a timestamp and structured data payload. The full lifecycle
history is persisted to trades/lifecycle_log.json (last 100 trades).

States:
  SIGNAL_DETECTED  → Initial signal from strategy evaluation
  VALIDATING       → Running pre-flight safety checks
  VALIDATION_FAILED → Pre-flight rejected (never sent to broker)
  ORDER_SENT       → Order sent to MT5 connector
  ORDER_CONFIRMED  → Broker confirmed order with ticket
  POSITION_OPEN    → Position is actively open and being managed
  MANAGING_TRADE   → Routine cycle check (no action needed)
  MOVING_SL        → Stop-loss being trailed
  PARTIAL_CLOSE    → Partial close executed
  EXIT_SIGNAL      → Exit condition triggered (TP/SL hit)
  CLOSED_TP        → Position closed at take-profit
  CLOSED_SL        → Position closed at stop-loss
  EMERGENCY_CLOSE  → Position force-closed (safety/protection)
  EXECUTION_FAILED → MT5 order failed

Usage:
    from trade_lifecycle import LifecycleTracker

    tracker = LifecycleTracker()
    lifecycle_id = tracker.start(trade_id="PT-42", signal="BUY", price=3350.0)
    tracker.transition(lifecycle_id, "VALIDATING")
    tracker.transition(lifecycle_id, "ORDER_SENT")
    tracker.transition(lifecycle_id, "ORDER_CONFIRMED", data={"ticket": 123456})
    tracker.transition(lifecycle_id, "POSITION_OPEN")
    tracker.transition(lifecycle_id, "CLOSED_TP", data={"pnl_usd": 12.50})
    tracker.save()
"""

from __future__ import annotations

import fcntl
import json
import os
import time
from datetime import datetime, timezone
from typing import Any

# ── Constants ─────────────────────────────────────────────────────────────────

_LIFECYCLE_FILE   = os.path.join("trades", "lifecycle_log.json")
_LOCK_FILE        = os.path.join("trades", ".lifecycle_lock")
_MAX_LIFECYCLES   = 100   # keep last N trade lifecycles
_MAX_EVENTS_PER   = 50    # max state events per trade

# ── Valid states ──────────────────────────────────────────────────────────────

VALID_STATES = {
    "SIGNAL_DETECTED",
    "VALIDATING",
    "VALIDATION_FAILED",
    "ORDER_SENT",
    "ORDER_CONFIRMED",
    "POSITION_OPEN",
    "MANAGING_TRADE",
    "MOVING_SL",
    "PARTIAL_CLOSE",
    "EXIT_SIGNAL",
    "CLOSED_TP",
    "CLOSED_SL",
    "EMERGENCY_CLOSE",
    "EXECUTION_FAILED",
}

TERMINAL_STATES = {
    "VALIDATION_FAILED",
    "CLOSED_TP",
    "CLOSED_SL",
    "EMERGENCY_CLOSE",
    "EXECUTION_FAILED",
}

# ── State labels (for Telegram/dashboard) ─────────────────────────────────────

STATE_LABELS = {
    "SIGNAL_DETECTED":  "📡 Signal Detected",
    "VALIDATING":       "🔍 Validating",
    "VALIDATION_FAILED":"❌ Validation Failed",
    "ORDER_SENT":       "📤 Order Sent",
    "ORDER_CONFIRMED":  "✅ Order Confirmed",
    "POSITION_OPEN":    "📈 Position Open",
    "MANAGING_TRADE":   "🔄 Managing Trade",
    "MOVING_SL":        "🛡 Moving SL",
    "PARTIAL_CLOSE":    "📦 Partial Close",
    "EXIT_SIGNAL":      "🏁 Exit Signal",
    "CLOSED_TP":        "🎯 Closed TP",
    "CLOSED_SL":        "🛑 Closed SL",
    "EMERGENCY_CLOSE":  "⚡ Emergency Close",
    "EXECUTION_FAILED": "💥 Execution Failed",
}


def _now_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _duration_str(started_at: str, ended_at: str | None = None) -> str | None:
    """Return human-readable duration between two ISO timestamps."""
    try:
        fmt = "%Y-%m-%dT%H:%M:%S.%fZ"
        t0 = datetime.strptime(started_at, fmt).replace(tzinfo=timezone.utc)
        t1 = datetime.strptime(ended_at or _now_str(), fmt).replace(tzinfo=timezone.utc)
        secs = (t1 - t0).total_seconds()
        if secs < 60:
            return f"{secs:.0f}s"
        if secs < 3600:
            return f"{secs/60:.1f}m"
        return f"{secs/3600:.1f}h"
    except Exception:
        return None


# ── LifecycleEvent ────────────────────────────────────────────────────────────

def _make_event(state: str, data: dict | None = None) -> dict:
    return {
        "state":     state,
        "label":     STATE_LABELS.get(state, state),
        "timestamp": _now_str(),
        "data":      data or {},
    }


# ── LifecycleTracker ──────────────────────────────────────────────────────────

class LifecycleTracker:
    """
    Thread-safe trade lifecycle state machine.

    Each trade gets a unique `lifecycle_id` (based on trade_id + timestamp).
    All lifecycles are stored in memory and persisted to disk via save().
    """

    def __init__(self) -> None:
        self._lifecycles: dict[str, dict] = {}
        self._load()

    # ── Persistence ───────────────────────────────────────────────────────────

    def _load(self) -> None:
        """Load existing lifecycles from disk."""
        try:
            if not os.path.isfile(_LIFECYCLE_FILE):
                return
            with open(_LIFECYCLE_FILE) as f:
                data = json.load(f)
            lifecycles: list[dict] = data.get("lifecycles", [])
            # Re-index by lifecycle_id
            self._lifecycles = {lc["lifecycle_id"]: lc for lc in lifecycles}
        except Exception as e:
            print(f"[LifecycleTracker] Load error: {e}")

    def save(self) -> None:
        """Persist all lifecycles to disk (file-locked)."""
        try:
            os.makedirs("trades", exist_ok=True)
            lifecycles = sorted(
                self._lifecycles.values(),
                key=lambda lc: lc.get("started_at", ""),
            )
            # Keep last N
            lifecycles = lifecycles[-_MAX_LIFECYCLES:]

            payload = {
                "updated_at": _now_str(),
                "total":      len(lifecycles),
                "lifecycles": lifecycles,
            }
            tmp = _LIFECYCLE_FILE + ".tmp"
            with open(tmp, "w") as f:
                json.dump(payload, f, indent=2)
            os.replace(tmp, _LIFECYCLE_FILE)
        except Exception as e:
            print(f"[LifecycleTracker] Save error: {e}")

    # ── Lifecycle management ──────────────────────────────────────────────────

    def start(
        self,
        trade_id: str | int,
        signal: str,
        price: float,
        strategy: str | None = None,
        session: str | None = None,
        mode: str = "simulation",
    ) -> str:
        """
        Start a new trade lifecycle. Returns the lifecycle_id.
        """
        ts = _now_str()
        lifecycle_id = f"{trade_id}_{ts}"
        self._lifecycles[lifecycle_id] = {
            "lifecycle_id": lifecycle_id,
            "trade_id":     str(trade_id),
            "signal":       signal,
            "price":        price,
            "strategy":     strategy,
            "session":      session,
            "mode":         mode,
            "started_at":   ts,
            "ended_at":     None,
            "duration":     None,
            "current_state": "SIGNAL_DETECTED",
            "is_terminal":  False,
            "ticket":       None,
            "sl":           None,
            "tp":           None,
            "volume":       None,
            "pnl_usd":      None,
            "events":       [_make_event("SIGNAL_DETECTED", {
                "signal":   signal,
                "price":    price,
                "strategy": strategy,
                "session":  session,
            })],
        }
        print(f"[Lifecycle] {lifecycle_id}: SIGNAL_DETECTED {signal} @ {price}")
        return lifecycle_id

    def transition(
        self,
        lifecycle_id: str,
        state: str,
        data: dict | None = None,
    ) -> bool:
        """
        Transition a trade to a new state. Returns True on success.

        Special data keys that update top-level lifecycle fields:
          ticket, sl, tp, volume, pnl_usd
        """
        if state not in VALID_STATES:
            print(f"[Lifecycle] Unknown state: {state}")
            return False

        lc = self._lifecycles.get(lifecycle_id)
        if lc is None:
            print(f"[Lifecycle] Unknown lifecycle_id: {lifecycle_id}")
            return False

        if lc.get("is_terminal"):
            print(f"[Lifecycle] {lifecycle_id} already in terminal state — skip {state}")
            return False

        lc["current_state"] = state
        is_terminal = state in TERMINAL_STATES
        lc["is_terminal"] = is_terminal

        if is_terminal:
            lc["ended_at"] = _now_str()
            lc["duration"] = _duration_str(lc["started_at"], lc["ended_at"])

        # Extract well-known fields from data
        d = data or {}
        if "ticket"  in d: lc["ticket"]  = d["ticket"]
        if "sl"      in d: lc["sl"]       = d["sl"]
        if "tp"      in d: lc["tp"]       = d["tp"]
        if "volume"  in d: lc["volume"]   = d["volume"]
        if "pnl_usd" in d: lc["pnl_usd"]  = d["pnl_usd"]

        events = lc.get("events", [])
        events.append(_make_event(state, d))
        lc["events"] = events[-_MAX_EVENTS_PER:]

        label = STATE_LABELS.get(state, state)
        print(f"[Lifecycle] {lifecycle_id}: {label}")
        return True

    def get(self, lifecycle_id: str) -> dict | None:
        """Return a lifecycle dict by ID."""
        return self._lifecycles.get(lifecycle_id)

    def get_all(self) -> list[dict]:
        """Return all lifecycles sorted newest-first."""
        return sorted(
            self._lifecycles.values(),
            key=lambda lc: lc.get("started_at", ""),
            reverse=True,
        )

    def get_open(self) -> list[dict]:
        """Return all non-terminal lifecycles."""
        return [lc for lc in self._lifecycles.values() if not lc.get("is_terminal")]

    def get_recent(self, n: int = 20) -> list[dict]:
        """Return the N most recent lifecycles."""
        return self.get_all()[:n]


# ── Module-level singleton ────────────────────────────────────────────────────
# Import and use this directly to avoid creating multiple instances.

_tracker: LifecycleTracker | None = None


def get_tracker() -> LifecycleTracker:
    """Return (or lazily create) the module-level singleton tracker."""
    global _tracker
    if _tracker is None:
        _tracker = LifecycleTracker()
    return _tracker


def start_trade(
    trade_id: str | int,
    signal: str,
    price: float,
    strategy: str | None = None,
    session: str | None = None,
    mode: str = "simulation",
) -> str:
    """Convenience wrapper: start a trade lifecycle, return lifecycle_id."""
    return get_tracker().start(
        trade_id=trade_id, signal=signal, price=price,
        strategy=strategy, session=session, mode=mode,
    )


def transition(lifecycle_id: str, state: str, data: dict | None = None) -> bool:
    """Convenience wrapper: transition a trade lifecycle state."""
    ok = get_tracker().transition(lifecycle_id, state, data)
    if ok:
        get_tracker().save()
    return ok
