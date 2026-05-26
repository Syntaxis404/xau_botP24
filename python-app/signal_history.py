"""
signal_history.py
─────────────────
Persistent signal history with win/loss outcome tracking.

Stores every evaluated trade signal to trades/signal_history.json.
Outcomes are updated externally (by paper_trading.py or MT5 connector)
when a trade closes.

Schema (per entry):
  id             — unique ID (timestamp-based)
  timestamp      — ISO UTC string of when the signal fired
  signal         — "BUY" | "SELL" | "NO TRADE"
  strategy       — strategy name
  score          — setup quality score (0-100)
  grade          — "High Quality" | "Medium Quality" | "Low Quality"
  entry_price    — price at signal time
  sl             — suggested stop-loss (float or None)
  tp             — suggested take-profit (float or None)
  sl_distance    — distance in price units
  tp_distance    — distance in price units
  rr_ratio       — reward:risk ratio
  regime         — market regime label
  session        — session label
  volatility     — volatility class
  danger_level   — "SAFE" | "CAUTION" | "DANGER"
  warnings       — list of warning strings
  lot_sizes      — {conservative, moderate, aggressive: float}
  outcome        — "pending" | "win" | "loss" | "filtered" | "cancelled"
  exit_price     — price at close (None until outcome known)
  pnl_usd        — P&L in USD (None until outcome known)
  closed_at      — ISO UTC string when closed (None until outcome known)
  duration_min   — trade duration in minutes (None until outcome known)

Usage:
    from signal_history import save_signal, update_outcome, get_stats

    sig_id = save_signal(signal="BUY", price=4500.0, score=78, ...)
    update_outcome(sig_id, outcome="win", exit_price=4530.0, pnl_usd=30.0)
    stats = get_stats()
"""

from __future__ import annotations

import csv
import json
import os
from datetime import datetime, timezone
from typing import Any

try:
    from config import TRADES_DIR
except ImportError:
    TRADES_DIR = os.path.join(os.path.dirname(__file__), "trades")

os.makedirs(TRADES_DIR, exist_ok=True)

HISTORY_FILE  = os.path.join(TRADES_DIR, "signal_history.json")
HISTORY_CSV   = os.path.join(TRADES_DIR, "signal_history.csv")
MAX_ENTRIES   = 500   # rolling buffer — oldest entries dropped beyond this

# CSV column order — all fields written once per signal + updated on close
_CSV_COLS = [
    "id", "timestamp", "signal", "strategy",
    "score", "grade", "confidence_tier", "setup_grade",
    "session", "session_quality", "regime", "volatility",
    "entry_price", "sl", "tp", "sl_distance", "tp_distance", "rr_ratio",
    "danger_level", "outcome", "exit_price", "pnl_usd",
    "closed_at", "duration_min",
]


# ── CSV helpers ───────────────────────────────────────────────────────────────

def _csv_row(entry: dict) -> dict:
    """Extract the CSV-relevant fields from a history entry dict."""
    return {col: entry.get(col, "") for col in _CSV_COLS}


def _append_csv(entry: dict) -> None:
    """
    Append a single signal entry to the rolling signal_history.csv.

    Uses append mode so the file grows incrementally. If the file does not
    exist yet, the header row is written first.
    """
    try:
        file_exists = os.path.isfile(HISTORY_CSV)
        with open(HISTORY_CSV, "a", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=_CSV_COLS, extrasaction="ignore")
            if not file_exists:
                writer.writeheader()
            writer.writerow(_csv_row(entry))
    except Exception as e:
        print(f"[signal_history] CSV append error: {e}")


