"""
telegram_alerts.py
──────────────────
Enhanced Telegram alert templates for every trade lifecycle event.

Each function builds a structured, emoji-rich message and sends it via
telegram_bot.send_message(). All functions are safe to call even if
Telegram is not configured — they silently no-op.

Lifecycle alerts:
  high_quality_signal()   — Rich executive signal (score >= 70)
  signal_detected()       — Strategy fired a signal
  validating()            — Running pre-flight safety checks
  validation_failed()     — Trade rejected before being sent
  order_sent()            — Order submitted to MT5
  order_confirmed()       — Broker confirmed order with ticket
  position_open()         — Trade is live and being managed
  sl_moved()              — Stop-loss trailed to new level
  exit_triggered()        — TP or SL hit — position about to close
  trade_closed_tp()       — Trade closed at take-profit
  trade_closed_sl()       — Trade closed at stop-loss
  emergency_close()       — Force-close executed
  execution_error()       — MT5 order failed
  protection_activated()  — Risk / cooldown / safety protection triggered
  monitor_session_start() — First-market-open monitoring started
  monitor_anomaly()       — Anomaly detected during monitoring

Usage:
    from telegram_alerts import high_quality_signal, trade_closed_tp

    high_quality_signal(
        signal="BUY", price=4500.0, score=78, grade="High Quality",
        sl=4482.0, tp=4530.0, rr_ratio=1.67, strategy="trend_following",
        ...
    )
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from telegram_bot import send_message
from config import MT5_TELEGRAM_ALERTS


def _ts() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _send(text: str) -> None:
    """Send only if MT5 Telegram alerts are enabled."""
    if MT5_TELEGRAM_ALERTS:
        send_message(text)


def _mode_tag(mode: str) -> str:
    return "🟢 DEMO LIVE" if mode == "demo_live" else "🔵 SIMULATION"


def _rr_emoji(rr: float) -> str:
    if rr >= 2.5:
        return "🏆"
    if rr >= 2.0:
        return "✅"
    if rr >= 1.5:
        return "🔶"
    return "⚠️"


def _score_bar(score: int, width: int = 10) -> str:
    filled = int(score / 100 * width)
    return f"{'█' * filled}{'░' * (width - filled)}"


def _lot_table(lot_sizes: dict[str, float], risk_amounts: dict[str, float]) -> str:
    """Format a 3-row sizing table for the three risk profiles."""
    rows = []
    icons  = {"conservative": "🛡", "moderate": "⚖️", "aggressive": "🚀"}
    labels = {"conservative": "Conservative", "moderate": "Moderate", "aggressive": "Aggressive"}
    for key in ("conservative", "moderate", "aggressive"):
        lot  = lot_sizes.get(key)
        risk = risk_amounts.get(key)
        icon  = icons.get(key, "")
        label = labels.get(key, key)
        if lot is not None:
            lot_str  = f"{lot:.2f} lots"
            risk_str = f"${risk:,.2f}" if risk is not None else "—"
            rows.append(f"  {icon} {label:<14} {lot_str}  (risk {risk_str})")
    return "\n".join(rows) if rows else "  Sizing unavailable"


# ── HIGH QUALITY SIGNAL — rich executive format ───────────────────────────────

def _tier_label(tier: str) -> str:
    """Emoji + label for confidence tier."""
    return {
        "EXTREME": "⭐⭐ EXTREME",
        "HIGH":    "⭐ HIGH",
        "MEDIUM":  "🔶 MEDIUM",
    }.get(tier, tier)


def _grade_label(grade: str) -> str:
    """Emoji + label for setup grade."""
    return {
        "A+": "🏆 A+  (Elite setup)",
        "A":  "✅ A   (Strong setup)",
        "B":  "🔶 B   (Acceptable)",
    }.get(grade, grade)


def high_quality_signal(
    signal: str,
    price: float,
    score: int,
    grade: str,
    sl: float | None,
    tp: float | None,
    rr_ratio: float,
    strategy: str,
    session: str,
    regime: str,
    volatility: str,
    bullish_1h: bool,
    bullish_15m: bool,
    rsi_5m: float,
    atr: float,
    ema50_1h: float,
    ema200_1h: float,
    lot_sizes: dict[str, float] | None = None,
    risk_amounts: dict[str, float] | None = None,
    danger_level: str = "SAFE",
    warnings: list[str] | None = None,
    score_components: dict | None = None,
    signal_history_stats: dict | None = None,
    mode: str = "simulation",
    # ── New: dynamic risk + operational context ────────────────────────────────
    confidence_tier: str | None = None,
    setup_grade: str | None = None,
    dynamic_lot: dict | None = None,
    session_quality: str | None = None,
    optimizer_active: bool = False,
) -> None:
    """
    Executive-grade signal alert — sent only for score >= 70 setups.

    Format:
      ┌─ Header with direction + score bar
      ├─ Confidence tier + setup grade + dynamic risk sizing
      ├─ Price levels (Entry / SL / TP / R:R)
      ├─ Sizing table (Conservative / Moderate / Aggressive)
      ├─ Market context (Regime, Session, RSI, ATR, Trend)
      ├─ Operational flags (session quality, optimizer)
      ├─ Danger warnings (if any)
      ├─ Top 3 score components
      └─ Signal history summary
    """
    dir_icon   = "🟢" if signal == "BUY" else "🔴"
    score_icon = "⭐" if score >= 70 else "🔶"
    rr_icon    = _rr_emoji(rr_ratio)
    bar        = _score_bar(score)
    trend_1h   = "📈 Bullish" if bullish_1h  else "📉 Bearish"
    trend_15m  = "📈 Bullish" if bullish_15m else "📉 Bearish"

    sl_str  = f"{sl:.2f}" if sl is not None else "—"
    tp_str  = f"{tp:.2f}" if tp is not None else "—"
    sl_dist = round(abs(price - sl), 2) if sl is not None else 0
    tp_dist = round(abs(tp - price), 2) if tp is not None else 0

    # ── Confidence & dynamic risk block ───────────────────────────────────────
    confidence_block = ""
    if confidence_tier:
        tier_str  = _tier_label(confidence_tier)
        grade_str = _grade_label(setup_grade) if setup_grade else grade
        if dynamic_lot:
            dyn_lot  = dynamic_lot.get("lot", "—")
            dyn_risk = dynamic_lot.get("risk_pct", "—")
            dyn_usd  = dynamic_lot.get("risk_amount", "—")
            confidence_block = (
                f"\n── Confidence & Risk ─────────\n"
                f"🎯 Tier:       {tier_str}\n"
                f"📋 Grade:      {grade_str}\n"
                f"📦 Dynamic Lot: {dyn_lot} lots  ({dyn_risk} = ${dyn_usd})\n"
            )
        else:
            confidence_block = (
                f"\n── Confidence & Risk ─────────\n"
                f"🎯 Tier:       {tier_str}\n"
                f"📋 Grade:      {grade_str}\n"
            )

    # ── Operational flags ─────────────────────────────────────────────────────
    ops_lines = []
    if session_quality:
        sq_icon = {"Prime": "🌟", "Normal": "✅", "Off-peak": "⚠️"}.get(session_quality, "📊")
        ops_lines.append(f"  {sq_icon} Session Quality: {session_quality}")
    if optimizer_active:
        ops_lines.append("  ⚙️  Adaptive Params: Active (best_params.json applied)")
    ops_block = ("\n── Operational ───────────────\n" + "\n".join(ops_lines) + "\n") if ops_lines else ""

    # ── Danger block ──────────────────────────────────────────────────────────
    danger_block = ""
    if warnings:
        warn_lines = "\n".join(f"  {w}" for w in warnings[:3])
        danger_block = f"\n⚠️ WARNINGS ({danger_level}):\n{warn_lines}\n"

    # ── Score breakdown (top 3 components) ────────────────────────────────────
    components_block = ""
    if score_components:
        sorted_comps = sorted(
            score_components.items(),
            key=lambda x: x[1]["score"] / max(x[1]["max"], 1),
            reverse=True,
        )[:3]
        comp_lines = []
        for name, comp in sorted_comps:
            pct = comp["score"] / comp["max"] * 100 if comp["max"] > 0 else 0
            mini_bar = _score_bar(int(pct), width=5)
            label = name.replace("_", " ").title()
            comp_lines.append(f"  {mini_bar} {label}: {comp['score']}/{comp['max']}")
        components_block = "\n📊 Top score factors:\n" + "\n".join(comp_lines) + "\n"

    # ── Signal history ─────────────────────────────────────────────────────────
    history_block = ""
    if signal_history_stats:
        wr  = signal_history_stats.get("win_rate", 0)
        tot = signal_history_stats.get("wins", 0) + signal_history_stats.get("losses", 0)
        hq  = signal_history_stats.get("high_quality", {})
        hq_wr  = hq.get("win_rate", 0)
        hq_tot = hq.get("trades", 0)
        rolling = signal_history_stats.get("rolling_20", {})
        roll_str = ""
        if rolling:
            roll_str = (
                f"  Rolling (last 20): WR {rolling.get('win_rate', 0):.1f}%  "
                f"PF {rolling.get('profit_factor', 0):.2f}\n"
            )
        history_block = (
            f"\n📈 Signal History:\n"
            f"  Overall: {tot} trades  •  Win rate {wr:.1f}%\n"
            f"  High quality (≥70): {hq_tot} trades  •  {hq_wr:.1f}% win rate\n"
            f"{roll_str}"
        )

    # ── Sizing block ──────────────────────────────────────────────────────────
    sizing_block = ""
    if lot_sizes:
        sizing_block = (
            f"\n💼 Position Sizing:\n"
            f"{_lot_table(lot_sizes, risk_amounts or {})}\n"
        )

    message = (
        f"{'═' * 30}\n"
        f"{dir_icon} {signal} XAUUSD  •  {_mode_tag(mode)}\n"
        f"{'═' * 30}\n\n"
        f"{score_icon} Quality: {score}/100  [{bar}]  ({grade.replace(' Quality', '')})\n"
        f"{confidence_block}"
        f"\n── Price Levels ──────────────\n"
        f"💰 Entry:      {price:.2f}\n"
        f"🛑 Stop Loss:  {sl_str}  (−{sl_dist:.2f})\n"
        f"🎯 Take Profit: {tp_str}  (+{tp_dist:.2f})\n"
        f"{rr_icon} R:R Ratio:  1 : {rr_ratio:.2f}\n"
        f"{sizing_block}"
        f"── Market Context ────────────\n"
        f"🌐 Regime:     {regime}\n"
        f"🕐 Session:    {session}\n"
        f"⚡ Volatility: {volatility}\n"
        f"📊 1H Trend:   {trend_1h}\n"
        f"📊 15M Trend:  {trend_15m}\n"
        f"📉 RSI (5M):   {rsi_5m:.1f}\n"
        f"⚡ ATR (1H):   {atr:.2f}\n"
        f"📈 EMA50:      {ema50_1h:.2f}\n"
        f"📉 EMA200:     {ema200_1h:.2f}\n"
        f"🧠 Strategy:   {strategy}\n"
        f"{ops_block}"
        f"{danger_block}"
        f"{components_block}"
        f"{history_block}"
        f"⏰ {_ts()}\n"
        f"{'─' * 30}"
    )
    _send(message)


# ── Lifecycle alerts ──────────────────────────────────────────────────────────

def signal_detected(
    signal:      str,
    price:       float,
    score:       float | None = None,
    strategy:    str | None   = None,
    session:     str | None   = None,
    regime:      str | None   = None,
    mode:        str          = "simulation",
    sl_distance: float | None = None,
) -> None:
    """Signal detected — pre-validation."""
    icon          = "🟢" if signal == "BUY" else "🔴"
    score_line    = f"🏅 Score:      {score:.0f}/100\n" if score is not None else ""
    strategy_line = f"🧠 Strategy:  {strategy}\n" if strategy else ""
    regime_line   = f"🌐 Regime:    {regime}\n" if regime else ""
    session_line  = f"🕐 Session:   {session}\n" if session else ""

    profile_line = ""
    try:
        from user_profile import get_personalized_sizing
        sl_dist = sl_distance if sl_distance and sl_distance > 0 else None
        sizing  = get_personalized_sizing(price=price, sl_distance=sl_dist)
        lot_part = (
            f" → {sizing['suggested_lot']:.2f} lots"
            if "suggested_lot" in sizing else ""
        )
        profile_line = (
            f"💼 Tu perfil:  {sizing['risk_icon']} {sizing['risk_label']} "
            f"({sizing['risk_pct']}%  ${sizing['risk_amount']:,.2f} riesgo{lot_part})\n"
        )
    except Exception:
        pass

    _send(
        f"{icon} SIGNAL DETECTED — {signal} XAUUSD\n\n"
        f"🏷 Mode:      {_mode_tag(mode)}\n"
        f"💰 Price:     {price:.2f}\n"
        f"{strategy_line}"
        f"{score_line}"
        f"{regime_line}"
        f"{session_line}"
        f"{profile_line}"
        f"⚙️ Status:    Running safety validation…\n"
        f"⏰ {_ts()}"
    )


def validation_failed(
    signal:   str,
    price:    float,
    reasons:  list[str],
    gates:    dict[str, bool] | None = None,
    mode:     str = "simulation",
) -> None:
    icon       = "🟢" if signal == "BUY" else "🔴"
    reason_txt = "\n".join(f"  ❌ {r}" for r in reasons[:5])
    gates_txt  = ""
    if gates:
        failed = [k for k, v in gates.items() if not v]
        gates_txt = "\n🔍 Failed gates: " + ", ".join(failed) + "\n"

    _send(
        f"🚫 TRADE REJECTED — VALIDATION FAILED\n\n"
        f"🏷 Mode:     {_mode_tag(mode)}\n"
        f"{icon} Signal:   {signal} @ {price:.2f}\n"
        f"\n⛔ Block Reasons:\n{reason_txt}\n"
        f"{gates_txt}"
        f"\n⏰ {_ts()}"
    )


def order_sent(
    signal:   str,
    price:    float,
    sl:       float,
    tp:       float,
    volume:   float,
    strategy: str | None = None,
    mode:     str = "simulation",
) -> None:
    icon = "🟢" if signal == "BUY" else "🔴"
    _send(
        f"📤 ORDER SENT TO MT5\n\n"
        f"🏷 Mode:       {_mode_tag(mode)}\n"
        f"{icon} Signal:    {signal} XAUUSD\n"
        f"💰 Price:      {price:.2f}\n"
        f"🛑 SL:         {sl:.2f}\n"
        f"🎯 TP:         {tp:.2f}\n"
        f"📦 Volume:     {volume} lots\n"
        f"🧠 Strategy:  {strategy or 'auto'}\n"
        f"⌛ Awaiting broker confirmation…\n"
        f"⏰ {_ts()}"
    )


def order_confirmed(
    signal:    str,
    ticket:    int,
    fill_px:   float,
    sl:        float,
    tp:        float,
    volume:    float,
    latency_ms: float = 0.0,
    slippage_pts: float | None = None,
    mode:      str = "simulation",
) -> None:
    icon      = "🟢" if signal == "BUY" else "🔴"
    slip_line = ""
    if slippage_pts is not None:
        slip_icon = "✅" if abs(slippage_pts) <= 2 else "⚠️"
        slip_line = f"{slip_icon} Slippage:   {slippage_pts:+.2f} pts\n"

    _send(
        f"✅ ORDER CONFIRMED — POSITION LIVE\n\n"
        f"🏷 Mode:       {_mode_tag(mode)}\n"
        f"🆔 Ticket:     #{ticket}\n"
        f"{icon} Signal:    {signal} XAUUSD\n"
        f"💰 Fill Price: {fill_px:.2f}\n"
        f"🛑 SL:         {sl:.2f}\n"
        f"🎯 TP:         {tp:.2f}\n"
        f"📦 Volume:     {volume} lots\n"
        f"{slip_line}"
        f"⚡ Latency:   {latency_ms:.0f} ms\n"
        f"📊 Status:    POSITION_OPEN — Monitoring started\n"
        f"⏰ {_ts()}"
    )


def sl_moved(
    ticket:    int,
    signal:    str,
    old_sl:    float,
    new_sl:    float,
    price:     float,
    mode:      str = "simulation",
) -> None:
    moved_pts = round(abs(new_sl - old_sl), 2)
    icon = "🟢" if signal == "BUY" else "🔴"
    _send(
        f"🛡 SL MOVED — TRAILING STOP\n\n"
        f"🏷 Mode:    {_mode_tag(mode)}\n"
        f"🆔 Ticket:  #{ticket}\n"
        f"{icon} Signal: {signal} XAUUSD\n"
        f"💰 Price:   {price:.2f}\n"
        f"📍 Old SL:  {old_sl:.2f}\n"
        f"📍 New SL:  {new_sl:.2f}  (+{moved_pts} pts)\n"
        f"⏰ {_ts()}"
    )


def trade_closed_tp(
    ticket:    int,
    signal:    str,
    entry:     float,
    close_px:  float,
    pnl_usd:   float,
    volume:    float = 0.0,
    strategy:  str | None = None,
    latency_ms: float = 0.0,
    mode:      str = "simulation",
) -> None:
    pts = round(close_px - entry if signal == "BUY" else entry - close_px, 2)
    _send(
        f"🎯 TRADE CLOSED — WIN ✅\n\n"
        f"🏷 Mode:        {_mode_tag(mode)}\n"
        f"🆔 Ticket:      #{ticket}\n"
        f"📌 Direction:   {signal} XAUUSD\n"
        f"💰 Entry:       {entry:.2f}\n"
        f"🏁 Close:       {close_px:.2f}\n"
        f"📦 Volume:      {volume} lots\n"
        f"🧠 Strategy:   {strategy or 'auto'}\n"
        f"🎯 Result:      TP Hit\n"
        f"📈 P&L Points:  +{pts:.2f} pts\n"
        f"🟢 P&L USD:     +${pnl_usd:.2f}\n"
        f"⚡ Latency:     {latency_ms:.0f} ms\n"
        f"⏰ {_ts()}"
    )


def trade_closed_sl(
    ticket:    int,
    signal:    str,
    entry:     float,
    close_px:  float,
    pnl_usd:   float,
    volume:    float = 0.0,
    strategy:  str | None = None,
    latency_ms: float = 0.0,
    mode:      str = "simulation",
) -> None:
    pts = round(close_px - entry if signal == "BUY" else entry - close_px, 2)
    _send(
        f"🛑 TRADE CLOSED — LOSS ❌\n\n"
        f"🏷 Mode:        {_mode_tag(mode)}\n"
        f"🆔 Ticket:      #{ticket}\n"
        f"📌 Direction:   {signal} XAUUSD\n"
        f"💰 Entry:       {entry:.2f}\n"
        f"🏁 Close:       {close_px:.2f}\n"
        f"📦 Volume:      {volume} lots\n"
        f"🧠 Strategy:   {strategy or 'auto'}\n"
        f"🛑 Result:      SL Hit\n"
        f"📉 P&L Points:  {pts:.2f} pts\n"
        f"🔴 P&L USD:     -${abs(pnl_usd):.2f}\n"
        f"⚡ Latency:     {latency_ms:.0f} ms\n"
        f"⏰ {_ts()}"
    )


def emergency_close(
    ticket:  int,
    signal:  str,
    price:   float,
    reason:  str,
    pnl_usd: float = 0.0,
    mode:    str = "simulation",
) -> None:
    _send(
        f"⚡ EMERGENCY CLOSE EXECUTED\n\n"
        f"🏷 Mode:    {_mode_tag(mode)}\n"
        f"🆔 Ticket:  #{ticket}\n"
        f"📌 Signal:  {signal} XAUUSD\n"
        f"💰 Price:   {price:.2f}\n"
        f"⚠️ Reason:  {reason}\n"
        f"{'🟢' if pnl_usd >= 0 else '🔴'} P&L: "
        f"{'+' if pnl_usd >= 0 else ''}{pnl_usd:.2f} USD\n"
        f"⏰ {_ts()}"
    )


def execution_error(
    signal:        str,
    price:         float,
    volume:        float,
    error_message: str,
    retcode:       int | None = None,
    broker_comment: str | None = None,
    latency_ms:    float = 0.0,
    mode:          str = "simulation",
) -> None:
    retcode_line = f"🔢 Retcode:   {retcode}\n" if retcode is not None else ""
    broker_line  = f"💬 Broker:    {broker_comment}\n" if broker_comment else ""

    _send(
        f"💥 EXECUTION ERROR — ORDER FAILED\n\n"
        f"🏷 Mode:     {_mode_tag(mode)}\n"
        f"📌 Signal:   {signal} XAUUSD\n"
        f"💰 Price:    {price:.2f}\n"
        f"📦 Volume:   {volume} lots\n"
        f"❗ Error:    {error_message}\n"
        f"{retcode_line}"
        f"{broker_line}"
        f"⚡ Latency:  {latency_ms:.0f} ms\n"
        f"🔁 Action:   Retrying next cycle\n"
        f"⏰ {_ts()}"
    )


def protection_activated(
    protection_type: str,
    reason:          str,
    details:         str | None = None,
    mode:            str = "simulation",
) -> None:
    icons = {
        "risk":      "🛡",
        "cooldown":  "⏳",
        "safe_mode": "🔒",
        "news":      "📰",
    }
    icon     = icons.get(protection_type, "⚠️")
    type_tag = protection_type.upper().replace("_", " ")
    details_line = f"\n📋 Details:  {details}" if details else ""

    _send(
        f"{icon} {type_tag} PROTECTION ACTIVE — No trade\n\n"
        f"🏷 Mode:    {_mode_tag(mode)}\n"
        f"⚠️ Reason:  {reason}"
        f"{details_line}\n"
        f"⏰ {_ts()}"
    )


def monitor_session_start(
    session:  str,
    price:    float,
    mode:     str = "simulation",
) -> None:
    _send(
        f"🔭 FIRST-MARKET MONITORING ACTIVE\n\n"
        f"🏷 Mode:    {_mode_tag(mode)}\n"
        f"🕐 Session: {session}\n"
        f"💰 Price:   {price:.2f}\n"
        f"📊 All signals and executions being recorded\n"
        f"⏰ {_ts()}"
    )


def monitor_anomaly(description: str, mode: str = "simulation") -> None:
    _send(
        f"⚠️ MONITORING ANOMALY DETECTED\n\n"
        f"🏷 Mode:    {_mode_tag(mode)}\n"
        f"📋 Detail:  {description}\n"
        f"⏰ {_ts()}"
    )


def paper_sim_vs_real(
    signal:          str,
    expected_price:  float,
    actual_price:    float,
    slippage_pts:    float,
    mode:            str = "simulation",
) -> None:
    verdict  = "✅ Match" if abs(slippage_pts) <= 2 else "⚠️ Discrepancy"
    _send(
        f"🔬 PAPER vs REAL COMPARISON\n\n"
        f"🏷 Mode:         {_mode_tag(mode)}\n"
        f"📌 Signal:       {signal} XAUUSD\n"
        f"🎯 Expected:     {expected_price:.2f}\n"
        f"💰 Actual Fill:  {actual_price:.2f}\n"
        f"📐 Slippage:     {slippage_pts:+.2f} pts\n"
        f"📊 Verdict:      {verdict}\n"
        f"⏰ {_ts()}"
    )
