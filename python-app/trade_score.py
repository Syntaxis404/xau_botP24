"""
trade_score.py
──────────────
Trade setup quality scorer for the XAUUSD bot.

Every potential trade (or signal evaluation cycle) is rated from 0 to 100
across ten dimensions. The final score classifies the setup as:

  High Quality   (70-100) — all or most conditions strongly aligned
  Medium Quality (40-69)  — partial alignment, some friction
  Low Quality    (0-39)   — major conditions missing or conflicted

Weights (must sum to 100):
  Multi-timeframe confirmation   18 pts
  RSI conditions                 18 pts
  Trend strength                 13 pts
  Market regime alignment        13 pts
  Session quality                 8 pts
  Volatility / ATR behaviour      8 pts
  Breakout strength               7 pts  ← new
  News conditions                 5 pts
  Risk engine status              5 pts
  Volume confirmation             5 pts  ← new

Usage:
    from trade_score import score_trade_setup, score_telegram_line

    result = score_trade_setup(signal="BUY", bullish_1h=True, ...)
    print(score_telegram_line(result))   # ⭐ Setup Quality: 78/100 (High)

Run directly for a quick manual test:
    python trade_score.py
"""

from config import RSI_OVERSOLD, RSI_OVERBOUGHT, SCORE_HIGH_THRESHOLD, SCORE_MEDIUM_THRESHOLD


# ── Grade labels ───────────────────────────────────────────────────────────────

GRADE_HIGH   = "High Quality"
GRADE_MEDIUM = "Medium Quality"
GRADE_LOW    = "Low Quality"


def _classify(score: int) -> str:
    if score >= SCORE_HIGH_THRESHOLD:
        return GRADE_HIGH
    if score >= SCORE_MEDIUM_THRESHOLD:
        return GRADE_MEDIUM
    return GRADE_LOW


def _short_label(grade: str) -> str:
    return grade.replace(" Quality", "")


# ── Individual component scorers ───────────────────────────────────────────────

def _score_mtf(signal: str, bullish_1h: bool, bullish_15m: bool) -> dict:
    """Multi-timeframe confirmation (max 18 pts)."""
    if signal == "BUY":
        pts = (9 if bullish_1h else 0) + (9 if bullish_15m else 0)
        detail = (
            f"{'✓' if bullish_1h else '✗'} 1H Bullish  "
            f"{'✓' if bullish_15m else '✗'} 15M Bullish"
        )
    elif signal == "SELL":
        pts = (9 if not bullish_1h else 0) + (9 if not bullish_15m else 0)
        detail = (
            f"{'✓' if not bullish_1h else '✗'} 1H Bearish  "
            f"{'✓' if not bullish_15m else '✗'} 15M Bearish"
        )
    else:
        agree  = bullish_1h == bullish_15m
        pts    = 9 if agree else 0
        detail = "Timeframes aligned (but no RSI trigger)" if agree else "Mixed timeframe signals"

    return {"score": pts, "max": 18, "detail": detail}


def _score_rsi(signal: str, rsi: float) -> dict:
    """
    RSI conditions (max 18 pts).

    Depth bonus: every point deeper earns 2 extra pts, capped at 18 total.
    """
    if signal == "BUY":
        if rsi < RSI_OVERSOLD:
            depth = RSI_OVERSOLD - rsi
            pts   = min(18, 9 + int(depth * 2))
            detail = f"RSI {rsi:.1f} — {depth:.1f} below oversold ({RSI_OVERSOLD})"
        else:
            pts    = 0
            detail = f"RSI {rsi:.1f} — not oversold (need < {RSI_OVERSOLD})"
    elif signal == "SELL":
        if rsi > RSI_OVERBOUGHT:
            depth = rsi - RSI_OVERBOUGHT
            pts   = min(18, 9 + int(depth * 2))
            detail = f"RSI {rsi:.1f} — {depth:.1f} above overbought ({RSI_OVERBOUGHT})"
        else:
            pts    = 0
            detail = f"RSI {rsi:.1f} — not overbought (need > {RSI_OVERBOUGHT})"
    else:
        pts    = 5
        detail = f"RSI {rsi:.1f} — neutral (no active signal direction)"

    return {"score": pts, "max": 18, "detail": detail}


def _score_trend_strength(trend_strength: float, consistency: float) -> dict:
    """Trend strength (max 13 pts)."""
    if trend_strength >= 1.5 and consistency >= 80:
        pts    = 13
        detail = f"Strong trend: {trend_strength:.2f}% spread, {consistency:.0f}% consistent"
    elif trend_strength >= 1.0 and consistency >= 70:
        pts    = 10
        detail = f"Solid trend: {trend_strength:.2f}% spread, {consistency:.0f}% consistent"
    elif trend_strength >= 0.5 and consistency >= 60:
        pts    = 7
        detail = f"Moderate trend: {trend_strength:.2f}% spread, {consistency:.0f}% consistent"
    elif trend_strength >= 0.2:
        pts    = 4
        detail = f"Weak trend: {trend_strength:.2f}% spread"
    else:
        pts    = 1
        detail = f"Very weak / no trend: {trend_strength:.2f}% spread"

    return {"score": pts, "max": 13, "detail": detail}


