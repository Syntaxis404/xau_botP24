"""
risk_engine.py
──────────────
Professional capital-protection engine for the XAUUSD bot.

Responsibilities
────────────────
  1. Calculate the correct lot size for each trade based on a fixed
     percentage of account risk and the distance to the stop loss.
  2. Track daily drawdown (in dollars and as a % of starting balance).
  3. Track consecutive losing trades (losing streak).
  4. Track how many trades have been opened today.
  5. Decide whether trading should be paused for protection.

All limits are defined in `config.py`:
    RISK_PER_TRADE_PCT, MAX_DAILY_DRAWDOWN_PCT,
    MAX_CONSECUTIVE_LOSSES, MAX_TRADES_PER_DAY

State file
──────────
Daily counters are persisted to `trades/risk_state.json` and automatically
reset at UTC midnight. Format:
    {
        "date":               "2026-05-22",     # UTC date the stats belong to
        "starting_balance":   10000.0,          # Balance at the start of the day
        "daily_pnl":          -120.5,           # Sum of P&L for the day (USD)
        "trades_today":       3,                # Trades opened today
        "consecutive_losses": 2,                # Current losing streak
    }
"""

import json
import os
from datetime import datetime, timezone

from config import (
    RISK_PER_TRADE_PCT,
    MAX_DAILY_DRAWDOWN_PCT,
    MAX_CONSECUTIVE_LOSSES,
    MAX_TRADES_PER_DAY,
    PIP_VALUE_PER_LOT,
    MIN_LOT,
    MAX_LOT,
    LOT_STEP,
    RISK_STATE_FILE,
)


# ──────────────────────────────────────────────────────────────────────────────
# STATE PERSISTENCE (with automatic daily reset at UTC midnight)
# ──────────────────────────────────────────────────────────────────────────────

