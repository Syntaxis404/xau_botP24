"""
trade_memory.py
───────────────
Persistent historical database for all trade operations and market context.

Append-only JSONL log: trades/trade_memory.jsonl  (max 5 000 records)
Summary index:         trades/trade_memory_index.json

Every trade — paper or MT5, opened or closed, won or lost — is stored with
the FULL market context at the moment of entry, so the learning engine can
find causal patterns between market conditions and trade outcomes.

Schema (one JSON object per line):
  id              str       unique record id (auto-generated)
  record_type     str       "opened" | "closed" | "signal_only"
  symbol          str       e.g. "XAUUSD"
  mode            str       "paper" | "simulation" | "demo_live"
  strategy        str       e.g. "trend_following"
  session         str       "London" | "New_York" | "Asian"
  regime          str       "Trending Up" | "Trending Down" | "Ranging"
  volatility      str       "High" | "Normal" | "Low"
  signal          str       "BUY" | "SELL" | "NO TRADE"
  ── Market snapshot ──────────────────────────────────────────────────────────
  price           float     entry/signal price
  rsi             float     RSI(5m) at signal time
  atr             float     ATR(1H) at signal time
  ema_ratio       float     ema50/ema200 ratio (trend strength proxy)
  spread_pts      float|null current spread in points
  atr_ratio       float     atr / rolling_avg_atr  (volatility multiplier)
  ── Trade plan ───────────────────────────────────────────────────────────────
  sl              float     stop-loss price
  tp              float     take-profit price
  lot             float     lot size
  risk_usd        float     risk in USD
  score           float|null setup quality score (0–100)
  score_grade     str|null  "High" | "Medium" | "Low"
  ── Timing ───────────────────────────────────────────────────────────────────
  opened_at       str       ISO timestamp of entry
  closed_at       str|null  ISO timestamp of close (null while open)
  duration_min    float|null holding time in minutes (null while open)
  hour_utc        int       hour of entry (0–23, for time-of-day analysis)
  ── Outcome (filled when trade closes) ───────────────────────────────────────
  result          str|null  "WIN" | "LOSS" | null
  exit_reason     str|null  "TP" | "SL" | "MANUAL" | null
  pnl_usd         float|null profit/loss in USD
  pnl_pts         float|null profit/loss in price points
  exit_price      float|null actual close price
  quality_grade   str|null  "A+" | "A" | "B" | "C" | "D" (filled on close)
  ── Risk context ─────────────────────────────────────────────────────────────
  trades_today    int       trades already taken today at entry time
  consecutive_losses int    consecutive losses before this trade
  daily_pnl_before float   daily P&L before this trade opened
  balance         float     account balance at entry

Usage:
    from trade_memory import TradeMemory

    mem = TradeMemory()
    record_id = mem.log_opened(
        trade_id="PT-42", symbol="XAUUSD", mode="paper",
        strategy="trend_following", session="London",
        regime_info={"regime": "Trending Up", "volatility": "Normal", "atr_ratio": 1.1},
        signal="BUY", price=3350.0, rsi=38.5, atr=8.2, ema_ratio=1.0015,
        spread_pts=12.0, sl=3338.0, tp=3380.0, lot=0.05, risk_usd=60.0,
        score=74.0, score_grade="High",
        trades_today=1, consecutive_losses=0, daily_pnl_before=-25.0, balance=10000.0,
    )
    mem.log_closed(
        record_id=record_id,
        result="WIN", exit_reason="TP", pnl_usd=14.85, pnl_pts=30.0,
        exit_price=3380.0, duration_min=65.0, quality_grade="A",
    )
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from typing import Any

# ── Constants ─────────────────────────────────────────────────────────────────

_MEMORY_FILE  = os.path.join("trades", "trade_memory.jsonl")
_INDEX_FILE   = os.path.join("trades", "trade_memory_index.json")
_MAX_RECORDS  = 5_000
_MIN_INDEX_REBUILD = 50      # rebuild index every N new closed records


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def _now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

def _uid() -> str:
    return str(uuid.uuid4())[:12]


# ── TradeMemory ───────────────────────────────────────────────────────────────

class TradeMemory:
    """
    Append-only trade memory database.

    All writes are to a JSONL file (one JSON object per line).
    An in-memory index is rebuilt periodically for fast analytics.
    """

    def __init__(self) -> None:
        os.makedirs("trades", exist_ok=True)
        self._pending_close: dict[str, str] = {}  # trade_id → record_id
        self._new_closed = 0

    # ── Write ─────────────────────────────────────────────────────────────────

    def log_opened(
        self,
        *,
        trade_id:           str | int,
        symbol:             str             = "XAUUSD",
        mode:               str             = "paper",
        strategy:           str | None      = None,
        session:            str | None      = None,
        regime_info:        dict | None     = None,
        signal:             str,
        price:              float,
        rsi:                float | None    = None,
        atr:                float | None    = None,
        ema_ratio:          float | None    = None,
        spread_pts:         float | None    = None,
        sl:                 float           = 0.0,
        tp:                 float           = 0.0,
        lot:                float           = 0.01,
        risk_usd:           float           = 0.0,
        score:              float | None    = None,
        score_grade:        str | None      = None,
        trades_today:       int             = 0,
        consecutive_losses: int             = 0,
        daily_pnl_before:   float           = 0.0,
        balance:            float           = 0.0,
    ) -> str:
        """Append an 'opened' record. Returns the record_id."""
        regime = regime_info or {}
        hour_utc = datetime.now(timezone.utc).hour
        record_id = _uid()
        record: dict[str, Any] = {
            "id":                 record_id,
            "trade_id":           str(trade_id),
            "record_type":        "opened",
            "symbol":             symbol,
            "mode":               mode,
            "strategy":           strategy or "unknown",
            "session":            session or "unknown",
            "regime":             regime.get("regime", "Unknown"),
            "volatility":         regime.get("volatility", "Unknown"),
            "signal":             signal,
            "price":              price,
            "rsi":                rsi,
            "atr":                atr,
            "ema_ratio":          ema_ratio,
            "spread_pts":         spread_pts,
            "atr_ratio":          regime.get("atr_ratio"),
            "sl":                 sl,
            "tp":                 tp,
            "lot":                lot,
            "risk_usd":           risk_usd,
            "score":              score,
            "score_grade":        score_grade,
            "opened_at":          _now_iso(),
            "closed_at":          None,
            "duration_min":       None,
            "hour_utc":           hour_utc,
            "result":             None,
            "exit_reason":        None,
            "pnl_usd":            None,
            "pnl_pts":            None,
            "exit_price":         None,
            "quality_grade":      None,
            "trades_today":       trades_today,
            "consecutive_losses": consecutive_losses,
            "daily_pnl_before":   daily_pnl_before,
            "balance":            balance,
        }
        self._append(record)
        self._pending_close[str(trade_id)] = record_id
        return record_id

    def log_closed(
        self,
        *,
        record_id:     str | None    = None,
        trade_id:      str | int | None = None,
        result:        str,
        exit_reason:   str           = "unknown",
        pnl_usd:       float         = 0.0,
        pnl_pts:       float         = 0.0,
        exit_price:    float         = 0.0,
        duration_min:  float | None  = None,
        quality_grade: str | None    = None,
    ) -> str | None:
        """
        Append a 'closed' patch record linked to the opened record.
        Returns the patch record_id, or None if parent not found.
        """
        # Resolve record_id from trade_id if needed
        if record_id is None and trade_id is not None:
            record_id = self._pending_close.get(str(trade_id))

        if record_id is None:
            return None

        patch: dict[str, Any] = {
            "id":           _uid(),
            "parent_id":    record_id,
            "record_type":  "closed",
            "closed_at":    _now_iso(),
            "result":       result,
            "exit_reason":  exit_reason,
            "pnl_usd":      pnl_usd,
            "pnl_pts":      pnl_pts,
            "exit_price":   exit_price,
            "duration_min": duration_min,
            "quality_grade": quality_grade,
        }
        self._append(patch)
        self._new_closed += 1

        # Rebuild index periodically
        if self._new_closed >= _MIN_INDEX_REBUILD:
            self._new_closed = 0
            try:
                self.rebuild_index()
            except Exception as e:
                print(f"[TradeMemory] Index rebuild error: {e}")

        return patch["id"]

    def log_signal_only(
        self,
        *,
        symbol:      str         = "XAUUSD",
        mode:        str         = "paper",
        strategy:    str | None  = None,
        session:     str | None  = None,
        regime_info: dict | None = None,
        signal:      str         = "NO TRADE",
        price:       float       = 0.0,
        reason:      str         = "",
        score:       float | None = None,
    ) -> None:
        """Record a signal that was blocked (for rejection pattern analysis)."""
        record: dict[str, Any] = {
            "id":          _uid(),
            "record_type": "signal_only",
            "symbol":      symbol,
            "mode":        mode,
            "strategy":    strategy or "unknown",
            "session":     session or "unknown",
            "regime":      (regime_info or {}).get("regime", "Unknown"),
            "volatility":  (regime_info or {}).get("volatility", "Unknown"),
            "signal":      signal,
            "price":       price,
            "score":       score,
            "hour_utc":    datetime.now(timezone.utc).hour,
            "opened_at":   _now_iso(),
            "reason":      reason,
            "result":      None,
        }
        self._append(record)

    def _append(self, record: dict) -> None:
        """Append one record to the JSONL file (trim if over _MAX_RECORDS)."""
        try:
            # Check file size and trim if needed
            if os.path.isfile(_MEMORY_FILE):
                with open(_MEMORY_FILE) as f:
                    lines = f.readlines()
                if len(lines) >= _MAX_RECORDS:
                    # Keep last 90% of records
                    keep = int(_MAX_RECORDS * 0.9)
                    with open(_MEMORY_FILE, "w") as f:
                        f.writelines(lines[-keep:])

            with open(_MEMORY_FILE, "a") as f:
                f.write(json.dumps(record) + "\n")
        except Exception as e:
            print(f"[TradeMemory] Append error: {e}")

    # ── Read ──────────────────────────────────────────────────────────────────

    def get_all_records(self) -> list[dict]:
        """Load all JSONL records into memory."""
        records: list[dict] = []
        if not os.path.isfile(_MEMORY_FILE):
            return records
        try:
            with open(_MEMORY_FILE) as f:
                for line in f:
                    line = line.strip()
                    if line:
                        try:
                            records.append(json.loads(line))
                        except json.JSONDecodeError:
                            pass
        except Exception as e:
            print(f"[TradeMemory] Read error: {e}")
        return records

    def get_closed_trades(self, n: int | None = None) -> list[dict]:
        """
        Return merged opened+closed records for completed trades.
        Each entry is the full context dict ready for analysis.
        n = None returns all; n = 50 returns most recent 50.
        """
        records = self.get_all_records()

        # Build map: parent_id → latest close patch
        opens:  dict[str, dict] = {}
        closes: dict[str, dict] = {}

        for r in records:
            rt = r.get("record_type")
            if rt == "opened":
                opens[r["id"]] = r
            elif rt == "closed":
                pid = r.get("parent_id", "")
                closes[pid] = r   # keep latest

        merged: list[dict] = []
        for record_id, op in opens.items():
            if record_id in closes:
                cl = closes[record_id]
                m = {**op, **{k: v for k, v in cl.items() if k not in ("id",)}}
                merged.append(m)

        # Sort by opened_at
        merged.sort(key=lambda x: x.get("opened_at", ""))
        if n is not None:
            merged = merged[-n:]
        return merged

    def get_recent_opens(self, n: int = 50) -> list[dict]:
        """Return the N most recent opened records (including still-open trades)."""
        records = [r for r in self.get_all_records() if r.get("record_type") == "opened"]
        return records[-n:]

    # ── Index ─────────────────────────────────────────────────────────────────

    def rebuild_index(self) -> dict:
        """Rebuild the summary index from all JSONL records."""
        trades = self.get_closed_trades()
        if not trades:
            index: dict[str, Any] = {"updated_at": _now_utc(), "total_closed": 0}
            _write_json(_INDEX_FILE, index)
            return index

        wins    = [t for t in trades if t.get("result") == "WIN"]
        losses  = [t for t in trades if t.get("result") == "LOSS"]
        total   = len(trades)
        win_rate = round(len(wins) / total * 100, 1) if total else 0

        # By session
        by_session: dict[str, dict] = {}
        for t in trades:
            s = t.get("session", "unknown")
            if s not in by_session:
                by_session[s] = {"total": 0, "wins": 0}
            by_session[s]["total"] += 1
            if t.get("result") == "WIN":
                by_session[s]["wins"] += 1
        for s, d in by_session.items():
            d["win_rate"] = round(d["wins"] / d["total"] * 100, 1) if d["total"] else 0

        # By strategy
        by_strategy: dict[str, dict] = {}
        for t in trades:
            s = t.get("strategy", "unknown")
            if s not in by_strategy:
                by_strategy[s] = {"total": 0, "wins": 0, "pnl_usd": 0.0}
            by_strategy[s]["total"] += 1
            if t.get("result") == "WIN":
                by_strategy[s]["wins"] += 1
            by_strategy[s]["pnl_usd"] = round(
                by_strategy[s]["pnl_usd"] + (t.get("pnl_usd") or 0.0), 2
            )
        for s, d in by_strategy.items():
            d["win_rate"] = round(d["wins"] / d["total"] * 100, 1) if d["total"] else 0

        # By regime
        by_regime: dict[str, dict] = {}
        for t in trades:
            r = t.get("regime", "Unknown")
            if r not in by_regime:
                by_regime[r] = {"total": 0, "wins": 0}
            by_regime[r]["total"] += 1
            if t.get("result") == "WIN":
                by_regime[r]["wins"] += 1
        for r, d in by_regime.items():
            d["win_rate"] = round(d["wins"] / d["total"] * 100, 1) if d["total"] else 0

        # By score bucket
        by_score: dict[str, dict] = {}
        for t in trades:
            sc = t.get("score")
            if sc is not None:
                bucket = f"{int(sc // 10) * 10}-{int(sc // 10) * 10 + 9}"
                if bucket not in by_score:
                    by_score[bucket] = {"total": 0, "wins": 0}
                by_score[bucket]["total"] += 1
                if t.get("result") == "WIN":
                    by_score[bucket]["wins"] += 1
        for b, d in by_score.items():
            d["win_rate"] = round(d["wins"] / d["total"] * 100, 1) if d["total"] else 0

        # By hour
        by_hour: dict[str, dict] = {}
        for t in trades:
            h = str(t.get("hour_utc", "?"))
            if h not in by_hour:
                by_hour[h] = {"total": 0, "wins": 0}
            by_hour[h]["total"] += 1
            if t.get("result") == "WIN":
                by_hour[h]["wins"] += 1
        for h, d in by_hour.items():
            d["win_rate"] = round(d["wins"] / d["total"] * 100, 1) if d["total"] else 0

        # PnL stats
        pnls = [t.get("pnl_usd") or 0.0 for t in trades]
        total_pnl = round(sum(pnls), 2)
        avg_win   = round(sum(t.get("pnl_usd") or 0.0 for t in wins)  / len(wins),  2) if wins   else 0
        avg_loss  = round(sum(t.get("pnl_usd") or 0.0 for t in losses) / len(losses), 2) if losses else 0
        pf = round(abs(avg_win * len(wins)) / abs(avg_loss * len(losses)), 2) if losses and avg_loss != 0 else None

        # Quality grade distribution
        grade_dist: dict[str, int] = {}
        for t in trades:
            g = t.get("quality_grade") or "ungraded"
            grade_dist[g] = grade_dist.get(g, 0) + 1

        index = {
            "updated_at":   _now_utc(),
            "total_closed": total,
            "total_open":   len([r for r in self.get_all_records()
                                 if r.get("record_type") == "opened"]) - total,
            "wins":         len(wins),
            "losses":       len(losses),
            "win_rate":     win_rate,
            "total_pnl_usd": total_pnl,
            "avg_win_usd":  avg_win,
            "avg_loss_usd": avg_loss,
            "profit_factor": pf,
            "by_session":   by_session,
            "by_strategy":  by_strategy,
            "by_regime":    by_regime,
            "by_score":     by_score,
            "by_hour":      by_hour,
            "grade_dist":   grade_dist,
        }
        _write_json(_INDEX_FILE, index)
        return index

    def get_index(self) -> dict:
        """Return cached index, rebuilding if stale or missing."""
        try:
            if os.path.isfile(_INDEX_FILE):
                with open(_INDEX_FILE) as f:
                    return json.load(f)
        except Exception:
            pass
        return self.rebuild_index()


# ── Helpers ───────────────────────────────────────────────────────────────────

def _write_json(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2, default=str)
    os.replace(tmp, path)


# ── Module-level singleton ────────────────────────────────────────────────────

_mem: TradeMemory | None = None


def get_memory() -> TradeMemory:
    global _mem
    if _mem is None:
        _mem = TradeMemory()
    return _mem


def bootstrap_from_paper_trades() -> int:
    """
    One-time migration: read existing paper_trades.json closed trades
    and write them to trade_memory.jsonl.  Returns count ingested.
    """
    paper_file = os.path.join("trades", "paper_trades.json")
    if not os.path.isfile(paper_file):
        return 0
    if os.path.isfile(_MEMORY_FILE):
        # Already bootstrapped — don't duplicate
        return 0
    try:
        with open(paper_file) as f:
            state = json.load(f)
    except Exception:
        return 0

    mem   = get_memory()
    count = 0
    for t in state.get("closed_trades", []):
        rec_id = mem.log_opened(
            trade_id      = t.get("id", f"legacy-{count}"),
            mode          = "paper",
            strategy      = t.get("strategy", "unknown"),
            session       = t.get("session", "unknown"),
            regime_info   = {
                "regime":     t.get("regime", "Unknown"),
                "volatility": t.get("volatility", "Unknown"),
            },
            signal        = t.get("signal", "unknown"),
            price         = t.get("entry_price", 0.0),
            score         = t.get("score"),
            score_grade   = t.get("score_grade"),
            sl            = t.get("stop_loss", 0.0),
            tp            = t.get("take_profit", 0.0),
            lot           = t.get("lot", 0.01),
            risk_usd      = t.get("risk_usd", 0.0),
        )
        pnl_pts = t.get("pnl_points", 0.0)
        pnl_usd = t.get("pnl_usd", 0.0)
        mem.log_closed(
            record_id     = rec_id,
            result        = t.get("result", "LOSS"),
            exit_reason   = "TP" if t.get("result") == "WIN" else "SL",
            pnl_usd       = pnl_usd,
            pnl_pts       = pnl_pts,
            exit_price    = t.get("close_price", 0.0),
            duration_min  = t.get("holding_time_minutes"),
        )
        count += 1

    mem.rebuild_index()
    print(f"[TradeMemory] Bootstrapped {count} trades from paper_trades.json")
    return count