def _score_regime(signal: str, regime: str) -> dict:
    """Market regime alignment (max 13 pts)."""
    buy_map  = {"Trending Up": 13, "Trending Down": 1, "Ranging": 4, "Unknown": 6}
    sell_map = {"Trending Down": 13, "Trending Up": 1, "Ranging": 4, "Unknown": 6}
    both_map = {"Trending Up": 9, "Trending Down": 9, "Ranging": 3, "Unknown": 6}

    detail_map = {
        "BUY": {
            "Trending Up":   "Regime strongly favours BUY",
            "Trending Down": "Regime opposes BUY signal",
            "Ranging":       "Ranging market — trend-follow strategies struggle here",
            "Unknown":       "Regime data unavailable",
        },
        "SELL": {
            "Trending Down": "Regime strongly favours SELL",
            "Trending Up":   "Regime opposes SELL signal",
            "Ranging":       "Ranging market — trend-follow strategies struggle here",
            "Unknown":       "Regime data unavailable",
        },
        "NO TRADE": {
            "Trending Up":   "Strong uptrend context",
            "Trending Down": "Strong downtrend context",
            "Ranging":       "Ranging market — low trend quality",
            "Unknown":       "Regime data unavailable",
        },
    }

    if signal == "BUY":
        pts    = buy_map.get(regime, 6)
        detail = detail_map["BUY"].get(regime, f"Regime: {regime}")
    elif signal == "SELL":
        pts    = sell_map.get(regime, 6)
        detail = detail_map["SELL"].get(regime, f"Regime: {regime}")
    else:
        pts    = both_map.get(regime, 6)
        detail = detail_map["NO TRADE"].get(regime, f"Regime: {regime}")

    return {"score": pts, "max": 13, "detail": detail}


def _score_session(session_label: str, session_active: bool) -> dict:
    """Session quality (max 8 pts)."""
    if not session_active:
        return {"score": 0, "max": 8, "detail": "Session inactive — outside trading hours"}

    is_overlap = "+" in session_label or (
        "London" in session_label and "New York" in session_label
    )
    if is_overlap:
        return {"score": 8, "max": 8, "detail": f"Peak liquidity window: {session_label}"}

    return {"score": 6, "max": 8, "detail": f"Active session: {session_label}"}


def _score_volatility(atr_ratio: float, volatility: str) -> dict:
    """Volatility / ATR behaviour (max 8 pts)."""
    if volatility == "Normal":
        pts    = 8
        detail = f"Normal volatility (ATR ratio {atr_ratio:.2f}) — ideal for ATR-based SL/TP"
    elif volatility == "Low":
        pts    = 4
        detail = f"Low volatility (ATR ratio {atr_ratio:.2f}) — price may lack follow-through"
    elif volatility == "High":
        pts    = 2
        detail = f"High volatility (ATR ratio {atr_ratio:.2f}) — wider stops, harder to manage"
    else:
        pts    = 5
        detail = f"Volatility classification unknown (ATR ratio {atr_ratio:.2f})"

    return {"score": pts, "max": 8, "detail": detail}


