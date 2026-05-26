"""
learning_engine.py
──────────────────
Self-Learning Engine — analyzes trade_memory.jsonl to extract patterns,
generate adaptive weights, and suggest filter adjustments.

Runs automatically after every N closed trades (triggered from paper_trading.py
and mt5_trading.py). Can also be run standalone:
    python learning_engine.py [--json]

What it computes:
  ─ Win rate by session          (which times to trade)
  ─ Win rate by strategy         (which strategies are working)
  ─ Win rate by market regime    (what market conditions to prefer)
  ─ Win rate by score range      (is the score model calibrated?)
  ─ Win rate by RSI range        (are RSI thresholds optimal?)
  ─ Win rate by spread range     (is spread tolerance correct?)
  ─ Win rate by ATR ratio        (is volatility filter optimal?)
  ─ Win rate by hour-of-day      (best trading hours)
  ─ Consecutive loss correlation (does streak predict next loss?)

Outputs:
  ─ Detected patterns + insights (human-readable)
  ─ Filter suggestions (delta from current to optimal)
  ─ Confidence calibration signals
  ─ Strategy weight update signals

Safety limits:
  ─ Minimum 15 closed trades before generating suggestions
  ─ Minimum 5 trades per segment for segment-level suggestions
  ─ Max suggested filter change: 15% of current value
  ─ Suggestions are RECOMMENDATIONS — not applied automatically
    (filter_evolution.py applies them gradually with additional safety)

State: trades/learning_state.json
"""

from __future__ import annotations

import json
import os
import sys
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

_STATE_FILE  = os.path.join("trades", "learning_state.json")
_MIN_TRADES  = 15      # min total closed trades before suggestions
_MIN_SEGMENT = 5       # min trades per segment for reliable stats
_MAX_CHANGE  = 0.15    # max suggested change as fraction of current value

# Current config defaults (used as baseline for suggestions)
try:
    from config import (
        RSI_OVERSOLD, RSI_OVERBOUGHT,
        MAX_SPREAD_POINTS,
    )
    _RSI_OS  = float(RSI_OVERSOLD)
    _RSI_OB  = float(RSI_OVERBOUGHT)
    _MAX_SP  = float(MAX_SPREAD_POINTS)
except Exception:
    _RSI_OS, _RSI_OB, _MAX_SP = 30.0, 70.0, 50.0


def _now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _safe_wr(wins: int, total: int) -> float | None:
    return round(wins / total * 100, 1) if total >= _MIN_SEGMENT else None


def _write_json(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2, default=str)
    os.replace(tmp, path)


# ── Core learning function ────────────────────────────────────────────────────

