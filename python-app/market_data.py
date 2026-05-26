"""
market_data.py
──────────────
Multi-source, cache-safe OHLCV data for XAUUSD.
Yahoo Finance / yfinance has been removed completely.

Source priority (tried in order per fetch attempt):
  1. TwelveData   — set env var TWELVEDATA_API_KEY   (free: 800 credits/day)
  2. AlphaVantage — set env var ALPHAVANTAGE_API_KEY  (free: 25 req/day, backup)
  3. Disk cache   — last successful fetch for this (interval, period) pair

How to get free API keys (add to Replit Secrets):
  TwelveData  : https://twelvedata.com/register
  AlphaVantage: https://www.alphavantage.co/support/#api-key

Both keys are optional individually — the bot works with either one.
At least one key must be set, otherwise the bot falls back to stale cache.

Public functions:
  fetch_ohlcv(interval, period)  → pd.DataFrame
  fetch_live_data(include_m1)    → 4-tuple or 3-tuple of DataFrames
"""

import logging
import os
import pickle
import time
from pathlib import Path

import pandas as pd
import requests
from dotenv import load_dotenv

# Carga .env directamente como red de seguridad (por si este módulo se importa
# antes de que env_loader haya corrido). No sobreescribe variables ya existentes.
_HERE = Path(__file__).parent
_ROOT = _HERE.parent
for _env_path in [_ROOT / ".env", _HERE / ".env"]:
    if _env_path.is_file():
        load_dotenv(dotenv_path=_env_path, override=False)

from config import TF_1H, TF_15M, TF_5M, TF_1M

logger = logging.getLogger(__name__)

# ── API credentials ───────────────────────────────────────────────────────────
# Funciones — siempre re-leen os.getenv() en el momento de la llamada.
# env_loader.py carga el .env ANTES de que este módulo sea importado,
# por lo que os.getenv() verá las variables del .env correctamente.

def _td_key() -> str:
    """Devuelve TWELVEDATA_API_KEY desde el entorno en tiempo de ejecución."""
    return os.getenv("TWELVEDATA_API_KEY", "")

def _av_key() -> str:
    """Devuelve ALPHAVANTAGE_API_KEY desde el entorno en tiempo de ejecución."""
    return os.getenv("ALPHAVANTAGE_API_KEY", "")

# Debug: ejecutado una vez al importar el módulo para confirmar qué hay en el entorno.
# env_loader ya debe haber cargado el .env antes de llegar aquí.
print("[DEBUG] TWELVEDATA_API_KEY loaded :", bool(_td_key()))
print("[DEBUG] ALPHAVANTAGE_API_KEY loaded:", bool(_av_key()))

# ── Runtime source tracking ───────────────────────────────────────────────────
# Records which source last successfully returned data for each interval.
# Read by main.py to display in startup logs.
_last_source: dict[str, str] = {}


def get_data_source_status() -> dict:
    """
    Return a snapshot of configured data sources and their status.

    Returns:
        {
          "twelvedata":    {"configured": bool, "key_hint": str},
          "alphavantage":  {"configured": bool, "key_hint": str},
          "last_source":   dict[interval → source_name],
          "any_live":      bool,
        }
    """
    def _hint(key: str) -> str:
        if not key:
            return "not set"
        return key[:4] + "****" + key[-2:] if len(key) > 6 else "****"

    td = _td_key()
    av = _av_key()
    return {
        "twelvedata":   {"configured": bool(td), "key_hint": _hint(td)},
        "alphavantage": {"configured": bool(av), "key_hint": _hint(av)},
        "last_source":  dict(_last_source),
        "any_live":     bool(td or av),
    }

# ── Endpoints ─────────────────────────────────────────────────────────────────
_TD_URL = "https://api.twelvedata.com/time_series"
_AV_URL = "https://www.alphavantage.co/query"

# ── Retry / backoff ───────────────────────────────────────────────────────────
_MAX_RETRIES = 3
_BASE_DELAY  = 2.0   # seconds; doubles after each failed round

# ── Disk cache ────────────────────────────────────────────────────────────────
_CACHE_DIR = Path(__file__).parent / "trades" / "_market_cache"
_CACHE_DIR.mkdir(parents=True, exist_ok=True)


