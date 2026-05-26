"""
market_monitor.py
─────────────────
First-Market-Open Monitoring Mode.

Activated automatically on the first bot cycle after market open.
Records complete behavioral data for the entire first session hour:
  · All signals detected (including blocked ones)
  · All execution attempts and their outcomes
  · MT5 bridge stability (latency trend, disconnections)
  · Safety/protection triggers
  · Any anomalies or unexpected behavior

Persisted to trades/market_open_monitor.json.

The monitor automatically deactivates after the first session hour
or after MAX_MONITOR_CYCLES cycles — whichever comes first.

Usage:
    from market_monitor import MarketMonitor

    monitor = MarketMonitor()

    # Call at start of each cycle
    monitor.on_cycle_start(price=3350.0, session="London")

    # Record events during the cycle
    monitor.record_signal(signal="BUY", score=72, action="SKIPPED_RISK")
    monitor.record_execution(signal="BUY", success=True, ticket=123456, latency_ms=28.0)
    monitor.record_block(reason="Spread too wide: 65 pts", gate="spread_ok")
    monitor.record_mt5_event(connected=True, latency_ms=12.5)

    monitor.on_cycle_end()
    monitor.save()
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any

# ── Constants ─────────────────────────────────────────────────────────────────

_MONITOR_FILE     = os.path.join("trades", "market_open_monitor.json")
_MAX_MONITOR_CYCLES = 12    # ~1 hour at 5-min cycles
_MAX_EVENTS       = 500

# ── Helpers ───────────────────────────────────────────────────────────────────

def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

def _now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


# ── MarketMonitor ─────────────────────────────────────────────────────────────

class MarketMonitor:
    """
    Tracks bot behavior during the first hour after market open.

    Maintains a rolling JSON state file so the API can serve live data
    to the dashboard while the monitoring session is active.
    """

    def __init__(self) -> None:
        self._state: dict = {}
        self._load()

    def _load(self) -> None:
        try:
            if os.path.isfile(_MONITOR_FILE):
                with open(_MONITOR_FILE) as f:
                    self._state = json.load(f)
        except Exception:
            self._state = {}

    def save(self) -> None:
        """Write current state to disk."""
        os.makedirs("trades", exist_ok=True)
        tmp = _MONITOR_FILE + ".tmp"
        try:
            self._state["updated_at"] = _now_utc()
            with open(tmp, "w") as f:
                json.dump(self._state, f, indent=2)
            os.replace(tmp, _MONITOR_FILE)
        except Exception as e:
            print(f"[MarketMonitor] Save error: {e}")

    # ── Session management ────────────────────────────────────────────────────

    def is_active(self) -> bool:
        """Return True if we are currently in an active monitoring session."""
        return bool(self._state.get("active", False))

    def start_session(self, session: str, price: float) -> None:
        """Begin a new monitoring session (called on first cycle of a session)."""
        self._state = {
            "active":            True,
            "session":           session,
            "session_start_at":  _now_iso(),
            "session_price":     price,
            "cycles_monitored":  0,
            "cycles_limit":      _MAX_MONITOR_CYCLES,
            "signals_detected":  0,
            "signals_executed":  0,
            "signals_blocked":   0,
            "signals_failed":    0,
            "executions":        [],
            "blocks":            [],
            "mt5_events":        [],
            "anomalies":         [],
            "all_events":        [],
            "updated_at":        _now_utc(),
        }
        print(f"[MarketMonitor] 🔭 Session monitoring started — {session} @ {price}")
        self.save()

    def end_session(self, reason: str = "cycle_limit_reached") -> None:
        """Close the monitoring session and write a final summary."""
        self._state["active"]      = False
        self._state["ended_at"]    = _now_iso()
        self._state["end_reason"]  = reason
        self._build_summary()
        print(f"[MarketMonitor] Session monitoring ended — {reason}")
        self.save()

    # ── Cycle hooks ───────────────────────────────────────────────────────────

    def on_cycle_start(self, price: float, session: str) -> None:
        """Call at the start of every bot cycle."""
        # Auto-start session if not active
        if not self.is_active():
            self.start_session(session, price)
            return

        cycles = self._state.get("cycles_monitored", 0)
        if cycles >= _MAX_MONITOR_CYCLES:
            self.end_session("cycle_limit_reached")
            return

        self._state["cycles_monitored"] = cycles + 1
        self._state["last_price"] = price
        self._append_event("CYCLE_START", {"cycle": cycles + 1, "price": price, "session": session})

    def on_cycle_end(self) -> None:
        """Call at the end of every bot cycle."""
        self._append_event("CYCLE_END", {})
        self.save()

    # ── Event recording ───────────────────────────────────────────────────────

    def record_signal(
        self,
        signal: str,
        score:  float | None   = None,
        action: str            = "DETECTED",
        strategy: str | None   = None,
        regime:  str | None    = None,
    ) -> None:
        self._state["signals_detected"] = self._state.get("signals_detected", 0) + 1
        self._append_event("SIGNAL", {
            "signal": signal, "score": score,
            "action": action, "strategy": strategy, "regime": regime,
        })

    def record_execution(
        self,
        signal:     str,
        success:    bool,
        ticket:     int | None  = None,
        latency_ms: float       = 0.0,
        price:      float | None = None,
        fill_price: float | None = None,
        volume:     float | None = None,
        mode:       str         = "simulation",
    ) -> None:
        key = "signals_executed" if success else "signals_failed"
        self._state[key] = self._state.get(key, 0) + 1

        slippage = None
        if price and fill_price and signal == "BUY":
            slippage = round(fill_price - price, 2)
        elif price and fill_price and signal == "SELL":
            slippage = round(price - fill_price, 2)

        entry = {
            "timestamp":   _now_iso(),
            "signal":      signal,
            "success":     success,
            "ticket":      ticket,
            "latency_ms":  latency_ms,
            "price":       price,
            "fill_price":  fill_price,
            "slippage_pts": slippage,
            "volume":      volume,
            "mode":        mode,
        }
        execs = self._state.get("executions", [])
        execs.append(entry)
        self._state["executions"] = execs[-50:]
        self._append_event("EXECUTION", entry)

        if slippage is not None and abs(slippage) > 5:
            self.record_anomaly(
                f"High slippage on {signal} execution: {slippage:.2f} pts"
            )

    def record_block(
        self,
        reason: str,
        gate:   str | None = None,
        source: str        = "validation",
    ) -> None:
        self._state["signals_blocked"] = self._state.get("signals_blocked", 0) + 1
        entry = {
            "timestamp": _now_iso(),
            "reason":    reason,
            "gate":      gate,
            "source":    source,
        }
        blocks = self._state.get("blocks", [])
        blocks.append(entry)
        self._state["blocks"] = blocks[-100:]
        self._append_event("BLOCK", entry)

    def record_mt5_event(
        self,
        connected:  bool,
        latency_ms: float | None = None,
        message:    str  | None  = None,
    ) -> None:
        entry = {
            "timestamp":  _now_iso(),
            "connected":  connected,
            "latency_ms": latency_ms,
            "message":    message,
        }
        events = self._state.get("mt5_events", [])
        events.append(entry)
        self._state["mt5_events"] = events[-50:]
        if not connected:
            self.record_anomaly(f"MT5 disconnected: {message or 'no message'}")

    def record_anomaly(self, description: str) -> None:
        """Record an unexpected or suspicious event."""
        entry = {"timestamp": _now_iso(), "description": description}
        anomalies = self._state.get("anomalies", [])
        anomalies.append(entry)
        self._state["anomalies"] = anomalies[-100:]
        self._append_event("ANOMALY", {"description": description})
        print(f"[MarketMonitor] ⚠️ Anomaly: {description}")

    # ── Internal ──────────────────────────────────────────────────────────────

    def _append_event(self, event_type: str, data: dict) -> None:
        events = self._state.get("all_events", [])
        events.append({"ts": _now_iso(), "type": event_type, "data": data})
        self._state["all_events"] = events[-_MAX_EVENTS:]

    def _build_summary(self) -> None:
        """Build end-of-session summary stats."""
        execs    = self._state.get("executions", [])
        latencies = [e["latency_ms"] for e in execs if e.get("latency_ms") and e["latency_ms"] > 0]
        slippages = [e["slippage_pts"] for e in execs if e.get("slippage_pts") is not None]
        self._state["summary"] = {
            "cycles":          self._state.get("cycles_monitored", 0),
            "signals_detected": self._state.get("signals_detected", 0),
            "signals_executed": self._state.get("signals_executed", 0),
            "signals_blocked":  self._state.get("signals_blocked", 0),
            "signals_failed":   self._state.get("signals_failed", 0),
            "anomaly_count":    len(self._state.get("anomalies", [])),
            "avg_latency_ms":   round(sum(latencies) / len(latencies), 1) if latencies else None,
            "max_latency_ms":   round(max(latencies), 1) if latencies else None,
            "avg_slippage_pts": round(sum(slippages) / len(slippages), 2) if slippages else None,
        }


# ── Module-level singleton ────────────────────────────────────────────────────

_monitor: MarketMonitor | None = None


def get_monitor() -> MarketMonitor:
    global _monitor
    if _monitor is None:
        _monitor = MarketMonitor()
    return _monitor