def _update_csv_row(sig_id: str, updates: dict) -> None:
    """
    Rewrite the CSV updating the row matching sig_id with outcome fields.

    This is a full-rewrite of the CSV; used only when a trade closes (infrequent).
    """
    if not os.path.isfile(HISTORY_CSV):
        return
    try:
        rows: list[dict] = []
        with open(HISTORY_CSV, newline="") as f:
            rows = list(csv.DictReader(f))
        for row in rows:
            if row.get("id") == sig_id:
                row.update({k: updates[k] for k in updates if k in _CSV_COLS})
                break
        with open(HISTORY_CSV, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=_CSV_COLS, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
    except Exception as e:
        print(f"[signal_history] CSV update error: {e}")


# ── IO helpers ────────────────────────────────────────────────────────────────

def _load() -> list[dict]:
    try:
        with open(HISTORY_FILE) as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def _save(entries: list[dict]) -> None:
    tmp = HISTORY_FILE + ".tmp"
    try:
        with open(tmp, "w") as f:
            json.dump(entries[-MAX_ENTRIES:], f, indent=2, default=str)
        os.replace(tmp, HISTORY_FILE)
    except Exception as e:
        print(f"[signal_history] save error: {e}")


def _make_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")[:20]


# ── Public API ─────────────────────────────────────────────────────────────────

def save_signal(
    signal: str,
    price: float,
    score: int,
    grade: str,
    strategy: str | None = None,
    sl: float | None = None,
    tp: float | None = None,
    sl_distance: float | None = None,
    tp_distance: float | None = None,
    rr_ratio: float | None = None,
    regime: str = "Unknown",
    session: str = "Unknown",
    volatility: str = "Unknown",
    danger_level: str = "SAFE",
    warnings: list[str] | None = None,
    lot_sizes: dict[str, float] | None = None,
    outcome: str = "pending",
    confidence_tier: str | None = None,
    setup_grade: str | None = None,
    session_quality: str | None = None,
) -> str:
    """
    Save a new signal to history.

    Returns:
        The unique signal ID (use to call update_outcome later).
    """
    sig_id = _make_id()
    entry: dict[str, Any] = {
        "id":              sig_id,
        "timestamp":       datetime.now(timezone.utc).isoformat(),
        "signal":          signal,
        "strategy":        strategy or "unknown",
        "score":           int(score),
        "grade":           grade,
        "confidence_tier": confidence_tier or "",
        "setup_grade":     setup_grade or "",
        "entry_price":     round(float(price), 2),
        "sl":              round(float(sl), 2) if sl is not None else None,
        "tp":              round(float(tp), 2) if tp is not None else None,
        "sl_distance":     round(float(sl_distance), 2) if sl_distance is not None else None,
        "tp_distance":     round(float(tp_distance), 2) if tp_distance is not None else None,
        "rr_ratio":        round(float(rr_ratio), 2) if rr_ratio is not None else None,
        "regime":          regime,
        "session":         session,
        "session_quality": session_quality or "",
        "volatility":      volatility,
        "danger_level":    danger_level,
        "warnings":        warnings or [],
        "lot_sizes":       lot_sizes or {},
        "outcome":         outcome,
        "exit_price":      None,
        "pnl_usd":         None,
        "closed_at":       None,
        "duration_min":    None,
    }

    entries = _load()
    entries.append(entry)
    _save(entries)
    _append_csv(entry)   # also write to rolling CSV
    return sig_id


def update_outcome(
    sig_id: str,
    outcome: str,
    exit_price: float | None = None,
    pnl_usd: float | None = None,
) -> bool:
    """
    Update the outcome of a previously saved signal.

    Args:
        sig_id:     ID returned by save_signal()
        outcome:    "win" | "loss" | "cancelled"
        exit_price: Price at close
        pnl_usd:    P&L in USD

    Returns:
        True if the entry was found and updated, False otherwise.
    """
    entries = _load()
    for entry in entries:
        if entry.get("id") == sig_id:
            entry["outcome"]    = outcome
            entry["exit_price"] = round(float(exit_price), 2) if exit_price is not None else None
            entry["pnl_usd"]    = round(float(pnl_usd), 2)   if pnl_usd is not None else None
            entry["closed_at"]  = datetime.now(timezone.utc).isoformat()

            # Duration
            try:
                opened = datetime.fromisoformat(entry["timestamp"])
                closed = datetime.now(timezone.utc)
                entry["duration_min"] = round((closed - opened).total_seconds() / 60, 1)
            except Exception:
                pass

            _save(entries)
            _update_csv_row(sig_id, {
                "outcome":      entry["outcome"],
                "exit_price":   entry["exit_price"] or "",
                "pnl_usd":      entry["pnl_usd"] or "",
                "closed_at":    entry.get("closed_at") or "",
                "duration_min": entry.get("duration_min") or "",
            })
            return True
    return False


def get_history(
    limit: int = 100,
    signal_filter: str | None = None,
    outcome_filter: str | None = None,
) -> list[dict]:
    """
    Return recent signal history, newest first.

    Args:
        limit:          Max entries to return
        signal_filter:  "BUY" | "SELL" | "NO TRADE" | None (all)
        outcome_filter: "win" | "loss" | "pending" | "filtered" | None (all)
    """
    entries = _load()
    entries = list(reversed(entries))  # newest first

    if signal_filter:
        entries = [e for e in entries if e.get("signal") == signal_filter]
    if outcome_filter:
        entries = [e for e in entries if e.get("outcome") == outcome_filter]

    return entries[:limit]


def get_stats() -> dict[str, Any]:
    """
    Return summary statistics from signal history.

    Returns dict with:
        total_signals, trade_signals (BUY+SELL), filtered_signals,
        wins, losses, pending,
        win_rate, avg_score_wins, avg_score_losses,
        total_pnl_usd, avg_pnl_per_trade,
        best_trade_usd, worst_trade_usd,
        by_strategy  — {strategy: {wins, losses, pnl}}
        by_regime    — {regime:   {wins, losses, pnl}}
        high_quality — stats for score >= 70 only
    """
    entries = _load()

    trade_entries  = [e for e in entries if e.get("signal") in ("BUY", "SELL")]
    closed         = [e for e in trade_entries if e.get("outcome") in ("win", "loss")]
    wins           = [e for e in closed if e.get("outcome") == "win"]
    losses         = [e for e in closed if e.get("outcome") == "loss"]
    filtered       = [e for e in entries if e.get("outcome") == "filtered"]
    pending        = [e for e in trade_entries if e.get("outcome") == "pending"]

    win_rate = (len(wins) / len(closed) * 100) if closed else 0.0

    scores_wins   = [e["score"] for e in wins  if e.get("score") is not None]
    scores_losses = [e["score"] for e in losses if e.get("score") is not None]

    pnls = [e["pnl_usd"] for e in closed if e.get("pnl_usd") is not None]
    total_pnl      = sum(pnls)
    avg_pnl        = total_pnl / len(pnls) if pnls else 0.0
    best_trade     = max(pnls)  if pnls else 0.0
    worst_trade    = min(pnls)  if pnls else 0.0

    # Per-strategy breakdown
    by_strategy: dict[str, dict] = {}
    for e in closed:
        strat = e.get("strategy", "unknown")
        if strat not in by_strategy:
            by_strategy[strat] = {"wins": 0, "losses": 0, "pnl": 0.0}
        if e["outcome"] == "win":
            by_strategy[strat]["wins"] += 1
        else:
            by_strategy[strat]["losses"] += 1
        by_strategy[strat]["pnl"] += e.get("pnl_usd") or 0.0

    # Per-regime breakdown
    by_regime: dict[str, dict] = {}
    for e in closed:
        reg = e.get("regime", "Unknown")
        if reg not in by_regime:
            by_regime[reg] = {"wins": 0, "losses": 0, "pnl": 0.0}
        if e["outcome"] == "win":
            by_regime[reg]["wins"] += 1
        else:
            by_regime[reg]["losses"] += 1
        by_regime[reg]["pnl"] += e.get("pnl_usd") or 0.0

    # High-quality only (score >= 70)
    hq_closed  = [e for e in closed if (e.get("score") or 0) >= 70]
    hq_wins    = [e for e in hq_closed if e.get("outcome") == "win"]
    hq_wr      = len(hq_wins) / len(hq_closed) * 100 if hq_closed else 0.0
    hq_pnls    = [e["pnl_usd"] for e in hq_closed if e.get("pnl_usd") is not None]

    return {
        "total_signals":    len(entries),
        "trade_signals":    len(trade_entries),
        "filtered_signals": len(filtered),
        "wins":             len(wins),
        "losses":           len(losses),
        "pending":          len(pending),
        "win_rate":         round(win_rate, 1),
        "avg_score_wins":   round(sum(scores_wins)  / len(scores_wins),  1) if scores_wins  else 0.0,
        "avg_score_losses": round(sum(scores_losses) / len(scores_losses), 1) if scores_losses else 0.0,
        "total_pnl_usd":    round(total_pnl, 2),
        "avg_pnl_per_trade":round(avg_pnl, 2),
        "best_trade_usd":   round(best_trade, 2),
        "worst_trade_usd":  round(worst_trade, 2),
        "by_strategy":      by_strategy,
        "by_regime":        by_regime,
        "high_quality": {
            "trades":    len(hq_closed),
            "wins":      len(hq_wins),
            "win_rate":  round(hq_wr, 1),
            "total_pnl": round(sum(hq_pnls), 2) if hq_pnls else 0.0,
        },
    }


def format_history_telegram(limit: int = 5) -> str:
    """
    Format the last N closed trades as a compact Telegram block.
    """
    closed = [e for e in get_history(limit=50) if e.get("outcome") in ("win", "loss")][:limit]
    if not closed:
        return "📋 No closed trades yet."

    lines = ["📋 *Recent Signals*"]
    for e in closed:
        icon    = "✅" if e["outcome"] == "win" else "❌"
        sig     = e.get("signal", "?")
        score   = e.get("score",  0)
        pnl     = e.get("pnl_usd")
        pnl_str = f"+${pnl:.2f}" if (pnl or 0) >= 0 else f"-${abs(pnl):.2f}"
        ts_raw  = e.get("timestamp", "")[:10]
        lines.append(f"{icon} {sig} | Score:{score} | {pnl_str} | {ts_raw}")

    stats = get_stats()
    lines.append(f"\n📊 Win rate: {stats['win_rate']}%  |  Total P&L: ${stats['total_pnl_usd']:+.2f}")
    return "\n".join(lines)