# ─────────────────────────────────────────────────────────────────────────────
# Interval helpers
# ─────────────────────────────────────────────────────────────────────────────

def _td_interval(interval: str) -> str:
    """yfinance-style → TwelveData interval string."""
    return {
        "1m": "1min", "5m": "5min", "15m": "15min",
        "1h": "1h",   "1d": "1day",
    }.get(interval, interval)


def _av_interval(interval: str) -> str:
    """yfinance-style → AlphaVantage FX_INTRADAY interval string."""
    return {
        "1m": "1min", "5m": "5min", "15m": "15min", "1h": "60min",
    }.get(interval, "5min")


def _period_to_outputsize(interval: str, period: str) -> int:
    """
    Estimate number of candles needed for (interval, period).
    Adds a 30 % buffer for weekends / exchange gaps and caps at 5000
    (TwelveData free-tier maximum).
    """
    candles_per_day: dict[str, int] = {
        "1min": 1440, "5min": 288, "15min": 96, "1h": 24, "1day": 1,
    }
    cpd = candles_per_day.get(_td_interval(interval), 24)

    if period.endswith("mo"):
        days = int(period[:-2]) * 30
    elif period.endswith("d"):
        days = int(period[:-1])
    else:
        days = 7

    return min(int(days * cpd * 1.3) + 50, 5000)


# ─────────────────────────────────────────────────────────────────────────────
# Cache helpers
# ─────────────────────────────────────────────────────────────────────────────

def _cache_path(interval: str, period: str) -> Path:
    safe = interval.replace("/", "_").replace("\\", "_")
    return _CACHE_DIR / f"ohlcv_{safe}_{period}.pkl"


def _save_cache(df: pd.DataFrame, interval: str, period: str) -> None:
    try:
        _cache_path(interval, period).write_bytes(pickle.dumps(df))
    except Exception as exc:
        logger.warning("market_data: cache write failed (%s/%s): %s", interval, period, exc)


def _load_cache(interval: str, period: str) -> pd.DataFrame:
    path = _cache_path(interval, period)
    if not path.exists():
        return pd.DataFrame()
    try:
        df = pickle.loads(path.read_bytes())
        if isinstance(df, pd.DataFrame) and not df.empty:
            logger.warning(
                "market_data: serving STALE cached data for %s/%s "
                "(all live sources failed)",
                interval, period,
            )
            return df
    except Exception as exc:
        logger.warning("market_data: cache read failed (%s/%s): %s", interval, period, exc)
    return pd.DataFrame()


# ─────────────────────────────────────────────────────────────────────────────
# DataFrame normaliser
# ─────────────────────────────────────────────────────────────────────────────

def _to_dataframe(rows: list[dict]) -> pd.DataFrame:
    """
    Convert a list of raw OHLCV dicts to a pandas DataFrame that matches
    the schema expected by all downstream modules:
      - DatetimeIndex (UTC-aware)
      - columns: Open, High, Low, Close, Volume  (float64)
      - sorted ascending by time
      - NaN rows (bad parse) dropped
    """
    if not rows:
        return pd.DataFrame()

    df = pd.DataFrame(rows)

    df["_dt"] = pd.to_datetime(df["datetime"], utc=True, errors="coerce")
    df = df.dropna(subset=["_dt"]).set_index("_dt")
    df.index.name = "Datetime"

    col_map = {
        "open": "Open", "high": "High",
        "low":  "Low",  "close": "Close", "volume": "Volume",
    }
    df = df.rename(columns=col_map)

    for col in ("Open", "High", "Low", "Close"):
        df[col] = pd.to_numeric(df.get(col, pd.Series(dtype=float)), errors="coerce")
    if "Volume" not in df.columns:
        df["Volume"] = 0.0
    else:
        df["Volume"] = pd.to_numeric(df["Volume"], errors="coerce").fillna(0.0)

    df = df[["Open", "High", "Low", "Close", "Volume"]]
    df = df.sort_index()
    df = df.dropna(subset=["Open", "High", "Low", "Close"])
    return df


# ─────────────────────────────────────────────────────────────────────────────
# Source 1: TwelveData
# ─────────────────────────────────────────────────────────────────────────────

