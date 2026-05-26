"""
main.py
───────
XAUUSD signal analysis bot — the main entry point.

Run once per candle close (every 5 minutes via cron/scheduler) to:
  1. Check the trading session
  2. Check the economic news calendar
  3. Download the latest XAUUSD market data
  4. Calculate indicators (EMA50/200, RSI, ATR)
  5. Evaluate the trade signal
  6. Score the setup (0-100 across 10 dimensions)
  7. Run signal safety guard (fake breakout, ranging trap, volatility)
  8. Gate signal: only trade when score >= 70 AND guard is not DANGER
  9. Log to trades/trades_log.csv + trades/signal_history.json
 10. Send rich Telegram alert (only for high-quality trade signals)

Cron example (every 5 minutes):
    */5 * * * * /usr/bin/python3 /path/to/main.py
"""

import csv
import os
import time
from datetime import datetime, timezone

import env_loader  # noqa: F401 — carga .env antes de cualquier import local

# ── Optimizer best-params auto-apply ──────────────────────────────────────────
# This block MUST run before any other local import so that when downstream
# modules do `from config import EMA_FAST`, they pick up the patched values.
# config.py has not been imported yet at this point (env_loader doesn't touch it),
# so modifying it here propagates cleanly to every subsequent `from config import`.
import config as _config
import json as _json

_BEST_FILE   = _config.OPT_BEST_PARAMS_FILE          # trades/best_params.json
_AUTO_APPLY  = _config.OPT_AUTO_APPLY_BEST_PARAMS    # False by default

_APPLIED_PARAMS: dict | None = None  # set below if a patch was applied

if _AUTO_APPLY and os.path.isfile(_BEST_FILE):
    try:
        _bp  = _json.loads(open(_BEST_FILE).read())
        _rec = _bp.get("recommended") or (_bp.get("winners") or {}).get("profit_factor")
        if _rec:
            _p = _rec.get("params", {})
            _PATCH = [
                ("EMA_FAST",      "ema_fast"),
                ("EMA_SLOW",      "ema_slow"),
                ("RSI_OVERSOLD",  "rsi_oversold"),
                ("RSI_OVERBOUGHT","rsi_overbought"),
                ("SL_MULTIPLIER", "sl_mult"),
                ("TP_MULTIPLIER", "tp_mult"),
                ("ATR_PERIOD",    "atr_period"),
            ]
            for attr, key in _PATCH:
                if key in _p:
                    setattr(_config, attr, _p[key])
            _APPLIED_PARAMS = _p
    except Exception as _e:
        print(f"  [Optimizer] ⚠  Could not auto-apply best params: {_e}")

# ── Optimizer best-params status — shown in banner even when auto-apply is off ─
def _print_optimizer_status() -> None:
    if not os.path.isfile(_BEST_FILE):
        print("  [Optimizer] No best_params.json yet — run optimizer.py to generate one")
        return
    try:
        bp  = _json.loads(open(_BEST_FILE).read())
        rec = bp.get("recommended") or (bp.get("winners") or {}).get("profit_factor")
        ran = bp.get("ran_at", "?")
        ev  = bp.get("evaluated", "?")
        tc  = bp.get("total_combinations", "?")
    except Exception:
        print("  [Optimizer] ⚠  Could not read best_params.json")
        return

    print(f"  [Optimizer] best_params.json  (ran {ran}, {ev}/{tc} valid combos)")
    if rec:
        p = rec.get("params", {})
        print(
            f"  [Optimizer] Recommended → "
            f"EMA {p.get('ema_fast')}/{p.get('ema_slow')}  "
            f"RSI {p.get('rsi_oversold')}/{p.get('rsi_overbought')}  "
            f"ATR {p.get('atr_period', 14)}  "
            f"SL/TP {p.get('sl_mult')}/{p.get('tp_mult')}  "
            f"session={p.get('session_filter','london_ny')}"
        )
        print(
            f"  [Optimizer] Metrics → "
            f"PF={rec.get('profit_factor',0):.2f}  "
            f"Sharpe={rec.get('sharpe_ratio',0):.2f}  "
            f"WinRate={rec.get('win_rate',0):.1f}%  "
            f"MaxDD={rec.get('max_drawdown_pct',0):.1f}%"
        )
    if _APPLIED_PARAMS:
        print("  [Optimizer] ✅ Auto-apply ON — these params are active this cycle")
    else:
        print("  [Optimizer] ℹ  Auto-apply OFF (set OPT_AUTO_APPLY_BEST_PARAMS=True to enable)")