def _score_breakout_strength(
    signal: str,
    price: float,
    atr: float,
    data_5m=None,
    data_1h=None,
    rsi_5m: float = 50.0,
    lookback: int = 20,
) -> dict:
    """
    Breakout strength (max 7 pts).

    Measures whether the current price has decisively broken a meaningful level:
      - For BUY:  how far above the N-bar high is price (in ATR units)?
      - For SELL: how far below the N-bar low is price?
      - Bonus: RSI momentum confirms the breakout direction.
      - Penalty: breakout is against the regime (counter-trend).
    """
    if signal not in ("BUY", "SELL"):
        return {"score": 3, "max": 7, "detail": "No directional signal — neutral breakout score"}

    try:
        df = data_5m if data_5m is not None else data_1h
        if df is None or len(df) < lookback + 2:
            return {"score": 3, "max": 7, "detail": "Insufficient data for breakout score"}

        closes = df["Close"].values
        highs  = df["High"].values
        lows   = df["Low"].values

        period_high = float(highs[-(lookback + 1):-1].max())
        period_low  = float(lows[-(lookback + 1):-1].min())
        current     = float(closes[-1])

        if atr <= 0:
            return {"score": 3, "max": 7, "detail": "ATR unavailable for breakout measurement"}

        if signal == "BUY":
            clearance    = current - period_high   # positive = above resistance
            clearance_atr = clearance / atr if atr > 0 else 0

            if clearance_atr >= 0.5:
                pts    = 7
                detail = f"Strong bullish breakout — {clearance:.2f} above {period_high:.2f} ({clearance_atr:.2f}× ATR)"
            elif clearance_atr >= 0.2:
                pts    = 5
                detail = f"Moderate breakout — {clearance:.2f} above {period_high:.2f}"
            elif clearance_atr > 0:
                pts    = 3
                detail = f"Marginal breakout — barely above {period_high:.2f}"
            else:
                pts    = 1
                detail = f"No breakout — price {current:.2f} below {lookback}-bar high {period_high:.2f}"

            # RSI momentum bonus
            if rsi_5m >= 55 and pts >= 3:
                pts = min(7, pts + 1)
                detail += f" (RSI {rsi_5m:.1f} confirms)"

        else:  # SELL
            clearance     = period_low - current   # positive = below support
            clearance_atr = clearance / atr if atr > 0 else 0

            if clearance_atr >= 0.5:
                pts    = 7
                detail = f"Strong bearish breakout — {clearance:.2f} below {period_low:.2f} ({clearance_atr:.2f}× ATR)"
            elif clearance_atr >= 0.2:
                pts    = 5
                detail = f"Moderate breakout — {clearance:.2f} below {period_low:.2f}"
            elif clearance_atr > 0:
                pts    = 3
                detail = f"Marginal breakout — barely below {period_low:.2f}"
            else:
                pts    = 1
                detail = f"No breakout — price {current:.2f} above {lookback}-bar low {period_low:.2f}"

            if rsi_5m <= 45 and pts >= 3:
                pts = min(7, pts + 1)
                detail += f" (RSI {rsi_5m:.1f} confirms)"

        return {"score": pts, "max": 7, "detail": detail}

    except Exception as e:
        return {"score": 3, "max": 7, "detail": f"Breakout check error: {e}"}


def _score_volume(
    signal: str,
    data_5m=None,
    data_1h=None,
    lookback: int = 20,
) -> dict:
    """
    Volume confirmation (max 5 pts).

    Checks whether the current bar's volume is above the rolling average,
    which confirms that the move has institutional participation.
    Falls back gracefully when volume data is unavailable (XAUUSD spot data
    from some providers lacks volume).
    """
    try:
        df = data_5m if data_5m is not None else data_1h
        if df is None or "Volume" not in df.columns or len(df) < lookback + 1:
            return {"score": 3, "max": 5, "detail": "Volume data unavailable — neutral score"}

        vols = df["Volume"].values
        # Skip if all zeros (provider doesn't report volume)
        recent = vols[-(lookback + 1):-1]
        avg_vol = float(recent.mean()) if len(recent) > 0 else 0

        if avg_vol <= 0:
            return {"score": 3, "max": 5, "detail": "Volume data is zero — provider may not report it"}

        current_vol = float(vols[-1])
        vol_ratio   = current_vol / avg_vol

        if vol_ratio >= 1.5:
            pts    = 5
            detail = f"Volume surge — {vol_ratio:.1f}× average ({current_vol:,.0f} vs avg {avg_vol:,.0f})"
        elif vol_ratio >= 1.1:
            pts    = 4
            detail = f"Above-average volume — {vol_ratio:.1f}× ({current_vol:,.0f})"
        elif vol_ratio >= 0.8:
            pts    = 3
            detail = f"Normal volume — {vol_ratio:.1f}× average"
        elif vol_ratio >= 0.5:
            pts    = 2
            detail = f"Below-average volume — {vol_ratio:.1f}× (weak participation)"
        else:
            pts    = 1
            detail = f"Low volume — {vol_ratio:.1f}× average (move may not sustain)"

        return {"score": pts, "max": 5, "detail": detail}

    except Exception as e:
        return {"score": 3, "max": 5, "detail": f"Volume check error: {e}"}


def _score_news(news_blocked: bool, minutes_to_news: int | None) -> dict:
    """News conditions (max 5 pts)."""
    if news_blocked:
        return {"score": 0, "max": 5, "detail": "High-impact event — trading paused by news filter"}
    if minutes_to_news is not None and minutes_to_news < 15:
        return {"score": 0, "max": 5, "detail": f"News in ~{minutes_to_news} min — too close"}
    if minutes_to_news is not None and minutes_to_news < 30:
        return {"score": 2, "max": 5, "detail": f"News in ~{minutes_to_news} min — approaching window"}
    return {"score": 5, "max": 5, "detail": "News clear — no high-impact events nearby"}