def _fetch_twelvedata(interval: str, period: str) -> pd.DataFrame:
    """
    Fetch OHLCV from TwelveData for XAU/USD.
    Returns an empty DataFrame on any error.
    """
    key = _td_key()
    if not key:
        return pd.DataFrame()

    outputsize = _period_to_outputsize(interval, period)
    params = {
        "symbol":     "XAU/USD",
        "interval":   _td_interval(interval),
        "outputsize": outputsize,
        "apikey":     key,
        "format":     "JSON",
        "timezone":   "UTC",
    }

    try:
        resp = requests.get(_TD_URL, params=params, timeout=25)

        if resp.status_code == 429:
            logger.warning("market_data: TwelveData rate-limited (429) for %s/%s", interval, period)
            return pd.DataFrame()

        resp.raise_for_status()
        data = resp.json()

        if data.get("status") == "error":
            logger.warning(
                "market_data: TwelveData API error (%s/%s): %s",
                interval, period, data.get("message", "unknown"),
            )
            return pd.DataFrame()

        values = data.get("values")
        if not values:
            logger.warning("market_data: TwelveData returned no values for %s/%s", interval, period)
            return pd.DataFrame()

        df = _to_dataframe(values)

        if df.empty:
            logger.warning("market_data: TwelveData returned empty DataFrame for %s/%s", interval, period)
            return pd.DataFrame()

        logger.info(
            "market_data: TwelveData OK — %d candles (%s/%s)",
            len(df), interval, period,
        )
        _last_source[interval] = "TwelveData"
        return df

    except requests.exceptions.Timeout:
        logger.warning("market_data: TwelveData timeout for %s/%s", interval, period)
    except requests.exceptions.ConnectionError as exc:
        logger.warning("market_data: TwelveData connection error (%s/%s): %s", interval, period, exc)
    except Exception as exc:
        logger.warning("market_data: TwelveData unexpected error (%s/%s): %s", interval, period, exc)

    return pd.DataFrame()


# ─────────────────────────────────────────────────────────────────────────────
# Source 2: AlphaVantage
# ─────────────────────────────────────────────────────────────────────────────

def _fetch_alphavantage(interval: str, period: str) -> pd.DataFrame:
    """
    Fetch OHLCV from AlphaVantage FX_INTRADAY for XAU/USD.
    Returns an empty DataFrame on any error.

    Note: AlphaVantage free tier is limited to 25 requests/day — this
    source is used only as a secondary fallback when TwelveData fails.
    """
    key = _av_key()
    if not key:
        return pd.DataFrame()

    av_int = _av_interval(interval)
    params = {
        "function":    "FX_INTRADAY",
        "from_symbol": "XAU",
        "to_symbol":   "USD",
        "interval":    av_int,
        "outputsize":  "full",
        "apikey":      key,
        "datatype":    "json",
    }

    try:
        resp = requests.get(_AV_URL, params=params, timeout=30)

        if resp.status_code == 429:
            logger.warning("market_data: AlphaVantage rate-limited (429) for %s/%s", interval, period)
            return pd.DataFrame()

        resp.raise_for_status()
        data = resp.json()

        # Rate-limit notice in response body
        if "Note" in data:
            logger.warning("market_data: AlphaVantage rate limit notice: %s", data["Note"])
            return pd.DataFrame()
        if "Error Message" in data:
            logger.warning("market_data: AlphaVantage error: %s", data["Error Message"])
            return pd.DataFrame()
        if "Information" in data:
            logger.warning("market_data: AlphaVantage info: %s", data["Information"])
            return pd.DataFrame()

        ts_key = f"Time Series FX ({av_int})"
        ts = data.get(ts_key)
        if not ts:
            logger.warning(
                "market_data: AlphaVantage missing key '%s' for %s/%s",
                ts_key, interval, period,
            )
            return pd.DataFrame()

        rows = [
            {
                "datetime": dt_str,
                "open":     vals.get("1. open",  "0"),
                "high":     vals.get("2. high",  "0"),
                "low":      vals.get("3. low",   "0"),
                "close":    vals.get("4. close", "0"),
                "volume":   "0",
            }
            for dt_str, vals in ts.items()
        ]

        df = _to_dataframe(rows)

        if df.empty:
            logger.warning("market_data: AlphaVantage returned empty DataFrame for %s/%s", interval, period)
            return pd.DataFrame()

        logger.info(
            "market_data: AlphaVantage OK — %d candles (%s/%s)",
            len(df), interval, period,
        )
        _last_source[interval] = "AlphaVantage"
        return df

    except requests.exceptions.Timeout:
        logger.warning("market_data: AlphaVantage timeout for %s/%s", interval, period)
    except requests.exceptions.ConnectionError as exc:
        logger.warning("market_data: AlphaVantage connection error (%s/%s): %s", interval, period, exc)
    except Exception as exc:
        logger.warning("market_data: AlphaVantage unexpected error (%s/%s): %s", interval, period, exc)

    return pd.DataFrame()