from config import (
    TRADES_LOG_FILE, LOG_HEADERS,
    EMA_FAST, EMA_SLOW,
    RSI_OVERSOLD, RSI_OVERBOUGHT,
    SL_MULTIPLIER, TP_MULTIPLIER,
    SCORE_HIGH_THRESHOLD,
)
from indicators import current_rsi, current_ema, current_atr
from market_data import fetch_live_data, get_data_source_status
from news_filter import check_news_filter
from risk_management import get_session, compute_sl_tp
from telegram_bot import send_message
from regime import detect_regime, emoji_for
from debug_log import build_snapshot, log_snapshot, build_telegram_debug_block
from trade_score import score_trade_setup, score_telegram_line, score_bar
from execution_control import evaluate_execution, exec_telegram_line
from strategies import StrategyContext
import strategy_manager
import cooldown_manager

# ── New modules ───────────────────────────────────────────────────────────────
from signal_guard import check_signal_safety
from signal_history import save_signal, get_stats as get_signal_stats
from user_profile import (
    compute_suggested_lot, load_profile, RISK_PRESETS,
    get_personalized_sizing,
)
from telegram_alerts import high_quality_signal
from risk_engine import get_confidence_tier, calculate_dynamic_lot_size


# ── Score gate — minimum score for a real signal ──────────────────────────────
MIN_SIGNAL_SCORE = SCORE_HIGH_THRESHOLD   # 70 by default (config.py)


# ── Logging helpers ───────────────────────────────────────────────────────────

def _sep(char: str = "─", width: int = 58) -> str:
    return char * width


def _section(label: str) -> None:
    print(f"\n[{label}]")


def _banner(timestamp: str) -> None:
    print(_sep("═"))
    print(f"  XAUUSD Signal Bot  —  {timestamp}")
    print(_sep("═"))


def _print_source_status(status: dict) -> None:
    td = status["twelvedata"]
    av = status["alphavantage"]

    td_icon = "✅" if td["configured"] else "❌"
    av_icon = "✅" if av["configured"] else "⏭ "

    print(f"  TwelveData   {td_icon}  (key: {td['key_hint']})")
    print(f"  AlphaVantage {av_icon}  (key: {av['key_hint']})")

    if not status["any_live"]:
        print("  ⚠️  WARNING: No live data source configured — bot will use stale cache only")
        print("     Add TWELVEDATA_API_KEY to Replit Secrets (free at twelvedata.com/register)")


def _print_timeframe_row(label: str, df, source: str) -> None:
    if df.empty:
        print(f"  {label:<6}  ❌  No data — all sources failed")
        return
    latest = df.index[-1].strftime("%Y-%m-%d %H:%M UTC") if hasattr(df.index[-1], "strftime") else str(df.index[-1])
    src_tag = f"[{source}]" if source else ""
    print(f"  {label:<6}  ✅  {len(df):>4} candles  latest: {latest}  {src_tag}")


# ── Trade log helpers ─────────────────────────────────────────────────────────

