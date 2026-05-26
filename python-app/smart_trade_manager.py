"""
smart_trade_manager.py
──────────────────────
Institutional Smart Trade Management Engine for XAUUSD.

Manages open paper trades dynamically every bot cycle:
  • Dynamic SL based on ATR + volatility regime
  • Adaptive TP based on trend strength
  • Automatic break-even (BE) activation
  • Institutional trailing stop (step-based, not linear)
  • Partial profit taking: TP1 (1.5×ATR) and TP2 (2.5×ATR)
  • Exit AI score — composite score for early close decisions
  • Reversal-burst protection (sudden counter-move detection)
  • Trend exhaustion detection (RSI divergence + momentum fade)
  • Session-aware management: London vs NY vs Off-hours
  • Mode selection: aggressive (high confidence + peak session)
    or conservative (low confidence / high vol / off-session)

State file: python-app/trades/smart_trade_management.json
"""

import json
import os
import math
from datetime import datetime, timezone

_BOT_DIR    = os.path.dirname(os.path.abspath(__file__))
_TRADES_DIR = os.path.join(_BOT_DIR, "trades")
_SM_FILE    = os.path.join(_TRADES_DIR, "smart_trade_management.json")
_PAPER_FILE = os.path.join(_TRADES_DIR, "paper_trades.json")
_CYCLE_FILE = os.path.join(_TRADES_DIR, "last_cycle.json")
_ADAPTIVE_FILE = os.path.join(_TRADES_DIR, "adaptive_state.json")
_AI_FILE    = os.path.join(_TRADES_DIR, "ai_calibration.json")
_CONF_FILE  = os.path.join(_TRADES_DIR, "confidence_calibration.json")
_RISK_FILE  = os.path.join(_TRADES_DIR, "risk_state.json")
_ENTRY_Q_FILE = os.path.join(_TRADES_DIR, "entry_quality_state.json")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read_json(path: str) -> dict:
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return {}


def _write_json_atomic(path: str, data: dict) -> None:
    tmp = path + ".tmp"
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(tmp, "w") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, path)
    except Exception as e:
        print(f"[SmartTM] write error {path}: {e}")
        try:
            with open(path, "w") as f:
                json.dump(data, f, indent=2)
        except Exception:
            pass


# ──────────────────────────────────────────────────────────────────────────────
# Configuration constants
# ──────────────────────────────────────────────────────────────────────────────

# Break-even: activate when price moves this many ATR multiples in favor
BE_ATR_TRIGGER       = 1.0   # 1× ATR profit → move SL to break-even
BE_BUFFER_PIPS       = 0.5   # Add tiny buffer above entry for BE (avoid spread noise)

# Trailing stop: start trailing after this ATR profit
TRAIL_ATR_START      = 1.5   # 1.5× ATR profit → start trailing
TRAIL_ATR_STEP       = 0.5   # Trail in increments of 0.5× ATR
TRAIL_ATR_DISTANCE   = 1.0   # Trailing stop stays 1× ATR behind peak

# Partial TP levels
TP1_ATR_MULTIPLE     = 1.5   # First partial target = entry ± 1.5× ATR
TP2_ATR_MULTIPLE     = 2.5   # Second partial target = entry ± 2.5× ATR
TP1_SIZE_PCT         = 0.5   # Close 50% of position at TP1
TP2_SIZE_PCT         = 0.5   # Close remaining 50% at TP2

# Exit AI thresholds
EXIT_SCORE_CLOSE     = 80    # Score ≥ 80 → immediate close
EXIT_SCORE_WARN      = 60    # Score ≥ 60 → log warning, tighten SL

# Trend exhaustion
EXHAUSTION_RSI_OB    = 75    # BUY trade: RSI above this in overbought = exhaustion risk
EXHAUSTION_RSI_OS    = 25    # SELL trade: RSI below this = exhaustion risk

# Reversal protection: close if price moves this many ATR against us from peak
REVERSAL_ATR_DIST    = 0.8   # 0.8× ATR reversal from peak → close