# ─────────────────────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────────────────────

def fetch_ohlcv(interval: str, period: str) -> pd.DataFrame:
    """
    Download XAUUSD OHLCV data: TwelveData → AlphaVantage → disk cache.

    Each live source is tried up to _MAX_RETRIES times with exponential
    backoff between rounds. If every attempt fails, the last cached
    DataFrame for this (interval, period) is returned so the bot can
    continue analysis without crashing.

    Args:
        interval : Candle size,     e.g. "1m", "5m", "15m", "1h"
        period   : Lookback window, e.g. "1d", "2d", "8d", "60d", "6mo"

    Returns:
        pd.DataFrame — columns: Open, High, Low, Close, Volume
                       index  : DatetimeIndex (UTC-aware)
                       May be empty only if no live data AND no cache exist.
    """
    td = _td_key()
    av = _av_key()
    sources: list[tuple[str, object]] = []
    if td:
        sources.append(("TwelveData",   _fetch_twelvedata))
    if av:
        sources.append(("AlphaVantage", _fetch_alphavantage))

    if not sources:
        logger.error(
            "market_data: no API keys configured. "
            "Set TWELVEDATA_API_KEY or ALPHAVANTAGE_API_KEY in Replit Secrets. "
            "Returning cached data (if any)."
        )
        print(
            "[MARKET] ERROR: No data source configured.\n"
            "  → Add TWELVEDATA_API_KEY to Replit Secrets (free at twelvedata.com/register)\n"
            "  → Optionally add ALPHAVANTAGE_API_KEY as a second fallback"
        )
        return _load_cache(interval, period)

    delay = _BASE_DELAY

    for attempt in range(1, _MAX_RETRIES + 1):
        for name, fetcher in sources:
            df = fetcher(interval, period)
            if not df.empty:
                _save_cache(df, interval, period)
                return df

        if attempt < _MAX_RETRIES:
            logger.warning(
                "market_data: all sources failed for %s/%s — retry %d/%d in %.0f s",
                interval, period, attempt, _MAX_RETRIES, delay,
            )
            time.sleep(delay)
            delay *= 2   # exponential backoff

    logger.error(
        "market_data: %d/%d attempts exhausted for %s/%s — falling back to cache",
        _MAX_RETRIES, _MAX_RETRIES, interval, period,
    )
    cached = _load_cache(interval, period)
    if not cached.empty:
        _last_source[interval] = "cache (stale)"
    return cached


def fetch_live_data(include_m1: bool = True) -> tuple:
    """
    Fetch the four (or three) timeframes used by the live bot.

    Each timeframe is fetched independently — a failure on one does not
    prevent the others from returning good data.

    Args:
        include_m1 : When True (default) also fetch 1-minute data.

    Returns:
        include_m1=True  → (data_1h, data_15m, data_5m, data_1m)
        include_m1=False → (data_1h, data_15m, data_5m)
    """
    data_1h  = fetch_ohlcv(TF_1H["interval"],  TF_1H["period"])
    data_15m = fetch_ohlcv(TF_15M["interval"], TF_15M["period"])
    data_5m  = fetch_ohlcv(TF_5M["interval"],  TF_5M["period"])

    if include_m1:
        data_1m = fetch_ohlcv(TF_1M["interval"], TF_1M["period"])
        return data_1h, data_15m, data_5m, data_1m

    return data_1h, data_15m, data_5m