def _today_utc() -> str:
    """Return today's date in YYYY-MM-DD format (UTC)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _fresh_state(balance: float) -> dict:
    """Return a brand-new risk state for a fresh trading day."""
    return {
        "date":               _today_utc(),
        "starting_balance":   round(balance, 2),
        "daily_pnl":          0.0,
        "trades_today":       0,
        "consecutive_losses": 0,
    }


def load_risk_state(balance: float) -> dict:
    """
    Load the risk state from disk.

    If the file does not exist, or the stored date is not today, a fresh
    state is created (this is how the daily counters reset automatically).
    The consecutive losing streak is preserved across days — it only
    resets on a winning trade.

    Balance sync: if the stored starting_balance differs by more than 2x from
    the live balance, it is updated in place. This handles the transition from
    paper/simulation mode (where $10,000 was used as a placeholder) to real
    MT5 demo mode where the actual account balance (e.g. $10) is now known.

    Args:
        balance: Current account balance (used as starting balance for
                 a brand-new trading day).

    Returns:
        A risk state dict (see module docstring for the shape).
    """
    today = _today_utc()

    if os.path.isfile(RISK_STATE_FILE):
        with open(RISK_STATE_FILE) as f:
            state = json.load(f)
        if state.get("date") == today:
            # Sync starting_balance when live MT5 balance differs significantly
            # from the stored value (e.g. paper $10,000 vs real $10 demo account).
            stored = state.get("starting_balance", 0.0)
            if balance > 0 and stored > 0:
                ratio = max(stored, balance) / min(stored, balance)
                if ratio > 2.0:
                    state["starting_balance"] = round(balance, 2)
                    save_risk_state(state)
            return state
        # New day — reset daily counters but keep the losing streak
        carry_streak = state.get("consecutive_losses", 0)
        state = _fresh_state(balance)
        state["consecutive_losses"] = carry_streak
        return state

    return _fresh_state(balance)


def save_risk_state(state: dict) -> None:
    """Persist the risk state to disk."""
    with open(RISK_STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)


# ──────────────────────────────────────────────────────────────────────────────
# LOT SIZE CALCULATION
# ──────────────────────────────────────────────────────────────────────────────

def calculate_lot_size(balance: float, entry: float, stop_loss: float) -> dict:
    """
    Work out the lot size so that hitting the stop loss costs exactly
    RISK_PER_TRADE_PCT of the account balance.

    Formula (XAUUSD):
        risk_amount   = balance × RISK_PER_TRADE_PCT
        sl_distance   = |entry − stop_loss|          (in dollars per ounce)
        loss_per_lot  = sl_distance × PIP_VALUE_PER_LOT
        raw_lot       = risk_amount / loss_per_lot

    The result is clamped to [MIN_LOT, MAX_LOT] and rounded down to
    the nearest LOT_STEP.

    Args:
        balance:   Current account balance (USD).
        entry:     Planned entry price.
        stop_loss: Planned stop loss price.

    Returns:
        Dict with:
            lot            — final lot size (e.g. 0.05)
            risk_amount    — USD amount being risked
            risk_pct       — risk_amount as a % of balance (string, e.g. "1.00%")
            sl_distance    — entry-to-SL distance in price points
            loss_per_lot   — USD loss if SL hits, per 1 lot
    """
    risk_amount = balance * RISK_PER_TRADE_PCT
    sl_distance = abs(entry - stop_loss)

    if sl_distance <= 0:
        # Cannot size a trade with no SL distance — return the minimum lot
        return {
            "lot":          MIN_LOT,
            "risk_amount":  0.0,
            "risk_pct":     f"{RISK_PER_TRADE_PCT * 100:.2f}%",
            "sl_distance":  0.0,
            "loss_per_lot": 0.0,
        }

    loss_per_lot = sl_distance * PIP_VALUE_PER_LOT
    raw_lot      = risk_amount / loss_per_lot

    # Round DOWN to the nearest lot step so we never exceed our risk budget
    stepped_lot  = (raw_lot // LOT_STEP) * LOT_STEP
    final_lot    = max(MIN_LOT, min(MAX_LOT, round(stepped_lot, 2)))

    return {
        "lot":          final_lot,
        "risk_amount":  round(risk_amount, 2),
        "risk_pct":     f"{RISK_PER_TRADE_PCT * 100:.2f}%",
        "sl_distance":  round(sl_distance, 2),
        "loss_per_lot": round(loss_per_lot, 2),
    }


# ──────────────────────────────────────────────────────────────────────────────
# DYNAMIC RISK ENGINE — confidence-tier position sizing
# ──────────────────────────────────────────────────────────────────────────────

def get_confidence_tier(score: int) -> str:
    """
    Classify a setup score into a confidence tier.

    EXTREME  (≥ 85) — Best setups: all confluence factors aligned.
    HIGH     (≥ 70) — Solid setup: sufficient but not optimal.
    MEDIUM   (< 70) — Weak setup: not worth risking capital.
    """
    try:
        from config import DYNAMIC_RISK_EXTREME_SCORE, DYNAMIC_RISK_HIGH_SCORE
        extreme_thresh = DYNAMIC_RISK_EXTREME_SCORE
        high_thresh    = DYNAMIC_RISK_HIGH_SCORE
    except ImportError:
        extreme_thresh, high_thresh = 85, 70

    if score >= extreme_thresh:
        return "EXTREME"
    if score >= high_thresh:
        return "HIGH"
    return "MEDIUM"


def get_dynamic_risk_pct(
    score: int,
    daily_drawdown_pct: float = 0.0,
    atr_ratio: float = 1.0,
) -> float | None:
    """
    Return the dynamic risk % for a setup, or None when the trade should be skipped.

    Tier decision:
        EXTREME → base risk = DYNAMIC_RISK_EXTREME_PCT  (1.0 %)
        HIGH    → base risk = DYNAMIC_RISK_HIGH_PCT     (0.5 %)
        MEDIUM  → no trade (return None)

    The base risk is then reduced by two optional guards:
        • Daily drawdown guard  — already losing today
        • Volatility guard      — ATR ratio is elevated

    Returns:
        float  — effective risk fraction (e.g. 0.01 = 1 %)
        None   — MEDIUM tier; skip this cycle
    """
    try:
        from config import (
            DYNAMIC_RISK_EXTREME_SCORE, DYNAMIC_RISK_HIGH_SCORE,
            DYNAMIC_RISK_EXTREME_PCT, DYNAMIC_RISK_HIGH_PCT,
            DYNAMIC_RISK_DRAWDOWN_GUARD_PCT, DYNAMIC_RISK_DRAWDOWN_FACTOR,
            DYNAMIC_RISK_HIGH_VOL_ATR_RATIO, DYNAMIC_RISK_HIGH_VOL_FACTOR,
        )
    except ImportError:
        return RISK_PER_TRADE_PCT   # fall back to static risk

    if score >= DYNAMIC_RISK_EXTREME_SCORE:
        base_risk = DYNAMIC_RISK_EXTREME_PCT
    elif score >= DYNAMIC_RISK_HIGH_SCORE:
        base_risk = DYNAMIC_RISK_HIGH_PCT
    else:
        return None   # MEDIUM tier → skip

    if daily_drawdown_pct > DYNAMIC_RISK_DRAWDOWN_GUARD_PCT:
        base_risk *= DYNAMIC_RISK_DRAWDOWN_FACTOR

    if atr_ratio >= DYNAMIC_RISK_HIGH_VOL_ATR_RATIO:
        base_risk *= DYNAMIC_RISK_HIGH_VOL_FACTOR

    return round(base_risk, 4)


def calculate_dynamic_lot_size(
    balance: float,
    entry: float,
    stop_loss: float,
    confidence_score: int,
    daily_drawdown_pct: float = 0.0,
    atr_ratio: float = 1.0,
) -> dict | None:
    """
    Calculate lot size using the dynamic risk tier system.

    Returns None when the confidence score is below the HIGH threshold (MEDIUM tier).
    Otherwise returns the same dict shape as calculate_lot_size() plus:
        confidence_tier   — "EXTREME" | "HIGH"
        dynamic_risk_pct  — the effective risk fraction used

    Args:
        balance:           Current account balance (USD).
        entry:             Planned entry price.
        stop_loss:         Planned stop loss price.
        confidence_score:  Setup score (0-100) from trade_score.py.
        daily_drawdown_pct: Today's drawdown as a fraction (0.02 = 2 %).
        atr_ratio:         Current ATR ratio from regime.py (1.0 = baseline).
    """
    risk_pct = get_dynamic_risk_pct(
        score=confidence_score,
        daily_drawdown_pct=daily_drawdown_pct,
        atr_ratio=atr_ratio,
    )
    if risk_pct is None:
        return None   # MEDIUM tier → skip trade

    tier        = get_confidence_tier(confidence_score)
    sl_distance = abs(entry - stop_loss)

    if sl_distance <= 0:
        return {
            "lot":              MIN_LOT,
            "risk_amount":      0.0,
            "risk_pct":         f"{risk_pct * 100:.2f}%",
            "sl_distance":      0.0,
            "loss_per_lot":     0.0,
            "confidence_tier":  tier,
            "dynamic_risk_pct": risk_pct,
        }

    risk_amount  = balance * risk_pct
    loss_per_lot = sl_distance * PIP_VALUE_PER_LOT
    raw_lot      = risk_amount / loss_per_lot

    stepped_lot  = (raw_lot // LOT_STEP) * LOT_STEP
    final_lot    = max(MIN_LOT, min(MAX_LOT, round(stepped_lot, 2)))

    return {
        "lot":              final_lot,
        "risk_amount":      round(risk_amount, 2),
        "risk_pct":         f"{risk_pct * 100:.2f}%",
        "sl_distance":      round(sl_distance, 2),
        "loss_per_lot":     round(loss_per_lot, 2),
        "confidence_tier":  tier,
        "dynamic_risk_pct": risk_pct,
    }


# ──────────────────────────────────────────────────────────────────────────────
# PROTECTION CHECK — should we be allowed to open a new trade right now?
# ──────────────────────────────────────────────────────────────────────────────

def check_protection(state: dict) -> tuple:
    """
    Decide whether a new trade is allowed based on the current risk state.

    Checks (in order):
      1. Daily drawdown limit (% based, from config)
      2. Consecutive losing streak
      3. Maximum trades per day
      4. Advanced risk checks (safe mode, session, spread, cooldown timer)

    Returns:
        (allowed: bool, reason: str)

        `reason` is a human-readable explanation suitable for Telegram.
        When `allowed` is True, reason is "OK".
    """
    # 1. Daily drawdown limit
    max_loss   = state["starting_balance"] * MAX_DAILY_DRAWDOWN_PCT
    daily_loss = -state["daily_pnl"]   # daily_pnl is negative when losing

    if daily_loss >= max_loss:
        return False, (
            f"Daily drawdown limit reached "
            f"(-${round(daily_loss, 2)} / -${round(max_loss, 2)})"
        )

    # 2. Consecutive losing streak (basic — advanced cooldown is in step 4)
    if state["consecutive_losses"] >= MAX_CONSECUTIVE_LOSSES:
        # Still proceed to step 4 — advanced_risk handles cooldown timer logic.
        # We only block here if the cooldown feature is disabled (cooldown_mins=0).
        try:
            import advanced_risk as _adv
            cfg = _adv.load_risk_config()
            if int(cfg.get("consecutive_loss_cooldown_minutes", 0)) == 0:
                return False, (
                    f"Losing streak protection active "
                    f"({state['consecutive_losses']} consecutive losses)"
                )
        except Exception:
            return False, (
                f"Losing streak protection active "
                f"({state['consecutive_losses']} consecutive losses)"
            )

    # 3. Maximum trades per day
    if state["trades_today"] >= MAX_TRADES_PER_DAY:
        return False, (
            f"Daily trade limit reached "
            f"({state['trades_today']} / {MAX_TRADES_PER_DAY} trades)"
        )

    # 4. Advanced risk checks (safe mode, cooldown timer, spread, session)
    try:
        import advanced_risk as _adv
        adv_allowed, adv_reason = _adv.evaluate(
            daily_pnl=state["daily_pnl"],
            consecutive_losses=state["consecutive_losses"],
            balance=state["starting_balance"],
        )
        if not adv_allowed:
            return False, adv_reason
    except Exception as _adv_err:
        print(f"[RISK] advanced_risk.evaluate error: {_adv_err}")

    return True, "OK"


# ──────────────────────────────────────────────────────────────────────────────
# STATE UPDATES — call these when trades open and close
# ──────────────────────────────────────────────────────────────────────────────

def record_trade_opened(state: dict) -> None:
    """Increment the daily trade counter when a new trade is opened."""
    state["trades_today"] += 1


def record_trade_closed(state: dict, pnl_usd: float) -> None:
    """
    Update risk counters after a trade closes.

    Args:
        state:   Risk state dict (modified in place).
        pnl_usd: Realised profit (positive) or loss (negative), in USD.
    """
    state["daily_pnl"] = round(state["daily_pnl"] + pnl_usd, 2)

    if pnl_usd < 0:
        state["consecutive_losses"] += 1
    else:
        state["consecutive_losses"] = 0   # any win resets the streak


# ──────────────────────────────────────────────────────────────────────────────
# STATUS SUMMARY — used by the Telegram alerts
# ──────────────────────────────────────────────────────────────────────────────

def get_status(state: dict) -> dict:
    """
    Build a human-readable risk status snapshot for Telegram alerts.

    Returns:
        Dict with formatted fields:
            drawdown_usd   — daily P&L in USD (e.g. "-$120.50")
            drawdown_pct   — daily drawdown as a % of balance (e.g. "1.21%")
            max_drawdown   — configured max daily drawdown (e.g. "5.00%")
            trades_today   — "3 / 5"
            losing_streak  — "2 / 3"
            protection     — "🟢 Active — Trading enabled"  or
                             "🔴 Paused — <reason>"
    """
    allowed, reason = check_protection(state)
    starting        = state["starting_balance"] or 1.0
    drawdown_usd    = state["daily_pnl"]
    drawdown_pct    = abs(drawdown_usd) / starting * 100

    return {
        "drawdown_usd":  f"{'-$' if drawdown_usd < 0 else '$'}{abs(drawdown_usd):.2f}",
        "drawdown_pct":  f"{drawdown_pct:.2f}%",
        "max_drawdown":  f"{MAX_DAILY_DRAWDOWN_PCT * 100:.2f}%",
        "trades_today":  f"{state['trades_today']} / {MAX_TRADES_PER_DAY}",
        "losing_streak": f"{state['consecutive_losses']} / {MAX_CONSECUTIVE_LOSSES}",
        "protection":    "🟢 Active — Trading enabled" if allowed else f"🔴 Paused — {reason}",
        "allowed":       allowed,
        "reason":        reason,
    }


def format_block(state: dict, lot_info: dict | None = None) -> str:
    """
    Build a multi-line Telegram block summarising the current risk state.
    Optionally includes the lot size calculation for the trade being opened.
    """
    s = get_status(state)
    lines = [
        "── Risk & Protection ──",
        f"💵 Account Risk:    {f'{RISK_PER_TRADE_PCT * 100:.2f}%'} per trade",
        f"📉 Daily P&L:       {s['drawdown_usd']} ({s['drawdown_pct']} of {s['max_drawdown']} max)",
        f"🔢 Trades Today:    {s['trades_today']}",
        f"🔥 Losing Streak:   {s['losing_streak']}",
        f"🛡 Protection:      {s['protection']}",
    ]
    if lot_info is not None:
        lines.append(
            f"📦 Lot Size:        {lot_info['lot']} "
            f"(risking ${lot_info['risk_amount']})"
        )
    return "\n".join(lines)


# ──────────────────────────────────────────────────────────────────────────────
# QUICK SELF-TEST
# ──────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print("─" * 60)
    print("Risk Engine — Self-Test")
    print("─" * 60)

    state = load_risk_state(balance=10000.0)
    print(f"Starting state: {state}\n")

    lot = calculate_lot_size(balance=10000.0, entry=2350.0, stop_loss=2335.0)
    print(f"Lot calculation (BUY @2350, SL 2335, $15 distance):")
    for k, v in lot.items():
        print(f"  {k:13} = {v}")

    print(f"\n{format_block(state, lot)}")

    print("\nSimulating 3 losing trades...")
    for i in range(3):
        record_trade_opened(state)
        record_trade_closed(state, pnl_usd=-50.0)
    print(format_block(state))

    print("\nSimulating a winning trade (resets streak)...")
    record_trade_opened(state)
    record_trade_closed(state, pnl_usd=120.0)
    print(format_block(state))