# Session multipliers for aggressiveness
SESSION_MULTIPLIERS  = {
    "London":  1.2,   # Peak session — more aggressive
    "NY":      1.1,   # High liquidity — slightly aggressive
    "Overlap": 1.3,   # London+NY overlap — most aggressive
    "Asian":   0.8,   # Low liquidity — conservative
    "Off":     0.7,   # Off-hours — most conservative
}

# Confidence score thresholds for mode selection
CONF_HIGH_THRESHOLD  = 70    # confidence ≥ 70 → aggressive mode
CONF_LOW_THRESHOLD   = 40    # confidence < 40 → ultra-conservative mode


# ──────────────────────────────────────────────────────────────────────────────
# SmartTradeManager
# ──────────────────────────────────────────────────────────────────────────────

class SmartTradeManager:

    def __init__(self):
        self._state: dict = self._load_state()

    # ── State persistence ──────────────────────────────────────────────────────

    def _load_state(self) -> dict:
        data = _read_json(_SM_FILE)
        return data if data else {"active_trades": {}, "last_run": None}

    def _save_state(self, state: dict) -> None:
        _write_json_atomic(_SM_FILE, state)

    # ── Market data loading ────────────────────────────────────────────────────

    def _load_market(self) -> dict:
        """Pull price, ATR, trend_strength, RSI, session from last_cycle.json."""
        cycle = _read_json(_CYCLE_FILE)
        market: dict = {
            "price":          cycle.get("price"),
            "atr":            cycle.get("atr"),
            "rsi_5m":         cycle.get("rsi_5m"),
            "rsi_1h":         cycle.get("rsi_1h"),
            "trend_1h":       cycle.get("trend_1h", "Unknown"),
            "trend_15m":      cycle.get("trend_15m", "Unknown"),
            "trend_strength": cycle.get("trend_strength", 0.5),
            "session":        cycle.get("session", "Off"),
            "regime":         cycle.get("regime", "Ranging"),
            "volatility":     cycle.get("volatility", "Normal"),
            "atr_ratio":      cycle.get("atr_ratio", 1.0),
            "ema50_1h":       cycle.get("ema50_1h"),
            "ema200_1h":      cycle.get("ema200_1h"),
        }
        return market

    def _load_ai_state(self) -> dict:
        """Load AI calibration confidence and exit recommendations."""
        ai = _read_json(_AI_FILE)
        conf = _read_json(_CONF_FILE)
        adaptive = _read_json(_ADAPTIVE_FILE)
        entry_q = _read_json(_ENTRY_Q_FILE)

        # Confidence score: from confidence_calibration or adaptive engine
        conf_score = None
        if conf:
            conf_score = conf.get("overall_accuracy") or conf.get("confidence_score")
        if conf_score is None and adaptive:
            conf_score = (adaptive.get("trade_score") or 50)

        return {
            "confidence_score": conf_score,
            "ai_available":     ai.get("available", False),
            "ai_bias":          ai.get("bias"),
            "ai_risk_level":    ai.get("risk_level", "MEDIUM"),
            "trade_approved":   ai.get("trade_approved", True),
            "adaptive_mode":    adaptive.get("risk_mode", "NORMAL"),
            "sl_multiplier":    adaptive.get("sl_multiplier", 1.5),
            "tp_multiplier":    adaptive.get("tp_multiplier", 2.5),
            "entry_quality":    entry_q.get("composite_score"),
            "entry_grade":      entry_q.get("grade"),
        }

    # ── Management mode selection ──────────────────────────────────────────────

    def _get_management_mode(self, ai_state: dict, market: dict) -> str:
        """
        Returns 'aggressive', 'balanced', or 'conservative' based on:
        - AI confidence score
        - Session liquidity
        - Volatility regime
        """
        conf  = ai_state.get("confidence_score") or 50
        sess  = market.get("session", "Off")
        vol   = market.get("volatility", "Normal")
        regime = market.get("regime", "Ranging")

        sess_mult = SESSION_MULTIPLIERS.get(sess, 0.8)

        # High-volatility → more conservative regardless of confidence
        if vol == "High" or market.get("atr_ratio", 1.0) > 2.0:
            return "conservative"

        # Ranging market → conservative
        if regime == "Ranging" and conf < CONF_HIGH_THRESHOLD:
            return "conservative"

        # Map confidence + session to mode
        effective_conf = conf * sess_mult

        if effective_conf >= CONF_HIGH_THRESHOLD * 1.1:
            return "aggressive"
        elif effective_conf >= CONF_LOW_THRESHOLD:
            return "balanced"
        else:
            return "conservative"

    # ── Trend exhaustion detection ─────────────────────────────────────────────

    def _detect_exhaustion(self, trade: dict, market: dict) -> tuple[bool, str]:
        """
        Returns (exhaustion_detected, reason).
        Signals trend is running out of momentum.
        """
        direction = trade.get("signal", trade.get("direction", ""))
        rsi_5m    = market.get("rsi_5m")
        rsi_1h    = market.get("rsi_1h")
        trend     = market.get("trend_strength", 0.5)
        atr_ratio = market.get("atr_ratio", 1.0)

        reasons = []

        # RSI overbought/oversold exhaustion
        if rsi_5m is not None:
            if direction == "BUY" and rsi_5m >= EXHAUSTION_RSI_OB:
                reasons.append(f"RSI(5m) overbought ({rsi_5m:.1f})")
            elif direction == "SELL" and rsi_5m <= EXHAUSTION_RSI_OS:
                reasons.append(f"RSI(5m) oversold ({rsi_5m:.1f})")

        # RSI 1H divergence: BUY trade but 1H RSI dropping
        if rsi_1h is not None and rsi_5m is not None:
            if direction == "BUY" and rsi_1h < 45 and rsi_5m > 60:
                reasons.append("1H/5M RSI divergence (bearish)")
            elif direction == "SELL" and rsi_1h > 55 and rsi_5m < 40:
                reasons.append("1H/5M RSI divergence (bullish)")

        # Trend strength fading
        if trend < 0.3:
            reasons.append(f"Trend strength weak ({trend:.2f})")

        # Extreme ATR spike (volatility collapse risk)
        if atr_ratio > 2.5:
            reasons.append(f"ATR spike ({atr_ratio:.1f}× normal)")

        # EMA crossover against trade direction
        ema50 = market.get("ema50_1h")
        ema200 = market.get("ema200_1h")
        price = market.get("price")
        if ema50 and ema200 and price:
            if direction == "BUY" and price < ema50:
                reasons.append("Price below EMA50 — trend weakening")
            elif direction == "SELL" and price > ema50:
                reasons.append("Price above EMA50 — trend weakening")

        detected = len(reasons) >= 2
        return detected, "; ".join(reasons) if reasons else ""

    # ── Reversal burst detection ───────────────────────────────────────────────

    def _detect_reversal(self, trade: dict, market: dict, managed: dict) -> tuple[bool, str]:
        """
        Detects sudden sharp reversal from peak price.
        Returns (reversal_alert, reason).
        """
        direction   = trade.get("signal", trade.get("direction", ""))
        current     = market.get("price")
        atr         = market.get("atr")
        peak_price  = managed.get("peak_price")

        if current is None or atr is None or atr <= 0:
            return False, ""

        if peak_price is None:
            return False, ""

        # How far has price moved against us from peak?
        if direction == "BUY":
            drawback = peak_price - current  # positive = pulling back
        else:
            drawback = current - peak_price  # positive = pulling back

        threshold = REVERSAL_ATR_DIST * atr

        if drawback >= threshold:
            pct = drawback / atr
            return True, f"Price reversed {pct:.1f}×ATR from peak ({peak_price:.2f}→{current:.2f})"

        return False, ""

    # ── Exit AI score ──────────────────────────────────────────────────────────

    def _compute_exit_score(
        self, trade: dict, market: dict, managed: dict, ai_state: dict
    ) -> tuple[int, list[str]]:
        """
        Composite exit score 0-100. Higher = exit sooner.
        Combines: exhaustion, reversal, AI bias, trend, session, float P&L.
        """
        score   = 0
        reasons = []

        direction = trade.get("signal", trade.get("direction", ""))
        atr       = market.get("atr") or 1
        price     = market.get("price")
        entry     = trade.get("entry_price", 0)

        if price is None:
            return 0, []

        float_pts = (price - entry) if direction == "BUY" else (entry - price)
        float_atr = float_pts / atr if atr else 0

        # 1. Exhaustion detected (up to +30)
        exhausted, ex_reason = self._detect_exhaustion(trade, market)
        if exhausted:
            score += 30
            reasons.append(f"Exhaustion: {ex_reason}")

        # 2. Reversal from peak (up to +25)
        reversal, rev_reason = self._detect_reversal(trade, market, managed)
        if reversal:
            score += 25
            reasons.append(f"Reversal: {rev_reason}")

        # 3. AI bias against trade direction (up to +20)
        ai_bias = ai_state.get("ai_bias")
        if ai_bias:
            if direction == "BUY" and ai_bias in ("SELL", "BEARISH"):
                score += 20
                reasons.append(f"AI bias contra: {ai_bias}")
            elif direction == "SELL" and ai_bias in ("BUY", "BULLISH"):
                score += 20
                reasons.append(f"AI bias contra: {ai_bias}")

        # 4. Session deterioration (+10 if moving into off-hours)
        sess = market.get("session", "Off")
        if sess in ("Asian", "Off"):
            score += 10
            reasons.append(f"Session: {sess} (low liquidity)")

        # 5. Float P&L deterioration — beyond TP1 but pulling back (+15)
        if float_atr >= TP1_ATR_MULTIPLE and float_atr < TP1_ATR_MULTIPLE * 0.7:
            score += 15
            reasons.append("Profit giving back (beyond TP1, pulling back)")

        # 6. Risk level — high AI risk (up to +10)
        ai_risk = ai_state.get("ai_risk_level", "MEDIUM")
        if ai_risk == "HIGH":
            score += 10
            reasons.append("AI risk level: HIGH")

        # 7. Trend contradiction (up to +15)
        trend_1h = market.get("trend_1h", "")
        if direction == "BUY" and trend_1h == "Bearish":
            score += 15
            reasons.append("1H trend contra BUY")
        elif direction == "SELL" and trend_1h == "Bullish":
            score += 15
            reasons.append("1H trend contra SELL")

        return min(score, 100), reasons

    # ── Single trade management ────────────────────────────────────────────────

    def _manage_trade(
        self,
        trade: dict,
        market: dict,
        ai_state: dict,
        mode: str,
        managed_prev: dict,
    ) -> dict:
        """
        Apply all management rules to a single trade.
        Returns updated managed state for this trade.
        """
        direction   = trade.get("signal", trade.get("direction", "BUY"))
        entry       = float(trade.get("entry_price", 0))
        lot         = float(trade.get("lot", trade.get("lot_size", 0.01)))
        strategy    = trade.get("strategy", "unknown")
        open_time   = trade.get("open_time", trade.get("timestamp", ""))
        trade_id    = trade.get("id", "")
        orig_sl     = float(trade.get("stop_loss", 0))
        orig_tp     = float(trade.get("take_profit", 0))

        price = market.get("price")
        atr   = market.get("atr")

        if price is None or atr is None or atr <= 0 or entry <= 0:
            return managed_prev

        # Current floating P&L (points)
        if direction == "BUY":
            float_pts = price - entry
        else:
            float_pts = entry - price

        float_pnl_usd = round(float_pts * 100.0 * lot, 2)  # $100/lot/point for XAU
        float_pct = (float_pts / entry * 100) if entry > 0 else 0

        # Track peak price for reversal detection
        peak_prev = managed_prev.get("peak_price")
        if peak_prev is None:
            peak_price = price
        else:
            if direction == "BUY":
                peak_price = max(peak_prev, price)
            else:
                peak_price = min(peak_prev, price)

        # Current SL/TP (use previously managed values if available, else originals)
        current_sl = managed_prev.get("current_sl", orig_sl) or orig_sl
        current_tp = managed_prev.get("current_tp", orig_tp) or orig_tp

        # ATR multiples for this trade (use ATR at entry if stored, else current)
        atr_entry = managed_prev.get("atr_at_entry", atr)

        # TP1 and TP2 absolute levels
        if direction == "BUY":
            tp1_level = entry + TP1_ATR_MULTIPLE * atr_entry
            tp2_level = entry + TP2_ATR_MULTIPLE * atr_entry
        else:
            tp1_level = entry - TP1_ATR_MULTIPLE * atr_entry
            tp2_level = entry - TP2_ATR_MULTIPLE * atr_entry

        tp1_hit = managed_prev.get("tp1_hit", False)
        tp2_hit = managed_prev.get("tp2_hit", False)
        be_activated = managed_prev.get("be_activated", False)
        be_price = managed_prev.get("be_price")
        trailing_active = managed_prev.get("trailing_active", False)
        trailing_distance = managed_prev.get("trailing_distance")
        adjustments = list(managed_prev.get("adjustments_made", []))

        # ── 1. Break-Even activation ───────────────────────────────────────────
        if not be_activated and float_pts >= BE_ATR_TRIGGER * atr_entry:
            if direction == "BUY":
                new_be_sl = entry + BE_BUFFER_PIPS
                if new_be_sl > current_sl:
                    current_sl = new_be_sl
                    be_activated = True
                    be_price = new_be_sl
                    adjustments.append(f"BE activated @ {new_be_sl:.2f}")
            else:
                new_be_sl = entry - BE_BUFFER_PIPS
                if new_be_sl < current_sl or current_sl == 0:
                    current_sl = new_be_sl
                    be_activated = True
                    be_price = new_be_sl
                    adjustments.append(f"BE activated @ {new_be_sl:.2f}")

        # ── 2. Trailing Stop (institutional: step-based) ───────────────────────
        if float_pts >= TRAIL_ATR_START * atr_entry:
            trail_dist = TRAIL_ATR_DISTANCE * atr

            # Mode adjustments to trailing distance
            if mode == "aggressive":
                trail_dist *= 0.8   # Tighter trailing when aggressive
            elif mode == "conservative":
                trail_dist *= 1.3   # Looser trailing when conservative

            if direction == "BUY":
                new_trail_sl = price - trail_dist
                if new_trail_sl > current_sl:
                    current_sl = round(new_trail_sl, 2)
                    trailing_active = True
                    trailing_distance = trail_dist
                    adjustments.append(f"Trail SL → {current_sl:.2f}")
            else:
                new_trail_sl = price + trail_dist
                if new_trail_sl < current_sl or current_sl == 0:
                    current_sl = round(new_trail_sl, 2)
                    trailing_active = True
                    trailing_distance = trail_dist
                    adjustments.append(f"Trail SL → {current_sl:.2f}")

        # ── 3. Partial TP1 hit tracking ───────────────────────────────────────
        if not tp1_hit:
            if direction == "BUY" and price >= tp1_level:
                tp1_hit = True
                adjustments.append(f"TP1 reached @ {tp1_level:.2f}")
            elif direction == "SELL" and price <= tp1_level:
                tp1_hit = True
                adjustments.append(f"TP1 reached @ {tp1_level:.2f}")

        # ── 4. Partial TP2 hit tracking ───────────────────────────────────────
        if not tp2_hit and tp1_hit:
            if direction == "BUY" and price >= tp2_level:
                tp2_hit = True
                adjustments.append(f"TP2 reached @ {tp2_level:.2f}")
            elif direction == "SELL" and price <= tp2_level:
                tp2_hit = True
                adjustments.append(f"TP2 reached @ {tp2_level:.2f}")

        # ── 5. Dynamic TP adaptation based on trend strength ──────────────────
        trend_strength = market.get("trend_strength", 0.5)
        adaptive_tp_mult = ai_state.get("tp_multiplier", TP2_ATR_MULTIPLE)

        # Strong trend → extend TP; weak trend → contract TP
        if trend_strength >= 0.75 and mode == "aggressive":
            # Extend TP slightly if trend is very strong
            new_tp_mult = min(adaptive_tp_mult * 1.2, 4.0)
            if direction == "BUY":
                new_tp = entry + new_tp_mult * atr_entry
                if new_tp > current_tp and not tp1_hit:
                    current_tp = round(new_tp, 2)
                    adjustments.append(f"TP extended → {current_tp:.2f} (strong trend)")
            else:
                new_tp = entry - new_tp_mult * atr_entry
                if new_tp < current_tp and not tp1_hit:
                    current_tp = round(new_tp, 2)
                    adjustments.append(f"TP extended → {current_tp:.2f} (strong trend)")
        elif trend_strength < 0.35 and mode == "conservative":
            # Contract TP if trend weakening
            new_tp_mult = max(adaptive_tp_mult * 0.8, 1.5)
            if direction == "BUY":
                new_tp = entry + new_tp_mult * atr_entry
                if 0 < new_tp < current_tp:
                    current_tp = round(new_tp, 2)
                    adjustments.append(f"TP contracted → {current_tp:.2f} (weak trend)")
            else:
                new_tp = entry - new_tp_mult * atr_entry
                if new_tp > current_tp > 0:
                    current_tp = round(new_tp, 2)
                    adjustments.append(f"TP contracted → {current_tp:.2f} (weak trend)")

        # ── 6. Exhaustion & Reversal detection ────────────────────────────────
        exhausted, ex_reason = self._detect_exhaustion(trade, market)
        reversal_alert, rev_reason = self._detect_reversal(
            trade, market, {"peak_price": peak_price}
        )

        # Tighten SL on exhaustion detected
        if exhausted and be_activated:
            tighten_mult = 0.5  # Bring SL closer on exhaustion
            if direction == "BUY":
                tight_sl = price - tighten_mult * atr
                if tight_sl > current_sl:
                    current_sl = round(tight_sl, 2)
                    adjustments.append(f"SL tightened on exhaustion → {current_sl:.2f}")
            else:
                tight_sl = price + tighten_mult * atr
                if tight_sl < current_sl or current_sl == 0:
                    current_sl = round(tight_sl, 2)
                    adjustments.append(f"SL tightened on exhaustion → {current_sl:.2f}")

        # ── 7. Exit AI score ──────────────────────────────────────────────────
        exit_score, exit_reasons = self._compute_exit_score(
            trade, market, {"peak_price": peak_price}, ai_state
        )

        # Trim adjustments list — keep last 10 unique entries
        seen = set()
        trimmed = []
        for a in reversed(adjustments):
            key = a.split("@")[0].strip().split("→")[0].strip()
            if key not in seen:
                seen.add(key)
                trimmed.insert(0, a)
        adjustments = trimmed[-10:]

        return {
            "trade_id":          trade_id,
            "direction":         direction,
            "entry_price":       entry,
            "current_price":     price,
            "current_sl":        round(current_sl, 2),
            "original_sl":       round(orig_sl, 2),
            "current_tp":        round(current_tp, 2),
            "original_tp":       round(orig_tp, 2),
            "tp1_level":         round(tp1_level, 2),
            "tp2_level":         round(tp2_level, 2),
            "tp1_hit":           tp1_hit,
            "tp2_hit":           tp2_hit,
            "be_activated":      be_activated,
            "be_price":          round(be_price, 2) if be_price else None,
            "trailing_active":   trailing_active,
            "trailing_distance": round(trailing_distance, 2) if trailing_distance else None,
            "management_mode":   mode,
            "session":           market.get("session", "Off"),
            "float_pnl_usd":     float_pnl_usd,
            "float_pnl_pts":     round(float_pts, 2),
            "float_pnl_pct":     round(float_pct, 4),
            "atr_at_entry":      round(atr_entry, 2),
            "current_atr":       round(atr, 2),
            "trend_strength":    round(trend_strength, 3),
            "exit_score":        exit_score,
            "exit_reasons":      exit_reasons,
            "reversal_alert":    reversal_alert,
            "reversal_reason":   rev_reason,
            "exhaustion_detected": exhausted,
            "exhaustion_reason": ex_reason,
            "peak_price":        round(peak_price, 2),
            "adjustments_made":  adjustments,
            "strategy":          strategy,
            "lot_size":          lot,
            "open_time":         open_time,
            "last_updated":      _now_iso(),
        }

    # ── Main run cycle ────────────────────────────────────────────────────────

    def run(self) -> dict:
        """
        Execute one management cycle. Called every bot cycle after open
        trades are checked for TP/SL. Updates smart_trade_management.json.
        Returns the new state dict.
        """
        try:
            market   = self._load_market()
            ai_state = self._load_ai_state()
            paper    = _read_json(_PAPER_FILE)
            open_trades = paper.get("open_trades", [])

            # Determine overall management mode
            mode = self._get_management_mode(ai_state, market)

            prev_state = self._state
            prev_trades = prev_state.get("active_trades", {})

            new_trades: dict = {}
            updated_open: list = []

            for trade in open_trades:
                tid  = trade.get("id", "")
                prev = prev_trades.get(tid, {})

                # Seed ATR at entry from first managed cycle
                if not prev.get("atr_at_entry") and market.get("atr"):
                    prev["atr_at_entry"] = market["atr"]

                managed = self._manage_trade(trade, market, ai_state, mode, prev)
                new_trades[tid] = managed

                # Apply updated SL/TP back to the trade object for paper_trades.json
                updated_trade = dict(trade)
                if managed["current_sl"] and managed["current_sl"] > 0:
                    updated_trade["stop_loss"]   = managed["current_sl"]
                if managed["current_tp"] and managed["current_tp"] > 0:
                    updated_trade["take_profit"] = managed["current_tp"]
                updated_open.append(updated_trade)

            # Remove trades from managed state that are no longer open
            closed_ids = set(prev_trades.keys()) - {t.get("id") for t in open_trades}
            for cid in closed_ids:
                pass  # Closed trades are naturally dropped from active_trades

            # Update paper_trades.json with new SL/TP values
            if open_trades and updated_open:
                paper["open_trades"] = updated_open
                _write_json_atomic(_PAPER_FILE, paper)

            # Build summary
            be_count       = sum(1 for m in new_trades.values() if m.get("be_activated"))
            trail_count    = sum(1 for m in new_trades.values() if m.get("trailing_active"))
            exit_sig_count = sum(1 for m in new_trades.values() if m.get("exit_score", 0) >= EXIT_SCORE_WARN)
            rev_count      = sum(1 for m in new_trades.values() if m.get("reversal_alert"))
            exh_count      = sum(1 for m in new_trades.values() if m.get("exhaustion_detected"))

            state = {
                "last_run":            _now_iso(),
                "active_trades":       new_trades,
                "trade_count":         len(new_trades),
                "be_active_count":     be_count,
                "trailing_active_count": trail_count,
                "exit_signal_count":   exit_sig_count,
                "reversal_alert_count": rev_count,
                "exhaustion_count":    exh_count,
                "overall_mode":        mode,
                "session":             market.get("session"),
                "market_atr":          market.get("atr"),
                "market_price":        market.get("price"),
                "trend_strength":      market.get("trend_strength"),
                "confidence_score":    ai_state.get("confidence_score"),
                "volatility":          market.get("volatility"),
                "regime":              market.get("regime"),
            }

            self._state = state
            self._save_state(state)

            trades_str = ", ".join(new_trades.keys()) or "none"
            print(
                f"[SmartTM] Managed {len(new_trades)} trade(s) | "
                f"Mode: {mode} | BE: {be_count} | Trail: {trail_count} | "
                f"ExitScore≥60: {exit_sig_count}"
            )
            return state

        except Exception as e:
            import traceback
            print(f"[SmartTM] ERROR: {e}\n{traceback.format_exc()}")
            return self._state

    def get_state(self) -> dict:
        """Return the last persisted management state."""
        return _read_json(_SM_FILE)


# ── Module-level singleton ────────────────────────────────────────────────────

_manager: SmartTradeManager | None = None


def get_manager() -> SmartTradeManager:
    global _manager
    if _manager is None:
        _manager = SmartTradeManager()
    return _manager


def run_cycle() -> dict:
    """Convenience function: run one management cycle and return state."""
    return get_manager().run()