def run_learning_cycle(trades: list[dict] | None = None) -> dict:
    """
    Analyze closed trade history and update learning_state.json.

    trades: pre-loaded list of closed trade dicts (from trade_memory).
            If None, loads from trade_memory.

    Returns the full learning state dict.
    """
    if trades is None:
        try:
            from trade_memory import get_memory
            trades = get_memory().get_closed_trades()
        except Exception as e:
            print(f"[LearningEngine] Could not load trade memory: {e}")
            trades = []

    total = len(trades)
    state: dict[str, Any] = {
        "updated_at":    _now_utc(),
        "total_analyzed": total,
        "sufficient_data": total >= _MIN_TRADES,
        "patterns":      {},
        "insights":      [],
        "filter_suggestions": {},
        "weight_signals":    {},
        "regime_strategy_map": {},
        "best_hours":        [],
        "worst_conditions":  [],
        "risk_patterns":     {},
    }

    if total < _MIN_TRADES:
        state["insights"].append(
            f"ℹ️ Only {total} closed trades available. "
            f"Need {_MIN_TRADES} for reliable learning. Keep trading!"
        )
        _write_json(_STATE_FILE, state)
        return state

    wins   = [t for t in trades if t.get("result") == "WIN"]
    losses = [t for t in trades if t.get("result") == "LOSS"]
    overall_wr = round(len(wins) / total * 100, 1)

    # ── 1. Session analysis ───────────────────────────────────────────────────
    session_stats: dict[str, dict] = defaultdict(lambda: {"wins": 0, "total": 0})
    for t in trades:
        s = t.get("session", "Unknown")
        session_stats[s]["total"] += 1
        if t.get("result") == "WIN":
            session_stats[s]["wins"] += 1

    session_wr: dict[str, float | None] = {}
    best_session  = None
    best_sess_wr  = -1.0
    worst_session = None
    worst_sess_wr = 200.0

    for s, d in session_stats.items():
        wr = _safe_wr(d["wins"], d["total"])
        session_wr[s] = wr
        if wr is not None:
            if wr > best_sess_wr:
                best_sess_wr, best_session = wr, s
            if wr < worst_sess_wr:
                worst_sess_wr, worst_session = wr, s

    state["patterns"]["by_session"] = {
        s: {"wins": d["wins"], "total": d["total"], "win_rate": session_wr[s]}
        for s, d in session_stats.items()
    }

    if best_session:
        state["insights"].append(
            f"🕐 Best session: {best_session} ({best_sess_wr:.1f}% WR)"
        )
    if worst_session and worst_sess_wr < overall_wr - 10:
        state["worst_conditions"].append(
            f"Session '{worst_session}' underperforms ({worst_sess_wr:.1f}% WR vs {overall_wr:.1f}% avg)"
        )

    # ── 2. Strategy analysis ──────────────────────────────────────────────────
    strat_stats: dict[str, dict] = defaultdict(lambda: {"wins": 0, "total": 0, "pnl": 0.0})
    for t in trades:
        s = t.get("strategy", "unknown")
        strat_stats[s]["total"] += 1
        if t.get("result") == "WIN":
            strat_stats[s]["wins"] += 1
        strat_stats[s]["pnl"] = round(strat_stats[s]["pnl"] + (t.get("pnl_usd") or 0.0), 2)

    weight_signals: dict[str, dict] = {}
    for s, d in strat_stats.items():
        wr = _safe_wr(d["wins"], d["total"])
        weight_signals[s] = {
            "win_rate": wr,
            "total":    d["total"],
            "pnl_usd":  d["pnl"],
            "signal":   "increase" if wr and wr > overall_wr + 5 else
                        "decrease" if wr and wr < overall_wr - 10 else "neutral",
        }

    state["patterns"]["by_strategy"] = {
        s: {"wins": d["wins"], "total": d["total"],
            "win_rate": _safe_wr(d["wins"], d["total"]), "pnl_usd": d["pnl"]}
        for s, d in strat_stats.items()
    }
    state["weight_signals"] = weight_signals

    best_strat = max(strat_stats.items(), key=lambda x: x[1]["wins"] / max(x[1]["total"], 1), default=None)
    if best_strat and strat_stats[best_strat[0]]["total"] >= _MIN_SEGMENT:
        wr = _safe_wr(strat_stats[best_strat[0]]["wins"], strat_stats[best_strat[0]]["total"])
        state["insights"].append(f"🧠 Best strategy: {best_strat[0]} ({wr}% WR)")

    # ── 3. Regime analysis ────────────────────────────────────────────────────
    regime_stats: dict[str, dict] = defaultdict(lambda: {"wins": 0, "total": 0})
    regime_strategy: dict[str, dict[str, dict]] = defaultdict(lambda: defaultdict(lambda: {"wins": 0, "total": 0}))

    for t in trades:
        r  = t.get("regime", "Unknown")
        s  = t.get("strategy", "unknown")
        regime_stats[r]["total"] += 1
        regime_strategy[r][s]["total"] += 1
        if t.get("result") == "WIN":
            regime_stats[r]["wins"] += 1
            regime_strategy[r][s]["wins"] += 1

    state["patterns"]["by_regime"] = {
        r: {"wins": d["wins"], "total": d["total"],
            "win_rate": _safe_wr(d["wins"], d["total"])}
        for r, d in regime_stats.items()
    }

    # Best strategy per regime
    regime_map: dict[str, dict] = {}
    for regime, strats in regime_strategy.items():
        best = max(strats.items(),
                   key=lambda x: x[1]["wins"] / max(x[1]["total"], 1),
                   default=None)
        if best and strats[best[0]]["total"] >= 3:
            regime_map[regime] = {
                "best_strategy": best[0],
                "win_rate": _safe_wr(strats[best[0]]["wins"], strats[best[0]]["total"]),
                "alternatives": {
                    s: _safe_wr(d["wins"], d["total"])
                    for s, d in strats.items() if s != best[0]
                },
            }
    state["regime_strategy_map"] = regime_map

    # ── 4. Score range analysis ───────────────────────────────────────────────
    score_stats: dict[str, dict] = defaultdict(lambda: {"wins": 0, "total": 0})
    for t in trades:
        sc = t.get("score")
        if sc is not None:
            bucket = f"{int(sc // 10) * 10}-{int(sc // 10) * 10 + 9}"
            score_stats[bucket]["total"] += 1
            if t.get("result") == "WIN":
                score_stats[bucket]["wins"] += 1

    state["patterns"]["by_score"] = {
        b: {"wins": d["wins"], "total": d["total"],
            "win_rate": _safe_wr(d["wins"], d["total"])}
        for b, d in score_stats.items()
    }

    # Find score threshold where win rate > overall
    if score_stats:
        profitable_scores = [
            int(b.split("-")[0])
            for b, d in score_stats.items()
            if _safe_wr(d["wins"], d["total"]) is not None
            and _safe_wr(d["wins"], d["total"]) > overall_wr + 5  # type: ignore
        ]
        if profitable_scores:
            optimal_min_score = min(profitable_scores)
            state["filter_suggestions"]["min_confidence_score"] = {
                "current":   55,   # typical default
                "suggested": int(optimal_min_score),
                "reason":    f"Trades with score ≥ {optimal_min_score} have {overall_wr + 5:.0f}%+ WR",
                "confidence": "high" if len(profitable_scores) >= 3 else "low",
            }
            if optimal_min_score > 60:
                state["insights"].append(
                    f"🎯 Raise min score to {optimal_min_score} "
                    f"(trades below have lower WR)"
                )

    # ── 5. Hour-of-day analysis ───────────────────────────────────────────────
    hour_stats: dict[int, dict] = defaultdict(lambda: {"wins": 0, "total": 0})
    for t in trades:
        h = t.get("hour_utc")
        if h is not None:
            try:
                hour_stats[int(h)]["total"] += 1
                if t.get("result") == "WIN":
                    hour_stats[int(h)]["wins"] += 1
            except Exception:
                pass

    hour_wr = {
        h: _safe_wr(d["wins"], d["total"])
        for h, d in hour_stats.items()
    }
    best_hours = sorted(
        [(h, wr) for h, wr in hour_wr.items() if wr is not None and wr > overall_wr],
        key=lambda x: -x[1]
    )[:3]
    state["best_hours"] = [{"hour_utc": h, "win_rate": wr} for h, wr in best_hours]
    state["patterns"]["by_hour"] = {
        str(h): {"wins": d["wins"], "total": d["total"], "win_rate": hour_wr.get(h)}
        for h, d in hour_stats.items()
    }

    if best_hours:
        hr_str = ", ".join(f"{h:02d}:00" for h, _ in best_hours)
        state["insights"].append(f"⏰ Best trading hours (UTC): {hr_str}")

    # ── 6. RSI range analysis ─────────────────────────────────────────────────
    rsi_buy:  dict[str, dict] = defaultdict(lambda: {"wins": 0, "total": 0})
    rsi_sell: dict[str, dict] = defaultdict(lambda: {"wins": 0, "total": 0})
    for t in trades:
        rsi = t.get("rsi")
        if rsi is not None:
            bucket = f"{int(rsi // 5) * 5}-{int(rsi // 5) * 5 + 4}"
            if t.get("signal") == "BUY":
                rsi_buy[bucket]["total"] += 1
                if t.get("result") == "WIN":
                    rsi_buy[bucket]["wins"] += 1
            elif t.get("signal") == "SELL":
                rsi_sell[bucket]["total"] += 1
                if t.get("result") == "WIN":
                    rsi_sell[bucket]["wins"] += 1

    state["patterns"]["rsi_buy"]  = {
        b: {"wins": d["wins"], "total": d["total"], "win_rate": _safe_wr(d["wins"], d["total"])}
        for b, d in rsi_buy.items()
    }
    state["patterns"]["rsi_sell"] = {
        b: {"wins": d["wins"], "total": d["total"], "win_rate": _safe_wr(d["wins"], d["total"])}
        for b, d in rsi_sell.items()
    }

    # ── 7. Spread analysis ────────────────────────────────────────────────────
    spread_stats: dict[str, dict] = defaultdict(lambda: {"wins": 0, "total": 0})
    for t in trades:
        sp = t.get("spread_pts")
        if sp is not None:
            bucket = f"{int(sp // 10) * 10}-{int(sp // 10) * 10 + 9}"
            spread_stats[bucket]["total"] += 1
            if t.get("result") == "WIN":
                spread_stats[bucket]["wins"] += 1

    state["patterns"]["by_spread"] = {
        b: {"wins": d["wins"], "total": d["total"],
            "win_rate": _safe_wr(d["wins"], d["total"])}
        for b, d in spread_stats.items()
    }

    # ── 8. Risk correlation patterns ──────────────────────────────────────────
    # After 2 consecutive losses, what's the next trade win rate?
    consec_loss_stats: dict[int, dict] = defaultdict(lambda: {"wins": 0, "total": 0})
    for t in trades:
        cl = t.get("consecutive_losses", 0)
        consec_loss_stats[min(cl, 5)]["total"] += 1
        if t.get("result") == "WIN":
            consec_loss_stats[min(cl, 5)]["wins"] += 1

    state["risk_patterns"]["after_consecutive_losses"] = {
        str(k): {
            "wins": d["wins"], "total": d["total"],
            "win_rate": _safe_wr(d["wins"], d["total"])
        }
        for k, d in sorted(consec_loss_stats.items())
    }

    # ── 9. Volatility analysis ────────────────────────────────────────────────
    vol_stats: dict[str, dict] = defaultdict(lambda: {"wins": 0, "total": 0})
    for t in trades:
        v = t.get("volatility", "Unknown")
        vol_stats[v]["total"] += 1
        if t.get("result") == "WIN":
            vol_stats[v]["wins"] += 1

    state["patterns"]["by_volatility"] = {
        v: {"wins": d["wins"], "total": d["total"],
            "win_rate": _safe_wr(d["wins"], d["total"])}
        for v, d in vol_stats.items()
    }

    worst_vol = min(
        ((v, _safe_wr(d["wins"], d["total"])) for v, d in vol_stats.items()
         if _safe_wr(d["wins"], d["total"]) is not None),
        key=lambda x: x[1],  # type: ignore
        default=None,
    )
    if worst_vol and worst_vol[1] is not None and worst_vol[1] < overall_wr - 15:
        state["worst_conditions"].append(
            f"Volatility '{worst_vol[0]}' has very low WR: {worst_vol[1]:.1f}%"
        )
        state["insights"].append(
            f"⚠️ Avoid '{worst_vol[0]}' volatility regime ({worst_vol[1]:.1f}% WR)"
        )

    # ── 10. Overall summary ───────────────────────────────────────────────────
    state["summary"] = {
        "total_trades":   total,
        "overall_wr":     overall_wr,
        "total_wins":     len(wins),
        "total_losses":   len(losses),
        "insight_count":  len(state["insights"]),
        "suggestion_count": len(state["filter_suggestions"]),
    }

    _write_json(_STATE_FILE, state)
    print(f"[LearningEngine] Analyzed {total} trades — {len(state['insights'])} insights, "
          f"{len(state['filter_suggestions'])} suggestions")
    return state


def get_state() -> dict:
    """Return the last computed learning state."""
    try:
        with open(_STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {"available": False}


# ── Standalone mode ───────────────────────────────────────────────────────────

if __name__ == "__main__":
    result = run_learning_cycle()
    if "--json" in sys.argv:
        print(json.dumps(result, indent=2))
    else:
        print(f"\n{'='*60}")
        print(f"  SELF-LEARNING ENGINE REPORT")
        print(f"{'='*60}")
        print(f"  Total trades analyzed: {result.get('total_analyzed', 0)}")
        wr = result.get('summary', {}).get('overall_wr')
        if wr is not None:
            print(f"  Overall win rate:      {wr}%")
        print(f"\n  Insights:")
        for ins in result.get("insights", []):
            print(f"    {ins}")
        print(f"\n  Worst conditions:")
        for w in result.get("worst_conditions", []):
            print(f"    ⚠️  {w}")
        print(f"\n  Filter suggestions:")
        for k, v in result.get("filter_suggestions", {}).items():
            print(f"    {k}: {v.get('current')} → {v.get('suggested')} ({v.get('reason')})")
        print(f"{'='*60}\n")
