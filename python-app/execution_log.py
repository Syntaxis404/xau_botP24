"""
execution_log.py
────────────────
Detailed execution forensics log.

Every trade attempt — whether successful, rejected, or failed — is recorded
with full forensics:
  · Exact timestamps (requested, sent, confirmed)
  · Requested price vs executed price (slippage)
  · Spread at execution time
  · MT5 latency
  · Broker retcode + message
  · Validation check results
  · Rejection reasons
  · Total execution time (signal → confirmation)

Persisted to trades/execution_log.json (last 200 entries).

Usage:
    from execution_log import log_execution, log_rejection

    log_execution(
        trade_id="PT-42",
        action="OPEN",
        signal="BUY",
        requested_price=3350.00,
        executed_price=3350.30,
        sl=3338.00,
        tp=3380.00,
        volume=0.05,
        latency_ms=32.4,
        spread_pts=8.5,
        retcode=10009,
        broker_response="OK",
        mode="simulation",
    )

    log_rejection(
        trade_id="PT-43",
        signal="SELL",
        price=3355.00,
        reasons=["Spread too wide: 65 pts", "Cooldown active: 22 min remaining"],
    )
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any

# ── Constants ─────────────────────────────────────────────────────────────────

_EXEC_LOG_FILE = os.path.join("trades", "execution_log.json")
_MAX_ENTRIES   = 200


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


# ── Load / save helpers ───────────────────────────────────────────────────────

def _load_log() -> list[dict]:
    try:
        if not os.path.isfile(_EXEC_LOG_FILE):
            return []
        with open(_EXEC_LOG_FILE) as f:
            data = json.load(f)
        return data.get("entries", [])
    except Exception:
        return []


def _save_log(entries: list[dict]) -> None:
    os.makedirs("trades", exist_ok=True)
    entries = entries[-_MAX_ENTRIES:]
    payload = {
        "updated_at":  _now_utc(),
        "total_count": len(entries),
        "entries":     entries,
    }
    tmp = _EXEC_LOG_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(payload, f, indent=2)
    os.replace(tmp, _EXEC_LOG_FILE)


# ── Log a trade execution attempt ─────────────────────────────────────────────

def log_execution(
    *,
    trade_id:          str | int | None    = None,
    action:            str,                          # OPEN | CLOSE | PARTIAL_CLOSE
    signal:            str | None          = None,   # BUY | SELL
    requested_price:   float | None        = None,
    executed_price:    float | None        = None,
    sl:                float | None        = None,
    tp:                float | None        = None,
    volume:            float | None        = None,
    latency_ms:        float               = 0.0,
    spread_pts:        float | None        = None,
    retcode:           int | None          = None,
    broker_response:   str | None          = None,
    ticket:            int | None          = None,
    strategy:          str | None          = None,
    session:           str | None          = None,
    mode:              str                 = "simulation",
    execution_time_ms: float | None        = None,
    validation_checks: dict[str, bool] | None = None,
    notes:             str | None          = None,
) -> dict:
    """
    Record a successful or partially successful trade execution.
    Returns the log entry dict.
    """
    slippage_pts: float | None = None
    if requested_price is not None and executed_price is not None:
        if signal == "BUY":
            slippage_pts = round(executed_price - requested_price, 2)
        elif signal == "SELL":
            slippage_pts = round(requested_price - executed_price, 2)

    entry: dict[str, Any] = {
        "timestamp":         _now_iso(),
        "timestamp_utc":     _now_utc(),
        "type":              "execution",
        "action":            action,
        "trade_id":          str(trade_id) if trade_id is not None else None,
        "ticket":            ticket,
        "signal":            signal,
        "requested_price":   requested_price,
        "executed_price":    executed_price,
        "slippage_pts":      slippage_pts,
        "sl":                sl,
        "tp":                tp,
        "volume":            volume,
        "spread_pts":        spread_pts,
        "latency_ms":        round(latency_ms, 1),
        "execution_time_ms": round(execution_time_ms, 1) if execution_time_ms is not None else None,
        "retcode":           retcode,
        "broker_response":   broker_response,
        "strategy":          strategy,
        "session":           session,
        "mode":              mode,
        "validation_checks": validation_checks or {},
        "success":           True,
        "rejection_reason":  None,
        "notes":             notes,
    }

    entries = _load_log()
    entries.append(entry)
    _save_log(entries)
    return entry


def log_rejection(
    *,
    trade_id:   str | int | None = None,
    signal:     str | None       = None,
    price:      float | None     = None,
    reasons:    list[str],
    warnings:   list[str] | None = None,
    strategy:   str | None       = None,
    session:    str | None       = None,
    spread_pts: float | None     = None,
    mode:       str              = "simulation",
    source:     str              = "validation",   # validation | risk | cooldown | duplicate
) -> dict:
    """Record a trade that was rejected before being sent to MT5."""
    entry: dict[str, Any] = {
        "timestamp":         _now_iso(),
        "timestamp_utc":     _now_utc(),
        "type":              "rejection",
        "action":            "REJECTED",
        "trade_id":          str(trade_id) if trade_id is not None else None,
        "ticket":            None,
        "signal":            signal,
        "requested_price":   price,
        "executed_price":    None,
        "slippage_pts":      None,
        "sl":                None,
        "tp":                None,
        "volume":            None,
        "spread_pts":        spread_pts,
        "latency_ms":        0.0,
        "execution_time_ms": None,
        "retcode":           None,
        "broker_response":   None,
        "strategy":          strategy,
        "session":           session,
        "mode":              mode,
        "validation_checks": {},
        "success":           False,
        "rejection_reason":  "; ".join(reasons) if reasons else None,
        "rejection_reasons": reasons,
        "warnings":          warnings or [],
        "source":            source,
        "notes":             None,
    }

    entries = _load_log()
    entries.append(entry)
    _save_log(entries)
    return entry


def log_error(
    *,
    trade_id:      str | int | None = None,
    signal:        str | None       = None,
    price:         float | None     = None,
    error_message: str,
    retcode:       int | None       = None,
    broker_comment: str | None      = None,
    latency_ms:    float            = 0.0,
    strategy:      str | None       = None,
    session:       str | None       = None,
    mode:          str              = "simulation",
) -> dict:
    """Record a trade that was sent to MT5 but failed at the broker level."""
    entry: dict[str, Any] = {
        "timestamp":         _now_iso(),
        "timestamp_utc":     _now_utc(),
        "type":              "error",
        "action":            "ERROR",
        "trade_id":          str(trade_id) if trade_id is not None else None,
        "ticket":            None,
        "signal":            signal,
        "requested_price":   price,
        "executed_price":    None,
        "slippage_pts":      None,
        "sl":                None,
        "tp":                None,
        "volume":            None,
        "spread_pts":        None,
        "latency_ms":        round(latency_ms, 1),
        "execution_time_ms": None,
        "retcode":           retcode,
        "broker_response":   broker_comment,
        "strategy":          strategy,
        "session":           session,
        "mode":              mode,
        "validation_checks": {},
        "success":           False,
        "rejection_reason":  error_message,
        "notes":             None,
    }

    entries = _load_log()
    entries.append(entry)
    _save_log(entries)
    return entry


def get_recent(n: int = 50) -> list[dict]:
    """Return the N most recent log entries (newest first)."""
    entries = _load_log()
    return list(reversed(entries[-n:]))


def get_stats() -> dict:
    """Return aggregate execution statistics."""
    entries = _load_log()
    total      = len(entries)
    executions = [e for e in entries if e.get("type") == "execution"]
    rejections = [e for e in entries if e.get("type") == "rejection"]
    errors     = [e for e in entries if e.get("type") == "error"]

    # Slippage stats
    slippages = [
        e["slippage_pts"]
        for e in executions
        if e.get("slippage_pts") is not None
    ]
    avg_slippage = round(sum(slippages) / len(slippages), 2) if slippages else None
    max_slippage = round(max(slippages), 2) if slippages else None

    # Latency stats
    latencies = [
        e["latency_ms"]
        for e in executions
        if e.get("latency_ms") is not None and e["latency_ms"] > 0
    ]
    avg_latency = round(sum(latencies) / len(latencies), 1) if latencies else None
    max_latency = round(max(latencies), 1) if latencies else None

    # Rejection reasons breakdown
    all_reasons: list[str] = []
    for e in rejections:
        all_reasons.extend(e.get("rejection_reasons") or ([e["rejection_reason"]] if e.get("rejection_reason") else []))
    reason_counts: dict[str, int] = {}
    for r in all_reasons:
        reason_counts[r] = reason_counts.get(r, 0) + 1

    return {
        "total_entries":     total,
        "total_executions":  len(executions),
        "total_rejections":  len(rejections),
        "total_errors":      len(errors),
        "avg_slippage_pts":  avg_slippage,
        "max_slippage_pts":  max_slippage,
        "avg_latency_ms":    avg_latency,
        "max_latency_ms":    max_latency,
        "rejection_reasons": reason_counts,
    }