def save_to_csv(row: dict) -> None:
    file_exists = os.path.isfile(TRADES_LOG_FILE)
    with open(TRADES_LOG_FILE, "a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=LOG_HEADERS)
        if not file_exists:
            writer.writeheader()
        writer.writerow(row)


def get_statistics() -> tuple:
    if not os.path.isfile(TRADES_LOG_FILE):
        return 0, 0, 0, 0

    buy = sell = no_trade = 0
    with open(TRADES_LOG_FILE, newline="") as f:
        for row in csv.DictReader(f):
            sig = row.get("signal", "")
            if sig == "BUY":
                buy += 1
            elif sig == "SELL":
                sell += 1
            else:
                no_trade += 1

    return buy + sell + no_trade, buy, sell, no_trade


# ── Sizing helpers ─────────────────────────────────────────────────────────────

def _compute_all_sizings(capital: float, sl_distance: float) -> tuple[dict, dict]:
    """
    Return lot sizes and risk amounts for all three profiles.

    Returns:
        (lot_sizes, risk_amounts)
        Both are dicts keyed by "conservative" | "moderate" | "aggressive"
    """
    lot_sizes:    dict[str, float] = {}
    risk_amounts: dict[str, float] = {}
    for name, preset in RISK_PRESETS.items():
        lot = compute_suggested_lot(
            capital=capital,
            risk_pct=preset["risk_pct"],
            sl_distance=sl_distance,
        )
        lot_sizes[name]    = lot
        risk_amounts[name] = round(capital * preset["risk_pct"] / 100.0, 2)
    return lot_sizes, risk_amounts


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    cycle_start = time.monotonic()
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    _banner(timestamp)

    # ── Optimizer status ──────────────────────────────────────────────────────
    _section("OPTIMIZER")
    _print_optimizer_status()

    # ── Data source status ────────────────────────────────────────────────────
    _section("DATA SOURCES")
    src_status = get_data_source_status()
    _print_source_status(src_status)

    # ── 1. Session check ──────────────────────────────────────────────────────
    _section("SESSION")
    session_label, session_active = get_session()
    session_icon = "🟢 Active" if session_active else "🔴 Inactive"
    print(f"  {session_label}  {session_icon}")

    if not session_active:
        print("  Skipping — no signals analysed outside London / New York sessions.")
        send_message(
            "🌙 Market session inactive\n\n"
            "No signals are analysed outside London and New York sessions."
        )
        elapsed = time.monotonic() - cycle_start
        print(f"\n{_sep()}")
        print(f"  Cycle completed in {elapsed:.1f}s — exited early (session inactive)")
        print(_sep())
        return

    # ── 2. News filter ────────────────────────────────────────────────────────
    _section("NEWS FILTER")
    try:
        news_blocked, news_event, minutes_away = check_news_filter()
    except Exception as _news_exc:
        print(f"  ⚠️  Calendar unavailable ({_news_exc}) — continuing without news filter")
        news_blocked, news_event, minutes_away = False, None, None

    if news_blocked:
        print(f"  🚫 HIGH-IMPACT EVENT DETECTED — trading paused")
        print(f"     Event:    {news_event}")
        print(f"     Distance: ~{minutes_away} min")
        msg = (
            f"🚫 High impact USD news detected — Trading paused\n\n"
            f"📰 Event:    {news_event}\n"
            f"⏱ Distance: ~{minutes_away} min\n"
            f"🕐 Session:  {session_label}\n"
            f"⏰ Time:     {timestamp}\n\n"
            f"Trading will resume after the news window passes."
        )
        send_message(msg)
        elapsed = time.monotonic() - cycle_start
        print(f"\n{_sep()}")
        print(f"  Cycle completed in {elapsed:.1f}s — exited early (news block)")
        print(_sep())
        return

    print("  ✅ No high-impact events nearby — proceeding with analysis")

    # ── 3. Fetch market data ──────────────────────────────────────────────────
    _section("MARKET DATA")
    print("  Fetching XAUUSD data (TwelveData → AlphaVantage → cache)...")
    fetch_start = time.monotonic()

    try:
        data_1h, data_15m, data_5m, data_1m = fetch_live_data()
    except Exception as _fetch_exc:
        print(f"  ❌ Fatal fetch error: {_fetch_exc}")
        elapsed = time.monotonic() - cycle_start
        print(f"\n{_sep()}")
        print(f"  Cycle completed in {elapsed:.1f}s — exited early (fetch error)")
        print(_sep())
        return

    fetch_elapsed = time.monotonic() - fetch_start
    from market_data import get_data_source_status as _gds
    src_map = _gds()["last_source"]

    _print_timeframe_row("1H",  data_1h,  src_map.get("1h",  ""))
    _print_timeframe_row("15M", data_15m, src_map.get("15m", ""))
    _print_timeframe_row("5M",  data_5m,  src_map.get("5m",  ""))
    _print_timeframe_row("1M",  data_1m,  src_map.get("1m",  ""))
    print(f"  Fetch time: {fetch_elapsed:.1f}s")

    if data_1h.empty or data_15m.empty or data_5m.empty or data_1m.empty:
        print("  ❌ One or more timeframes returned no data — skipping cycle")
        elapsed = time.monotonic() - cycle_start
        print(f"\n{_sep()}")
        print(f"  Cycle completed in {elapsed:.1f}s — exited early (missing data)")
        print(_sep())
        return

    # ── Current price ──────────────────────────────────────────────────────────
    price    = round(data_5m["Close"].iloc[-1], 2)
    live_src = src_map.get("5m", "unknown")
    _section("PRICE")
    print(f"  XAUUSD  ${price:,.2f}   (source: {live_src})")

    # ── 4. Indicators ─────────────────────────────────────────────────────────
    ema50_1h   = current_ema(data_1h["Close"],  EMA_FAST)
    ema200_1h  = current_ema(data_1h["Close"],  EMA_SLOW)
    atr        = current_atr(data_1h)

    ema50_15m  = current_ema(data_15m["Close"], EMA_FAST)
    ema200_15m = current_ema(data_15m["Close"], EMA_SLOW)

    rsi_5m = current_rsi(data_5m["Close"])

    bullish_1h  = ema50_1h  > ema200_1h
    bullish_15m = ema50_15m > ema200_15m

    trend_1h  = "Bullish 📈" if bullish_1h  else "Bearish 📉"
    trend_15m = "Bullish 📈" if bullish_15m else "Bearish 📉"

    regime = detect_regime(data_1h)

    _section("TIMEFRAME ANALYSIS")
    print(f"  1H   Trend: {trend_1h:<14}  EMA{EMA_FAST}: {ema50_1h:.2f}   EMA{EMA_SLOW}: {ema200_1h:.2f}")
    print(f"  15M  Trend: {trend_15m:<14}  EMA{EMA_FAST}: {ema50_15m:.2f}   EMA{EMA_SLOW}: {ema200_15m:.2f}")
    print(f"  5M   RSI: {rsi_5m:.1f}{'  ⬆ Overbought' if rsi_5m > RSI_OVERBOUGHT else '  ⬇ Oversold' if rsi_5m < RSI_OVERSOLD else '  — Neutral'}   ATR: {atr:.2f}")

    _section("REGIME")
    print(f"  {regime['label']}   strength: {regime['trend_strength']}%   ATR ratio: {regime['atr_ratio']}")

    # ── 5. Strategy + signal ──────────────────────────────────────────────────
    strategy_state = strategy_manager.load_state()
    selection = strategy_manager.select_strategy(
        strategy_state,
        regime=regime.get("regime",     "Unknown"),
        volatility=regime.get("volatility", "Unknown"),
    )

    _section("STRATEGY")
    strat_name = selection["display_name"] or "⚠️ none"
    print(f"  {strat_name}  —  {selection['reason']}")

    if selection["strategy"] is None:
        raw_signal = "NO TRADE"
    else:
        ctx = StrategyContext(
            price=price, rsi_5m=rsi_5m,
            bullish_1h=bullish_1h, bullish_15m=bullish_15m,
            atr=atr,
            regime=regime.get("regime",     "Unknown"),
            volatility=regime.get("volatility", "Unknown"),
            data_1h=data_1h,
        )
        raw_signal = selection["strategy"].evaluate(ctx)

    strategy_manager.save_state(strategy_state)
    cooldown_state = cooldown_manager.load_state()

    # ── 5a-pre. Enhanced cooldown checks ─────────────────────────────────────
    _atr_ratio_f = float(regime.get("atr_ratio", 1.0))
    _hour_utc    = datetime.now(timezone.utc).hour
    cooldown_manager.check_ranging_cooldown(
        cooldown_state,
        regime=regime.get("regime", "Unknown"),
        atr_ratio=_atr_ratio_f,
    )
    cooldown_manager.check_dead_session_cooldown(cooldown_state, hour_utc=_hour_utc)
    cooldown_manager.save_state(cooldown_state)

    # ── SL / TP ────────────────────────────────────────────────────────────────
    if raw_signal in ("BUY", "SELL"):
        stop_loss, take_profit = compute_sl_tp(raw_signal, price, atr)
    else:
        stop_loss   = None
        take_profit = None

    # ── R:R and SL distance ────────────────────────────────────────────────────
    if isinstance(stop_loss, float) and isinstance(take_profit, float):
        sl_distance = round(abs(price - stop_loss), 2)
        tp_distance = round(abs(take_profit - price), 2)
        rr_ratio    = round(tp_distance / sl_distance, 2) if sl_distance > 0 else round(TP_MULTIPLIER / SL_MULTIPLIER, 2)
    else:
        sl_distance = round(atr * SL_MULTIPLIER, 2)
        tp_distance = round(atr * TP_MULTIPLIER, 2)
        rr_ratio    = round(TP_MULTIPLIER / SL_MULTIPLIER, 2)

    _section("SIGNAL")
    if raw_signal == "BUY":
        print(f"  🟢 BUY  →  Entry: {price:,.2f}   SL: {stop_loss}   TP: {take_profit}   R:R 1:{rr_ratio}")
    elif raw_signal == "SELL":
        print(f"  🔴 SELL →  Entry: {price:,.2f}   SL: {stop_loss}   TP: {take_profit}   R:R 1:{rr_ratio}")
    else:
        print(f"  ⏸  NO TRADE  (conditions not met)")

    # ── 5a. Advanced setup scoring (10 dimensions) ────────────────────────────
    setup_score = score_trade_setup(
        signal=raw_signal,
        bullish_1h=bullish_1h, bullish_15m=bullish_15m,
        rsi_5m=rsi_5m,
        regime=regime.get("regime", "Unknown"),
        volatility=regime.get("volatility", "Unknown"),
        trend_strength=float(regime.get("trend_strength", 0.0)),
        consistency=float(regime.get("consistency", 0.0)),
        atr_ratio=float(regime.get("atr_ratio", 1.0)),
        session_label=session_label, session_active=True,
        news_blocked=False, minutes_to_news=minutes_away,
        risk_allowed=None,
        # New: pass price + data for breakout + volume scoring
        price=price,
        atr=atr,
        data_5m=data_5m,
        data_1h=data_1h,
    )

    # ── 5b. Signal safety guard ────────────────────────────────────────────────
    guard = check_signal_safety(
        signal=raw_signal,
        price=price,
        rsi_5m=rsi_5m,
        atr=atr,
        atr_ratio=float(regime.get("atr_ratio", 1.0)),
        volatility=regime.get("volatility", "Unknown"),
        regime=regime.get("regime", "Unknown"),
        data_5m=data_5m,
        data_1h=data_1h,
    )

    # ── 5c. Score gate: only accept signals with score >= MIN_SIGNAL_SCORE ────
    signal_filtered = False
    filter_reason   = ""

    if raw_signal in ("BUY", "SELL"):
        if setup_score["score"] < MIN_SIGNAL_SCORE:
            signal_filtered = True
            filter_reason = (
                f"Score {setup_score['score']}/100 below minimum {MIN_SIGNAL_SCORE} "
                f"({setup_score['grade']})"
            )
        elif guard["danger_level"] == "DANGER":
            signal_filtered = True
            filter_reason = f"Signal guard blocked: {guard['summary']}"

    # Final signal after all gates
    signal = raw_signal if not signal_filtered else "NO TRADE"

    # ── 5d. Execution evaluation ───────────────────────────────────────────────
    exec_eval = evaluate_execution(
        signal=signal,
        score=setup_score["score"],
        grade=setup_score["grade"],
        volatility=regime.get("volatility", "Normal"),
        regime=regime.get("regime",     "Unknown"),
        consecutive_losses=0,
    )

    # ── 5e. Confidence tier + dynamic risk ────────────────────────────────────
    confidence_tier = get_confidence_tier(setup_score["score"])
    _setup_grade = (
        "A+" if setup_score["score"] >= 85
        else "A"  if setup_score["score"] >= 75
        else "B"
    )
    _session_quality = (
        "Prime"    if 13 <= _hour_utc <= 17
        else "Normal"  if (8 <= _hour_utc <= 22)
        else "Off-peak"
    )
    _optimizer_active = bool(_APPLIED_PARAMS)
    _dynamic_lot: dict | None = None
    if signal in ("BUY", "SELL") and isinstance(stop_loss, float):
        try:
            from risk_engine import load_risk_state as _load_rs
            _rs = _load_rs(capital)
            _daily_dd_pct = abs(float(_rs.get("daily_pnl", 0.0))) / max(float(_rs.get("starting_balance", capital)), 1)
            _dynamic_lot = calculate_dynamic_lot_size(
                balance=capital,
                entry=price,
                stop_loss=stop_loss,
                confidence_score=setup_score["score"],
                daily_drawdown_pct=_daily_dd_pct,
                atr_ratio=_atr_ratio_f,
            )
        except Exception as _dr_err:
            print(f"  [DynamicRisk] error: {_dr_err}")

    # ── 5f. Duplicate signal guard ────────────────────────────────────────────
    _is_duplicate = False
    if signal in ("BUY", "SELL") and not signal_filtered:
        _is_duplicate = cooldown_manager.check_duplicate_signal(cooldown_state, signal)
        if _is_duplicate:
            print(f"  ⏭  Duplicate {signal} signal suppressed — same direction sent recently")
            signal_filtered = True
            filter_reason   = f"Duplicate {signal} signal within {15} min window"
        cooldown_manager.save_state(cooldown_state)

    # ── Confidence & scoring console output ────────────────────────────────────
    _section("CONFIDENCE & SCORING")
    bar_str = score_bar(setup_score["score"])
    print(f"  Quality:  {setup_score['score']:>3}/100  {bar_str}  Grade: {setup_score['grade']}")
    print(f"  Guard:    {guard['danger_level']}  —  {guard['summary']}")
    if guard["warnings"]:
        for w in guard["warnings"]:
            print(f"    ⚠️  {w}")
    priority_icon = "✅" if exec_eval["approved"] else "🚫"
    print(f"  Execution: {exec_eval['priority']} Priority  {priority_icon} "
          f"{'Approved' if exec_eval['approved'] else 'Blocked'}"
          + (f"  — {exec_eval['reason']}" if not exec_eval["approved"] else ""))
    if signal_filtered:
        print(f"  ⛔ Signal FILTERED: {filter_reason}")
        print(f"     (Raw signal was {raw_signal})")
    elif signal != "NO TRADE":
        print(f"  ✅ Signal PASSED all gates — {signal} approved")

    # ── Position sizing for all three profiles ─────────────────────────────────
    profile    = load_profile()
    capital    = float(profile.get("capital", 10_000.0))
    lot_sizes, risk_amounts = _compute_all_sizings(capital, sl_distance)

    _section("POSITION SIZING")
    current_profile = profile.get("risk_profile", "moderate")
    for name, preset in RISK_PRESETS.items():
        lot  = lot_sizes[name]
        risk = risk_amounts[name]
        tag  = " ← current" if name == current_profile else ""
        print(f"  {preset['icon']} {preset['label']:<15} {lot:.2f} lots  (risk ${risk:,.2f}){tag}")

    # ── 6. Debug snapshot + CSV log ───────────────────────────────────────────
    indicators_snap = {
        "price":             price,
        "rsi_5m":            rsi_5m,
        "ema50_1h":          ema50_1h,
        "ema200_1h":         ema200_1h,
        "ema50_15m":         ema50_15m,
        "ema200_15m":        ema200_15m,
        "atr":               atr,
        "trend_1h_bullish":  bullish_1h,
        "trend_15m_bullish": bullish_15m,
        "rsi_oversold":      rsi_5m < RSI_OVERSOLD,
        "rsi_overbought":    rsi_5m > RSI_OVERBOUGHT,
    }
    action = (
        "TRADE_OPENED"    if signal in ("BUY", "SELL") and not signal_filtered
        else "FILTERED"   if signal_filtered
        else "SKIPPED_NO_SIGNAL"
    )
    debug_snap = build_snapshot(
        cycle="signal",
        signal=signal,
        action=action,
        indicators=indicators_snap,
        session={"label": session_label, "active": True},
        news={"blocked": False, "event": None, "minutes_away": None},
        risk={"allowed": None, "reason": None},
        regime=regime,
        stop_loss=stop_loss if isinstance(stop_loss, float) else None,
        take_profit=take_profit if isinstance(take_profit, float) else None,
        timestamp=timestamp,
        score=setup_score,
    )
    log_snapshot(debug_snap)

    save_to_csv({
        "timestamp":   timestamp,
        "signal":      raw_signal,   # log the raw signal, not the filtered one
        "entry_price": price,
        "rsi_5m":      rsi_5m,
        "ema50_1h":    ema50_1h,
        "ema200_1h":   ema200_1h,
        "atr":         atr,
        "stop_loss":   stop_loss if isinstance(stop_loss, float) else "-",
        "take_profit": take_profit if isinstance(take_profit, float) else "-",
        "session":     session_label,
        "trend_1h":    trend_1h,
        "trend_15m":   trend_15m,
    })

    # ── 6a. Signal history ─────────────────────────────────────────────────────
    strategy_key = selection.get("key") or selection.get("display_name") or "unknown"
    history_outcome = (
        "pending"  if signal in ("BUY", "SELL")
        else "filtered" if signal_filtered
        else "pending"
    )
    try:
        save_signal(
            signal=raw_signal,
            price=price,
            score=setup_score["score"],
            grade=setup_score["grade"],
            strategy=strategy_key,
            sl=stop_loss if isinstance(stop_loss, float) else None,
            tp=take_profit if isinstance(take_profit, float) else None,
            sl_distance=sl_distance,
            tp_distance=tp_distance,
            rr_ratio=rr_ratio,
            regime=regime.get("regime", "Unknown"),
            session=session_label,
            volatility=regime.get("volatility", "Unknown"),
            danger_level=guard["danger_level"],
            warnings=guard["warnings"],
            lot_sizes=lot_sizes,
            outcome=history_outcome,
            confidence_tier=confidence_tier,
            setup_grade=_setup_grade,
            session_quality=_session_quality,
        )
    except Exception as _hist_err:
        print(f"  [signal_history] save error: {_hist_err}")

    total, buy_count, sell_count, no_trade_count = get_statistics()

    # ── 7. Telegram message ───────────────────────────────────────────────────
    _section("TELEGRAM")

    if signal in ("BUY", "SELL") and not signal_filtered:
        # ── HIGH QUALITY SIGNAL — full executive format ────────────────────
        try:
            hist_stats = get_signal_stats()
        except Exception:
            hist_stats = None

        high_quality_signal(
            signal=signal,
            price=price,
            score=setup_score["score"],
            grade=setup_score["grade"],
            sl=stop_loss if isinstance(stop_loss, float) else None,
            tp=take_profit if isinstance(take_profit, float) else None,
            rr_ratio=rr_ratio,
            strategy=selection.get("display_name") or strategy_key,
            session=session_label,
            regime=regime.get("label", regime.get("regime", "Unknown")),
            volatility=regime.get("volatility", "Unknown"),
            bullish_1h=bullish_1h,
            bullish_15m=bullish_15m,
            rsi_5m=rsi_5m,
            atr=atr,
            ema50_1h=ema50_1h,
            ema200_1h=ema200_1h,
            lot_sizes=lot_sizes,
            risk_amounts=risk_amounts,
            danger_level=guard["danger_level"],
            warnings=guard["warnings"],
            score_components=setup_score.get("components"),
            signal_history_stats=hist_stats,
            confidence_tier=confidence_tier,
            setup_grade=_setup_grade,
            dynamic_lot=_dynamic_lot,
            session_quality=_session_quality,
            optimizer_active=_optimizer_active,
        )
        print("  ✅ High-quality signal sent to Telegram")

    elif signal_filtered:
        # ── FILTERED SIGNAL — brief note, not the full alert ──────────────
        dir_icon = "🟢" if raw_signal == "BUY" else "🔴"
        print(f"  ⛔ Signal filtered — score {setup_score['score']}/100 or guard blocked")
        # Only send the filter notification if there's something interesting
        # (e.g. score was close to the threshold)
        if setup_score["score"] >= MIN_SIGNAL_SCORE - 10:
            send_message(
                f"⚠️ Signal filtered — {raw_signal} XAUUSD\n\n"
                f"{dir_icon} Direction: {raw_signal}\n"
                f"🏅 Score:    {setup_score['score']}/100 (need {MIN_SIGNAL_SCORE})\n"
                f"🌐 Regime:   {regime.get('label', 'Unknown')}\n"
                f"⚠️ Reason:   {filter_reason}\n"
                f"⏰ {timestamp}"
            )
            print("  📤 Near-miss filter notification sent")

    else:
        # ── NO TRADE — suppress Telegram (no noise for skipped cycles) ────
        print("  ⏸ No trade signal this cycle — Telegram suppressed")
        # Debug summary still printed to console
        debug_block = build_telegram_debug_block(debug_snap)
        if debug_block:
            print(f"\n{debug_block}")

    # ── Summary ───────────────────────────────────────────────────────────────
    elapsed = time.monotonic() - cycle_start
    final_signal_tag = (
        f"{signal}"          if signal in ("BUY", "SELL")
        else f"FILTERED ({raw_signal})" if signal_filtered
        else "NO TRADE"
    )
    print(f"\n{_sep()}")
    print(
        f"  Cycle complete in {elapsed:.1f}s"
        f"  —  Signal: {final_signal_tag}"
        f"  —  Score: {setup_score['score']}/100"
        f"  —  Guard: {guard['danger_level']}"
    )
    print(_sep())


if __name__ == "__main__":
    main()
