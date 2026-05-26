"""
duplicate_guard.py
──────────────────
Race condition and duplicate execution prevention.

Provides a file-based exclusive lock and in-flight order detection to ensure
that concurrent bot cycles never submit duplicate orders or process the same
signal twice.

Two mechanisms:
  1. File lock   — exclusive OS-level lock on .order_lock during order execution
  2. In-flight   — JSON flag written before order_send, cleared on completion

Usage:
    from duplicate_guard import OrderGuard

    guard = OrderGuard()

    # Check if another order is already being processed
    if guard.is_in_flight():
        print("Order already in flight — skip this cycle")
        return

    # Acquire lock (non-blocking: returns False if already locked)
    if not guard.acquire(signal="BUY", price=3350.0, strategy="trend_following"):
        print("Could not acquire order lock — another cycle holds it")
        return

    try:
        # Send order here
        result = mt5_connector.open_trade(...)
    finally:
        guard.release(success=result.get("success", False), ticket=result.get("ticket"))
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone

_LOCK_FILE     = os.path.join("trades", ".order_lock")
_INFLIGHT_FILE = os.path.join("trades", "order_inflight.json")
_LOCK_TIMEOUT  = 60      # seconds before a stale lock is auto-released
_STALE_TIMEOUT = 120     # seconds before in-flight is considered stale


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _utc_epoch() -> float:
    return time.time()


class OrderGuard:
    """
    Combines an OS-level file lock with a JSON in-flight flag.

    Thread/process-safe: uses fcntl.flock on POSIX systems.
    On Windows (where flock is unavailable) falls back to a time-based
    stale-file heuristic.
    """

    def __init__(self) -> None:
        os.makedirs("trades", exist_ok=True)
        self._lock_fd = None

    # ── In-flight check ───────────────────────────────────────────────────────

    def is_in_flight(self) -> bool:
        """
        Return True if another order submission is currently in progress.
        Auto-clears stale in-flight flags older than _STALE_TIMEOUT seconds.
        """
        if not os.path.isfile(_INFLIGHT_FILE):
            return False
        try:
            with open(_INFLIGHT_FILE) as f:
                data = json.load(f)
            started_epoch = data.get("started_epoch", 0)
            age = _utc_epoch() - started_epoch
            if age > _STALE_TIMEOUT:
                print(f"[DuplicateGuard] Stale in-flight flag ({age:.0f}s old) — auto-clearing")
                self._clear_inflight()
                return False
            return True
        except Exception:
            return False

    def _set_inflight(self, signal: str, price: float, strategy: str | None) -> None:
        payload = {
            "signal":        signal,
            "price":         price,
            "strategy":      strategy,
            "started_at":    _now_iso(),
            "started_epoch": _utc_epoch(),
        }
        with open(_INFLIGHT_FILE, "w") as f:
            json.dump(payload, f, indent=2)

    def _clear_inflight(self) -> None:
        try:
            os.remove(_INFLIGHT_FILE)
        except FileNotFoundError:
            pass
        except Exception as e:
            print(f"[DuplicateGuard] Could not clear in-flight flag: {e}")

    # ── Lock management ───────────────────────────────────────────────────────

    def acquire(
        self,
        signal:   str,
        price:    float,
        strategy: str | None = None,
        timeout:  float      = 5.0,
    ) -> bool:
        """
        Attempt to acquire the exclusive order lock.
        Returns False immediately if another lock is held (non-blocking).
        """
        if self.is_in_flight():
            print(f"[DuplicateGuard] In-flight order detected — refusing new order")
            return False

        # Try file lock
        try:
            self._lock_fd = open(_LOCK_FILE, "w")
            import fcntl
            fcntl.flock(self._lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (IOError, OSError):
            # Lock already held by another process
            if self._lock_fd:
                try:
                    self._lock_fd.close()
                except Exception:
                    pass
                self._lock_fd = None
            print(f"[DuplicateGuard] Order lock already held — refusing new order")
            return False
        except ImportError:
            # Windows: fcntl unavailable — use stale-file heuristic
            if os.path.isfile(_LOCK_FILE):
                age = _utc_epoch() - os.path.getmtime(_LOCK_FILE)
                if age < _LOCK_TIMEOUT:
                    print(f"[DuplicateGuard] Lock file exists ({age:.0f}s old) — refusing")
                    return False
            open(_LOCK_FILE, "w").close()

        # Mark in-flight
        self._set_inflight(signal, price, strategy)
        print(f"[DuplicateGuard] Lock acquired for {signal} @ {price}")
        return True

    def release(
        self,
        success: bool  = False,
        ticket:  int | None = None,
    ) -> None:
        """Release the order lock and clear the in-flight flag."""
        self._clear_inflight()
        if self._lock_fd:
            try:
                import fcntl
                fcntl.flock(self._lock_fd, fcntl.LOCK_UN)
            except Exception:
                pass
            try:
                self._lock_fd.close()
            except Exception:
                pass
            self._lock_fd = None
        try:
            os.remove(_LOCK_FILE)
        except FileNotFoundError:
            pass
        except Exception:
            pass
        result = "SUCCESS" if success else "FAILED"
        ticket_str = f" ticket=#{ticket}" if ticket else ""
        print(f"[DuplicateGuard] Lock released — {result}{ticket_str}")

    def force_release(self) -> None:
        """Emergency release: clear everything regardless of state."""
        self._clear_inflight()
        try:
            if self._lock_fd:
                self._lock_fd.close()
                self._lock_fd = None
        except Exception:
            pass
        for path in (_LOCK_FILE, _INFLIGHT_FILE):
            try:
                os.remove(path)
            except FileNotFoundError:
                pass


# ── Direction-based duplicate detection ───────────────────────────────────────

def has_open_position_in_direction(
    open_positions: list[dict],
    signal: str,
    key: str = "signal",
) -> bool:
    """
    Return True if there is already an open position in the same direction.
    Checks the `key` field of each position dict (default: "signal").
    """
    direction = signal.upper()
    return any(
        str(pos.get(key, "")).upper() == direction
        for pos in (open_positions or [])
    )


# ── Global singleton ──────────────────────────────────────────────────────────

_guard: OrderGuard | None = None


def get_guard() -> OrderGuard:
    global _guard
    if _guard is None:
        _guard = OrderGuard()
    return _guard
