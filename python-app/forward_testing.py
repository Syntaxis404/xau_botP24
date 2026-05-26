"""
forward_testing.py
──────────────────
Forward Testing Mode — continuous analysis on demo/live data.

Records real market behavior, bot stability metrics, and computes
a rolling performance snapshot that feeds the advanced dashboard.

State file: trades/forward_testing.json
Run:        python3 forward_testing.py [--json]
"""

import json
import os
import csv
import sys
from datetime import datetime, timezone, timedelta
from typing import Any

TRADES_DIR  = os.path.join(os.path.dirname(__file__), "trades")
STATE_FILE  = os.path.join(TRADES_DIR, "forward_testing.json")
TRADES_CSV  = os.path.join(TRADES_DIR, "trades_log.csv")
RUNTIME_FILE = os.path.join(TRADES_DIR, "runtime_state.json")
PAPER_FILE  = os.path.join(TRADES_DIR, "paper_trades.json")


def _read_json(path: str) -> dict:
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return {}


def _write_json(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(data, f, indent=2, default=str)


def _load_closed_trades() -> list[dict]:
    paper = _read_json(PAPER_FILE)
    return paper.get("closed_trades", [])


def _load_csv_signals(days: int = 7) -> list[dict]:
    """Load recent signal rows from trades_log.csv."""
    rows: list[dict] = []
    if not os.path.isfile(TRADES_CSV):
        return rows
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    try:
        with open(TRADES_CSV, newline="") as f:
            for row in csv.DictReader(f):
                try:
                    ts_str = row.get("timestamp", "")
                    ts = datetime.strptime(ts_str, "%Y-%m-%d %H:%M UTC").replace(tzinfo=timezone.utc)
                    if ts >= cutoff:
                        rows.append(row)
                except Exception:
                    rows.append(row)
    except Exception:
        pass
    return rows


SIGNAL_HISTORY_FILE = os.path.join(TRADES_DIR, "signal_history.json")
BACKTEST_FILE       = os.path.join(TRADES_DIR, "backtest_result.json")


def _load_signal_history() -> list[dict]:
    """Load closed trades from signal_history.json."""
    try:
        with open(SIGNAL_HISTORY_FILE) as f:
            data = json.load(f)
        return [e for e in data if isinstance(e, dict)] if isinstance(data, list) else []
    except Exception:
        return []


def _compute_rolling_stats(closed_trades: list[dict], window: int = 20) -> dict:
    """
    Compute rolling win rate and profit factor over the last `window` closed trades.

    Profit factor = gross_wins / gross_losses.  Returns None for each metric
    when there is insufficient data.
    """
    recent = closed_trades[-window:] if len(closed_trades) >= window else closed_trades
    if not recent:
        return {"window": window, "trades": 0, "win_rate": None, "profit_factor": None}

    wins   = [t for t in recent if t.get("outcome") == "win"]
    losses = [t for t in recent if t.get("outcome") == "loss"]

    win_rate = round(len(wins) / len(recent) * 100, 1) if recent else None

    gross_wins   = sum(float(t.get("pnl_usd") or 0) for t in wins   if (t.get("pnl_usd") or 0) > 0)
    gross_losses = sum(abs(float(t.get("pnl_usd") or 0)) for t in losses if (t.get("pnl_usd") or 0) < 0)
    profit_factor = round(gross_wins / gross_losses, 2) if gross_losses > 0 else None

    return {
        "window":        window,
        "trades":        len(recent),
        "wins":          len(wins),
        "losses":        len(losses),
        "win_rate":      win_rate,
        "profit_factor": profit_factor,
        "gross_wins_usd":   round(gross_wins, 2),
        "gross_losses_usd": round(gross_losses, 2),
    }


def _compute_drawdown(closed_trades: list[dict], starting_balance: float = 10_000.0) -> dict:
    """
    Walk all closed trades chronologically and compute peak equity + max drawdown.

    Returns:
        peak_equity       — highest equity reached
        current_equity    — current equity (starting_balance + cumulative P&L)
        max_drawdown_usd  — largest drop from a peak (USD)
        max_drawdown_pct  — max drawdown as % of the peak
        current_dd_pct    — current drawdown from current peak (%)
    """
    equity       = starting_balance
    peak         = starting_balance
    max_dd_usd   = 0.0
    max_dd_pct   = 0.0

    for t in closed_trades:
        pnl = float(t.get("pnl_usd") or 0)
        equity += pnl
        if equity > peak:
            peak = equity
        dd_usd = peak - equity
        dd_pct = (dd_usd / peak * 100) if peak > 0 else 0.0
        if dd_pct > max_dd_pct:
            max_dd_usd = dd_usd
            max_dd_pct = dd_pct

    current_dd_pct = round((peak - equity) / peak * 100, 2) if peak > 0 else 0.0

    return {
        "starting_balance":  starting_balance,
        "current_equity":    round(equity, 2),
        "peak_equity":       round(peak, 2),
        "max_drawdown_usd":  round(max_dd_usd, 2),
        "max_drawdown_pct":  round(max_dd_pct, 2),
        "current_dd_pct":    current_dd_pct,
    }


def _compute_session_stats(closed_trades: list[dict]) -> dict:
    """
    Break down win rate and P&L by trading session.

    Returns a dict of session_label → {trades, wins, win_rate, pnl_usd}.
    Also returns best_session and worst_session by win rate.
    """
    by_session: dict[str, dict] = {}
    for t in closed_trades:
        sess = t.get("session") or "Unknown"
        if sess not in by_session:
            by_session[sess] = {"trades": 0, "wins": 0, "pnl_usd": 0.0}
        by_session[sess]["trades"] += 1
        if t.get("outcome") == "win":
            by_session[sess]["wins"] += 1
        by_session[sess]["pnl_usd"] += float(t.get("pnl_usd") or 0)

    for sess, stats in by_session.items():
        t_count = stats["trades"]
        stats["win_rate"] = round(stats["wins"] / t_count * 100, 1) if t_count else 0.0
        stats["pnl_usd"]  = round(stats["pnl_usd"], 2)

    # Best / worst by win rate (min 3 trades to qualify)
    qualified = {s: v for s, v in by_session.items() if v["trades"] >= 3}
    best_session  = max(qualified, key=lambda s: qualified[s]["win_rate"]) if qualified else None
    worst_session = min(qualified, key=lambda s: qualified[s]["win_rate"]) if qualified else None

    return {
        "by_session":    by_session,
        "best_session":  best_session,
        "worst_session": worst_session,
    }


def _compute_worst_conditions(closed_trades: list[dict]) -> list[dict]:
    """
    Identify the top-3 conditions (regime × volatility combos) with the worst win rate.

    Only conditions with at least 3 closed trades are evaluated.
    """
    combos: dict[str, dict] = {}
    for t in closed_trades:
        regime     = t.get("regime") or "Unknown"
        volatility = t.get("volatility") or "Unknown"
        key        = f"{regime} / {volatility}"
        if key not in combos:
            combos[key] = {"condition": key, "trades": 0, "wins": 0, "pnl_usd": 0.0}
        combos[key]["trades"] += 1
        if t.get("outcome") == "win":
            combos[key]["wins"] += 1
        combos[key]["pnl_usd"] += float(t.get("pnl_usd") or 0)

    results = []
    for stats in combos.values():
        if stats["trades"] >= 3:
            wr = stats["wins"] / stats["trades"] * 100
            results.append({
                "condition": stats["condition"],
                "trades":    stats["trades"],
                "win_rate":  round(wr, 1),
                "pnl_usd":   round(stats["pnl_usd"], 2),
            })

    results.sort(key=lambda x: x["win_rate"])
    return results[:3]


def _check_overfitting(closed_trades: list[dict]) -> dict:
    """
    Compare forward-testing win rate against the last backtest win rate.

    Raises an overfitting alert when the gap exceeds 15 percentage points,
    which suggests the optimizer found parameters that fit historical noise
    rather than true edge.

    Returns:
        backtest_win_rate   — from trades/backtest_result.json (None if unavailable)
        forward_win_rate    — current forward-testing win rate
        delta               — forward − backtest (negative = forward underperforms)
        alert               — True when |delta| > 15 pp
        message             — human-readable diagnosis
    """
    fwd_closed = [t for t in closed_trades if t.get("outcome") in ("win", "loss")]
    fwd_wins   = sum(1 for t in fwd_closed if t.get("outcome") == "win")
    fwd_wr     = round(fwd_wins / len(fwd_closed) * 100, 1) if fwd_closed else None

    bt_wr: float | None = None
    try:
        bt = _read_json(BACKTEST_FILE)
        bt_wr = float(bt.get("win_rate") or bt.get("summary", {}).get("win_rate") or 0) or None
    except Exception:
        pass

    if bt_wr is None or fwd_wr is None:
        return {
            "backtest_win_rate": bt_wr,
            "forward_win_rate":  fwd_wr,
            "delta":             None,
            "alert":             False,
            "message":           "Insufficient data to compare (need both backtest + forward results)",
        }

    delta = round(fwd_wr - bt_wr, 1)
    alert = abs(delta) > 15.0

    if alert and delta < 0:
        msg = (
            f"⚠️ OVERFITTING RISK: Forward win rate ({fwd_wr}%) is {abs(delta):.1f} pp "
            f"below backtest ({bt_wr}%). Parameters may be over-optimized. "
            f"Consider re-running optimizer with updated data."
        )
    elif alert and delta > 0:
        msg = (
            f"ℹ️ Forward win rate ({fwd_wr}%) is {delta:.1f} pp above backtest ({bt_wr}%). "
            f"Possible favorable market regime — verify with more data."
        )
    else:
        msg = (
            f"✅ Forward ({fwd_wr}%) vs backtest ({bt_wr}%) delta = {delta:+.1f} pp — "
            f"within normal variance."
        )

    return {
        "backtest_win_rate": bt_wr,
        "forward_win_rate":  fwd_wr,
        "delta":             delta,
        "alert":             alert,
        "message":           msg,
        "forward_sample":    len(fwd_closed),
    }


def compute_forward_testing() -> dict:
    """Compute forward testing metrics from live execution data."""
    now = datetime.now(timezone.utc)
    runtime  = _read_json(RUNTIME_FILE)
    closed   = _load_closed_trades()
    signals  = _load_csv_signals(days=7)

    # Also pull signal history (richer, has session/regime/confidence fields)
    sig_history = _load_signal_history()
    sh_closed   = [e for e in sig_history if e.get("outcome") in ("win", "loss")]

    # ── Stability metrics ─────────────────────────────────────────────────────
    status        = runtime.get("status", "unknown")
    uptime_secs   = runtime.get("uptime_seconds", 0) or 0
    restarts      = runtime.get("restart_count", 0) or 0
    crashes       = runtime.get("total_crashes", 0) or 0
    consec_fail   = runtime.get("consecutive_failures", 0) or 0
    loop_alive    = runtime.get("loop_alive", False)

    stability_score = 100
    if crashes > 0:       stability_score -= min(30, crashes * 10)
    if restarts > 2:      stability_score -= min(20, (restarts - 2) * 5)
    if consec_fail > 0:   stability_score -= min(20, consec_fail * 10)
    if not loop_alive:    stability_score -= 15
    stability_score = max(0, stability_score)

    stability_label = (
        "Excellent" if stability_score >= 85 else
        "Good"      if stability_score >= 70 else
        "Fair"      if stability_score >= 50 else
        "Poor"
    )

    # ── Signal distribution (last 7 days from CSV) ────────────────────────────
    buy_count = sell_count = no_trade_count = 0
    for row in signals:
        sig = row.get("signal", "")
        if sig == "BUY":       buy_count      += 1
        elif sig == "SELL":    sell_count     += 1
        else:                  no_trade_count += 1

    total_signals = buy_count + sell_count + no_trade_count
    signal_rate   = round(total_signals / 7, 1) if signals else 0.0  # signals/day

    # ── Trade execution metrics (from paper trades) ───────────────────────────
    recent_cutoff = now - timedelta(days=7)
    recent_trades: list[dict] = []
    for t in closed:
        ct = t.get("close_time") or t.get("closed_at") or ""
        try:
            if "T" in ct:
                td = datetime.fromisoformat(ct.replace("Z", "+00:00"))
            else:
                td = datetime.strptime(ct, "%Y-%m-%d %H:%M UTC").replace(tzinfo=timezone.utc)
            if td >= recent_cutoff:
                recent_trades.append(t)
        except Exception:
            recent_trades.append(t)

    total_recent  = len(recent_trades)
    wins_recent   = sum(1 for t in recent_trades if (t.get("outcome") or t.get("result", "")) == "win")
    losses_recent = total_recent - wins_recent
    win_rate_7d   = round(wins_recent / total_recent * 100, 1) if total_recent else None

    pnl_7d = sum(
        float(t.get("pnl_usd") or t.get("total_pnl_usd") or 0)
        for t in recent_trades
    )

    # ── Session tracking ──────────────────────────────────────────────────────
    sessions: dict[str, int] = {}
    for row in signals:
        sess = row.get("session", "unknown")
        sessions[sess] = sessions.get(sess, 0) + 1

    # ── Rolling stats (last 20 closed trades from signal history) ─────────────
    rolling_stats = _compute_rolling_stats(sh_closed, window=20)

    # ── Drawdown tracking ─────────────────────────────────────────────────────
    try:
        from config import PAPER_STARTING_BALANCE as _START_BAL
    except ImportError:
        _START_BAL = 10_000.0
    drawdown = _compute_drawdown(sh_closed, starting_balance=_START_BAL)

    # ── Session performance breakdown ─────────────────────────────────────────
    session_stats = _compute_session_stats(sh_closed)

    # ── Worst conditions ──────────────────────────────────────────────────────
    worst_conditions = _compute_worst_conditions(sh_closed)

    # ── Overfitting detection ─────────────────────────────────────────────────
    overfitting = _check_overfitting(sh_closed)

    # ── Testing phase classification ──────────────────────────────────────────
    phase: str
    if total_recent == 0:
        phase = "Initializing"
    elif total_recent < 10:
        phase = "Early Data Collection"
    elif total_recent < 30:
        phase = "Calibration Phase"
    elif total_recent < 100:
        phase = "Active Forward Testing"
    else:
        phase = "Mature Dataset"

    # ── Data quality score ────────────────────────────────────────────────────
    data_quality = min(100, int(total_recent / 100 * 70) + min(30, total_signals // 5))

    result = {
        "mode":              "forward_testing",
        "phase":             phase,
        "status":            status,
        "updated_at":        now.isoformat(),
        "uptime_seconds":    uptime_secs,
        "loop_alive":        loop_alive,

        "stability": {
            "score":               stability_score,
            "label":               stability_label,
            "restart_count":       restarts,
            "crash_count":         crashes,
            "consecutive_failures": consec_fail,
        },

        "signals_7d": {
            "total":        total_signals,
            "buy":          buy_count,
            "sell":         sell_count,
            "no_trade":     no_trade_count,
            "per_day":      signal_rate,
            "sessions":     sessions,
        },

        "execution_7d": {
            "total_trades":  total_recent,
            "wins":          wins_recent,
            "losses":        losses_recent,
            "win_rate":      win_rate_7d,
            "pnl_usd":       round(pnl_7d, 2),
        },

        "rolling_stats": rolling_stats,

        "drawdown":      drawdown,

        "session_performance": session_stats,

        "worst_conditions": worst_conditions,

        "overfitting":   overfitting,

        "data_quality": data_quality,

        "totals": {
            "all_closed_trades": len(closed),
            "all_signals_7d":    total_signals,
            "sh_closed_trades":  len(sh_closed),
        },
    }

    _write_json(STATE_FILE, result)
    return result


def load_state() -> dict:
    return _read_json(STATE_FILE)


if __name__ == "__main__":
    data = compute_forward_testing()
    if "--json" in sys.argv:
        print(json.dumps(data, default=str))
    else:
        print(f"Phase:           {data['phase']}")
        print(f"Status:          {data['status']}")
        print(f"Stability:       {data['stability']['label']} ({data['stability']['score']}/100)")
        print(f"Signals 7d:      {data['signals_7d']['total']} ({data['signals_7d']['per_day']}/day)")
        print(f"Trades 7d:       {data['execution_7d']['total_trades']} | WR {data['execution_7d']['win_rate']}%")
        print(f"P&L 7d:          ${data['execution_7d']['pnl_usd']:+.2f}")
        print(f"Data quality:    {data['data_quality']}/100")
        rs = data.get("rolling_stats", {})
        print(f"Rolling (last {rs.get('window','?')}): WR {rs.get('win_rate','—')}%  PF {rs.get('profit_factor','—')}")
        dd = data.get("drawdown", {})
        print(f"Drawdown:        Max {dd.get('max_drawdown_pct','—')}%  Current {dd.get('current_dd_pct','—')}%")
        ov = data.get("overfitting", {})
        print(f"Overfitting:     {ov.get('message','—')}")