def _score_risk(risk_allowed: bool | None) -> dict:
    """Risk engine status (max 5 pts)."""
    if risk_allowed is True:
        return {"score": 5, "max": 5, "detail": "Risk engine clear — no protections active"}
    if risk_allowed is False:
        return {"score": 0, "max": 5, "detail": "Risk protection active — new trades blocked"}
    return {"score": 3, "max": 5, "detail": "Risk status not yet checked"}


# ── Public API ─────────────────────────────────────────────────────────────────

def score_trade_setup(
    signal: str,
    bullish_1h: bool,
    bullish_15m: bool,
    rsi_5m: float,
    regime: str,
    volatility: str,
    trend_strength: float,
    consistency: float,
    atr_ratio: float,
    session_label: str,
    session_active: bool,
    news_blocked: bool,
    minutes_to_news: int | None,
    risk_allowed: bool | None = None,
    # New optional parameters
    price: float = 0.0,
    atr: float = 0.0,
    data_5m=None,
    data_1h=None,
) -> dict:
    """
    Score a trade setup from 0 to 100 across ten dimensions.

    Args (new):
        price:   Current price (for breakout distance calculation)
        atr:     Current ATR value (for breakout and volume scoring)
        data_5m: 5-minute OHLCV DataFrame (for breakout + volume analysis)
        data_1h: 1-hour OHLCV DataFrame (fallback for breakout + volume)

    Returns:
        dict with:
            score      — int 0-100
            grade      — "High Quality" | "Medium Quality" | "Low Quality"
            label      — short version: "High" | "Medium" | "Low"
            components — dict of component_name → {score, max, detail}
    """
    mtf       = _score_mtf(signal, bullish_1h, bullish_15m)
    rsi       = _score_rsi(signal, rsi_5m)
    trend     = _score_trend_strength(trend_strength, consistency)
    reg       = _score_regime(signal, regime)
    session   = _score_session(session_label, session_active)
    vol       = _score_volatility(atr_ratio, volatility)
    breakout  = _score_breakout_strength(signal, price, atr, data_5m, data_1h, rsi_5m)
    news      = _score_news(news_blocked, minutes_to_news)
    risk      = _score_risk(risk_allowed)
    volume    = _score_volume(signal, data_5m, data_1h)

    total = (
        mtf["score"]     + rsi["score"]    + trend["score"]   + reg["score"]   +
        session["score"] + vol["score"]    + breakout["score"] + news["score"]  +
        risk["score"]    + volume["score"]
    )
    total = max(0, min(100, total))

    grade = _classify(total)

    return {
        "score": total,
        "grade": grade,
        "label": _short_label(grade),
        "components": {
            "mtf_confirmation":    mtf,
            "rsi_conditions":      rsi,
            "trend_strength":      trend,
            "market_regime":       reg,
            "session_quality":     session,
            "volatility":          vol,
            "breakout_strength":   breakout,
            "news_conditions":     news,
            "risk_conditions":     risk,
            "volume_confirmation": volume,
        },
    }


def score_emoji(grade: str) -> str:
    return {
        GRADE_HIGH:   "⭐",
        GRADE_MEDIUM: "🔶",
        GRADE_LOW:    "⚠️",
    }.get(grade, "❔")


def score_telegram_line(score_result: dict) -> str:
    """One-line summary. Example: '⭐ Setup Quality: 74/100 (High)'"""
    emoji = score_emoji(score_result["grade"])
    score = score_result["score"]
    label = score_result["label"]
    return f"{emoji} Setup Quality: {score}/100 ({label})"


def score_bar(score: int, width: int = 10) -> str:
    """ASCII progress bar. Example: '[████████░░]'"""
    filled = int(score / 100 * width)
    return f"[{'█' * filled}{'░' * (width - filled)}]"


# ── CLI — manual test ──────────────────────────────────────────────────────────

if __name__ == "__main__":
    result = score_trade_setup(
        signal="BUY",
        bullish_1h=True, bullish_15m=True,
        rsi_5m=26.5,
        regime="Trending Up", volatility="Normal",
        trend_strength=1.2, consistency=75.0, atr_ratio=0.95,
        session_label="London + New York", session_active=True,
        news_blocked=False, minutes_to_news=None,
        risk_allowed=True,
        price=4500.0, atr=12.5,
    )

    print(f"\n{score_telegram_line(result)}")
    print(f"Score: {result['score']}/100  {score_bar(result['score'])}  Grade: {result['grade']}")
    print("\nComponent breakdown:")
    for name, comp in result["components"].items():
        filled = int(comp["score"] / comp["max"] * 20) if comp["max"] else 0
        bar    = "█" * filled + "░" * (20 - filled)
        print(f"  {name:25s}  {comp['score']:2}/{comp['max']:2}  [{bar}]  {comp['detail']}")
