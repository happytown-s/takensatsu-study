#!/usr/bin/env python3
"""GMO Coin FX Auto-Trading Pipeline.

Strategy engine shared with fx_pipeline_v2.py. API layer is GMO-specific.

API Docs: https://api.coin.z.com/fxdocs/
Authentication: HMAC-SHA256 (API-KEY + API-TIMESTAMP + API-SIGN)

Usage:
    python fx_gmo_pipeline.py status            # Account + rates
    python fx_gmo_pipeline.py positions         # Open positions
    python fx_gmo_pipeline.py analyze           # Multi-TF analysis (GMO data)
    python fx_gmo_pipeline.py trade             # Signal -> auto order
    python fx_gmo_pipeline.py trade --dry-run   # Dry run
    python fx_gmo_pipeline.py trade --units 200 # Custom units
    python fx_gmo_pipeline.py trade --symbol EUR_JPY
    python fx_gmo_pipeline.py adjust-units      # Compound position sizing
    python fx_gmo_pipeline.py close-all         # Close all positions
    python fx_gmo_pipeline.py close <id>        # Close single position

Environment Variables:
    GMO_API_KEY     - GMO Coin API key
    GMO_SECRET_KEY  - GMO Coin secret key
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import logging
import math
import os
import ssl
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from typing import Any, Optional

if sys.stdout.encoding != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")

logger = logging.getLogger("fx_gmo_pipeline")

# ======================================================================
# Configuration
# ======================================================================
CONFIG: dict[str, Any] = {
    "TRADE_SYMBOL": "USD_JPY",
    "MIN_UNITS": 100,
    "DEFAULT_UNITS": 200,
    "SL_ATR_MULT": 0.5,
    "TP_ATR_MULT": 1.0,
    "RR_RATIO": 1.5,            # Risk/Reward ratio for trade entries
    "MAX_SL_PIPS": 50,          # Skip if SL distance > 50 pips
    "MIN_TP_PIPS": 15,          # Skip if potential profit < 15 pips
    "API_BASE_URL": "https://forex-api.coin.z.com",
    "API_TIMEOUT": 10,
    "MAX_RETRIES": 3,
    "RETRY_BACKOFF_BASE": 1.0,  # seconds, exponential base
    # Allowed sides for mean-rev mode
    "ALLOWED_SIDES": ["BUY", "SELL"],
}

# GMO error code mapping
GMO_ERROR_MESSAGES: dict[str, str] = {
    "ERR-5106": "Order size below minimum (min 100)",
    "ERR-5101": "Invalid API key",
    "ERR-5102": "Invalid API signature",
    "ERR-5103": "Request timestamp too old",
    "ERR-5104": "API rate limit exceeded",
    "ERR-5105": "IP address not allowed",
    "ERR-5110": "Insufficient balance",
    "ERR-5111": "Order not found",
    "ERR-5112": "Position not found",
    "ERR-5201": "Order size exceeds limit",
    "ERR-5202": "Price outside allowed range",
    "ERR-5203": "Market closed",
    "ERR-5204": "Invalid limit price",
}

SYMBOLS: dict[str, str] = {
    "USDJPY": "USD_JPY",
    "EURJPY": "EUR_JPY",
    "GBPJPY": "GBP_JPY",
}

# Reverse mapping: GMO symbol -> yfinance pair key
GMO_TO_YF: dict[str, str] = {
    "USD_JPY": "USDJPY",
    "EUR_JPY": "EURJPY",
    "GBP_JPY": "GBPJPY",
}

# Pip multiplier per symbol (JPY pairs = 100)
PIP_MULTIPLIER: dict[str, float] = {
    "USD_JPY": 100.0,
    "EUR_JPY": 100.0,
    "GBP_JPY": 100.0,
}

# Trailing stop config
TRAIL_CONFIG: dict[str, Any] = {
    "activation_pips": 10,
    "trail_distance": 5,
    "step_pips": 3,
    "check_interval_sec": 300,
}

# Entry filters (backtest optimized 2026-04-21)
ENTRY_FILTER: dict[str, Any] = {
    "block_hours": [7, 8],         # 7-9 AM JST excluded
    "block_weekdays": [0, 3],      # Mon=0, Thu=3 excluded
    "quiet_hours_start": 0,
    "quiet_hours_end": 0,
}

# Volatility filter
VOLATILITY_FILTER: dict[str, Any] = {
    "threshold_pips": 100,
    "sl_shrink_ratio": 0.5,
    "tp_shrink_ratio": 1.0,
    "check_symbol": "USD_JPY",
}

# File paths
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
TRADE_HISTORY_FILE = os.path.join(SCRIPT_DIR, "fx_trade_history.json")
SIZING_FILE = os.path.join(SCRIPT_DIR, "fx_sizing.json")

# ======================================================================
# API Credentials
# ======================================================================
API_KEY: str = os.environ.get("GMO_API_KEY", "")
SECRET_KEY: str = os.environ.get("GMO_SECRET_KEY", "")
SSL_CTX = ssl.create_default_context()


# ======================================================================
# Helpers
# ======================================================================
def _translate_error(resp: dict[str, Any]) -> str:
    """Translate GMO API error response to readable message."""
    messages: list[str] = []
    data = resp.get("data", {})
    if isinstance(data, dict):
        msg_code = data.get("messageCode", "")
        msg_text = data.get("messageString", "")
        if msg_code and msg_code in GMO_ERROR_MESSAGES:
            messages.append(f"[{msg_code}] {GMO_ERROR_MESSAGES[msg_code]}")
        elif msg_code:
            messages.append(f"[{msg_code}] {msg_text}")
        elif msg_text:
            messages.append(msg_text)
    for m in resp.get("messages", []):
        code = m.get("messageCode", "")
        if code in GMO_ERROR_MESSAGES:
            messages.append(f"[{code}] {GMO_ERROR_MESSAGES[code]}")
        elif code:
            messages.append(f"[{code}] {m.get('messageString', '')}")
    return " / ".join(messages) if messages else json.dumps(resp, ensure_ascii=False)


def _check_response(resp: dict[str, Any], context: str = "") -> dict[str, Any]:
    """Validate API response status, raise on error."""
    status = resp.get("status")
    if status == 0 or status == "0":
        return resp
    if "responsetime" in resp and status is None:
        return resp
    err_msg = _translate_error(resp)
    prefix = f"[{context}] " if context else ""
    raise RuntimeError(f"{prefix}API error: {err_msg}")


def _pip_mult(symbol: str) -> float:
    """Get pip multiplier for a symbol."""
    return PIP_MULTIPLIER.get(symbol, 100.0)


# ======================================================================
# GMO Coin API Client
# ======================================================================
def _sign(method: str, path: str, body: str = "") -> tuple[str, str]:
    """Generate HMAC-SHA256 signature.

    IMPORTANT: URL path includes /private prefix, but signature
    calculation strips /private from the path per GMO docs.
    """
    timestamp = f"{int(time.time() * 1000)}"
    sign_path = path
    if path.startswith("/private"):
        sign_path = path[len("/private"):]
    if not body and method == "GET":
        body = ""
    elif not body:
        body = "{}"
    text = timestamp + method + sign_path + body
    signature = hmac.new(
        bytes(SECRET_KEY.encode("ascii")),
        bytes(text.encode("ascii")),
        hashlib.sha256,
    ).hexdigest()
    return timestamp, signature


def _api_request(
    method: str,
    path: str,
    body: Optional[dict[str, Any]] = None,
    private: bool = True,
) -> dict[str, Any]:
    """Execute API call with retry logic."""
    base_url: str = CONFIG["API_BASE_URL"]
    timeout: int = CONFIG["API_TIMEOUT"]
    max_retries: int = CONFIG["MAX_RETRIES"]
    backoff_base: float = CONFIG["RETRY_BACKOFF_BASE"]
    body_str = json.dumps(body) if body else ("{}" if method == "POST" else "")

    last_exception: Optional[Exception] = None

    for attempt in range(1, max_retries + 1):
        try:
            req = urllib.request.Request(base_url + path, method=method)

            if private:
                ts, sig = _sign(method, path, body_str)
                req.add_header("API-KEY", API_KEY)
                req.add_header("API-TIMESTAMP", ts)
                req.add_header("API-SIGN", sig)

            if method == "POST":
                req.data = body_str.encode("utf-8")
                req.add_header("Content-Type", "application/json")

            resp = urllib.request.urlopen(req, context=SSL_CTX, timeout=timeout)
            raw = resp.read().decode("utf-8", "replace")
            return json.loads(raw)

        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                parsed = {"status": e.code, "data": {"messageString": raw}}
            if e.code >= 500 or e.code == 429:
                last_exception = e
                if attempt < max_retries:
                    wait = backoff_base * (2 ** (attempt - 1))
                    logger.warning(
                        "API %d/%d failed (HTTP %d). Retry in %.1fs: %s",
                        attempt, max_retries, e.code, wait, path,
                    )
                    time.sleep(wait)
                    continue
            return {"status": e.code, "data": parsed.get("data", parsed)}

        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last_exception = e
            if attempt < max_retries:
                wait = backoff_base * (2 ** (attempt - 1))
                logger.warning(
                    "API %d/%d connection error. Retry in %.1fs: %s (%s)",
                    attempt, max_retries, wait, path, e,
                )
                time.sleep(wait)
                continue
            return {"status": 0, "error": str(e)}

    return {"status": 0, "error": f"Retry limit reached: {last_exception}"}


def api_get(path: str, private: bool = True) -> dict[str, Any]:
    """Send GET request."""
    return _api_request("GET", path, private=private)


def api_post(path: str, body: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Send private POST request."""
    return _api_request("POST", path, body=body, private=True)


# ======================================================================
# Public API
# ======================================================================
def get_ticker(symbol: Optional[str] = None) -> dict[str, Any]:
    """Get latest rates (Public API)."""
    path = "/public/v1/ticker"
    if symbol:
        path += f"?symbol={symbol}"
    return api_get(path, private=False)


def get_ticker_for(symbol: str) -> Optional[dict[str, Any]]:
    """Get ticker for a specific symbol."""
    resp = get_ticker(symbol)
    if "data" in resp and isinstance(resp["data"], list):
        for t in resp["data"]:
            if t.get("symbol") == symbol:
                return t
    return None


def get_klines(
    symbol: str = "USD_JPY",
    interval: str = "1day",
    date: str = "",
) -> dict[str, Any]:
    """Get KLine data (Public API).

    Intervals: 1min, 5min, 15min, 30min, 1hour, 4hour, 1day, 1week
    """
    path = f"/public/v1/klines?symbol={symbol}&interval={interval}"
    if date:
        path += f"&date={date}"
    return api_get(path, private=False)


# ======================================================================
# GMO Candle Data -> DataFrame
# ======================================================================
def get_gmo_candles(symbol: str, interval: str, count: int = 200) -> "pd.DataFrame":
    """Fetch candlestick data for analysis.

    Tries GMO FX klines API first. If unavailable (GMO FX does not expose
    a public klines endpoint as of 2026-04), falls back to yfinance.

    Args:
        symbol: GMO symbol (e.g. "USD_JPY")
        interval: Candle interval (1min, 5min, 15min, 30min, 1hour, 4hour, 1day)
        count: Number of candles to return

    Returns:
        pandas DataFrame with columns: open, high, low, close, volume
        Index: DatetimeIndex
    """
    import pandas as pd

    # --- Attempt 1: GMO FX klines (may return 404) ---
    resp = get_klines(symbol, interval)
    status = resp.get("status")
    if status == 0 or status == "0" or "data" in resp:
        data_list = resp.get("data", [])
        if not isinstance(data_list, list):
            data_list = []
        if data_list:
            rows = []
            for item in data_list:
                try:
                    row = {
                        "open": float(item["open"]),
                        "high": float(item["high"]),
                        "low": float(item["low"]),
                        "close": float(item["close"]),
                        "volume": float(item.get("volume", 0)),
                    }
                    ts = int(item.get("openTime", 0))
                    if ts > 0:
                        row["_ts"] = pd.Timestamp(ts, unit="ms", tz="UTC")
                    rows.append(row)
                except (KeyError, ValueError, TypeError) as e:
                    logger.warning("Skipping malformed kline: %s", e)
                    continue
            if rows:
                df = pd.DataFrame(rows)
                if "_ts" in df.columns:
                    df = df.set_index("_ts")
                    df.index = df.index.tz_convert("Asia/Tokyo")
                    df = df.drop(columns=["_ts"], errors="ignore")
                df = df.sort_index(ascending=True)
                if len(df) > count:
                    df = df.iloc[-count:]
                return df

    # --- Fallback: yfinance ---
    logger.info("GMO klines unavailable for %s %s, using yfinance fallback", symbol, interval)
    yf_pair = GMO_TO_YF.get(symbol, symbol.replace("_", ""))
    period_map = {"1min": "5d", "5min": "5d", "15min": "5d",
                  "30min": "5d", "1hour": "30d", "4hour": "60d", "1day": "200d"}
    yf_interval_map = {"1min": "1m", "5min": "5m", "15min": "15m",
                       "30min": "30m", "1hour": "1h", "4hour": "1h", "1day": "1d"}
    period = period_map.get(interval, "200d")
    yf_interval = yf_interval_map.get(interval, "1d")

    try:
        import yfinance as yf
        ticker = f"{yf_pair}=X"
        df = yf.Ticker(ticker).history(period=period, interval=yf_interval)
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [c[0] for c in df.columns]
        if df.empty:
            raise RuntimeError(f"yfinance returned no data for {ticker}")
        df.columns = [c.lower().replace(" ", "_") for c in df.columns]
        df.index = pd.to_datetime(df.index)

        # Resample 4H from 1H if needed
        if interval == "4hour" and yf_interval == "1h":
            df = df.resample('4h', closed='left', label='left').agg({
                'open': 'first', 'high': 'max', 'low': 'min',
                'close': 'last', 'volume': 'sum'
            }).dropna()

        # Add volume column if missing
        if "volume" not in df.columns:
            df["volume"] = 0.0

        if len(df) > count:
            df = df.iloc[-count:]
        return df
    except Exception as e:
        raise RuntimeError(f"Failed to fetch candles for {symbol} {interval}: {e}")


# ======================================================================
# Technical Indicators (self-contained, no yfinance dependency)
# ======================================================================
def calc_rsi(close: "pd.Series", period: int = 14) -> "pd.Series":
    """Calculate RSI manually (no talib dependency)."""
    delta = close.diff()
    gain = delta.where(delta > 0, 0.0)
    loss = (-delta).where(delta < 0, 0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()
    rs = avg_gain / avg_loss
    rsi = 100.0 - (100.0 / (1.0 + rs))
    return rsi


def calc_stoch_rsi(close: "pd.Series", rsi_period: int = 14,
                   stoch_period: int = 14, k_smooth: int = 3,
                   d_smooth: int = 3) -> tuple["pd.Series", "pd.Series"]:
    """Calculate Stochastic RSI (14,14,3,3).

    Returns:
        (K_line, D_line) as pandas Series
    """
    rsi = calc_rsi(close, rsi_period)
    rsi_min = rsi.rolling(stoch_period, min_periods=1).min()
    rsi_max = rsi.rolling(stoch_period, min_periods=1).max()
    denom = rsi_max - rsi_min
    denom = denom.replace(0, float("nan"))
    stoch_rsi = (rsi - rsi_min) / denom
    k = stoch_rsi.rolling(k_smooth, min_periods=1).mean()
    d = k.rolling(d_smooth, min_periods=1).mean()
    return k, d


def calc_all_indicators(df: "pd.DataFrame") -> "pd.DataFrame":
    """Add all technical indicators to dataframe.

    Replicates fx_pipeline_v2.calc_all_indicators but without yfinance/pandas_ta
    dependency. Uses manual calculations.
    """
    import pandas as pd

    df = df.copy()

    # SMA
    df["sma20"] = df["close"].rolling(20, min_periods=1).mean()
    df["sma50"] = df["close"].rolling(50, min_periods=1).mean()

    # EMA
    df["ema9"] = df["close"].ewm(span=9, adjust=False).mean()
    df["ema21"] = df["close"].ewm(span=21, adjust=False).mean()

    # RSI
    df["rsi14"] = calc_rsi(df["close"], 14)

    # MACD (12, 26, 9)
    ema12 = df["close"].ewm(span=12, adjust=False).mean()
    ema26 = df["close"].ewm(span=26, adjust=False).mean()
    df["MACD_12_26_9"] = ema12 - ema26
    df["MACDs_12_26_9"] = df["MACD_12_26_9"].ewm(span=9, adjust=False).mean()
    df["MACDh_12_26_9"] = df["MACD_12_26_9"] - df["MACDs_12_26_9"]

    # Bollinger Bands (20, 2.0)
    bb_mid = df["close"].rolling(20, min_periods=1).mean()
    bb_std = df["close"].rolling(20, min_periods=1).std()
    df["BBU_20_2.0"] = bb_mid + 2.0 * bb_std
    df["BBL_20_2.0"] = bb_mid - 2.0 * bb_std
    df["BBM_20_2.0"] = bb_mid

    # ATR (14)
    high = df["high"]
    low = df["low"]
    close = df["close"]
    tr1 = high - low
    tr2 = (high - close.shift(1)).abs()
    tr3 = (low - close.shift(1)).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    df["atr14"] = tr.ewm(alpha=1.0 / 14, min_periods=1, adjust=False).mean()

    # ADX (14)
    plus_dm = high.diff()
    minus_dm = -low.diff()
    plus_dm = plus_dm.where((plus_dm > minus_dm) & (plus_dm > 0), 0.0)
    minus_dm = minus_dm.where((minus_dm > plus_dm) & (minus_dm > 0), 0.0)
    atr14 = df["atr14"]
    plus_di = 100.0 * (plus_dm.ewm(alpha=1.0 / 14, min_periods=1, adjust=False).mean() / atr14)
    minus_di = 100.0 * (minus_dm.ewm(alpha=1.0 / 14, min_periods=1, adjust=False).mean() / atr14)
    dx_denom = (plus_di + minus_di).replace(0, float("nan"))
    dx = 100.0 * ((plus_di - minus_di).abs() / dx_denom)
    df["ADX_14"] = dx.ewm(alpha=1.0 / 14, min_periods=1, adjust=False).mean()

    # Stochastic (14, 3, 3)
    stoch_period = 14
    lowest_low = low.rolling(stoch_period, min_periods=1).min()
    highest_high = high.rolling(stoch_period, min_periods=1).max()
    stoch_denom = highest_high - lowest_low
    stoch_denom = stoch_denom.replace(0, float("nan"))
    stoch_k = 100.0 * ((close - lowest_low) / stoch_denom)
    stoch_d = stoch_k.rolling(3, min_periods=1).mean()
    df["STOCHk_14_3_3"] = stoch_k
    df["STOCHd_14_3_3"] = stoch_d

    # Stochastic RSI (14, 14, 3, 3)
    stochrsi_k, stochrsi_d = calc_stoch_rsi(df["close"], 14, 14, 3, 3)
    df["StochRSI_K"] = stochrsi_k * 100  # Scale to 0-100
    df["StochRSI_D"] = stochrsi_d * 100

    return df


# ======================================================================
# Volatility Check (using GMO candles instead of yfinance)
# ======================================================================
def check_yesterday_volatility() -> dict[str, Any]:
    """Check yesterday's volatility using GMO daily candles.

    Returns:
        {"volatile": bool, "range_pips": float, "change_pips": float}
    """
    try:
        import pandas as pd
        symbol = VOLATILITY_FILTER["check_symbol"]
        df = get_gmo_candles(symbol, "1day", count=5)
        if len(df) < 2:
            return {"volatile": False, "range_pips": 0, "change_pips": 0}

        yesterday = df.iloc[-2]
        pm = _pip_mult(symbol)
        range_pips = float((yesterday["high"] - yesterday["low"]) * pm)
        change_pips = float((yesterday["close"] - yesterday["open"]) * pm)
        threshold = VOLATILITY_FILTER["threshold_pips"]
        volatile = range_pips >= threshold

        return {
            "volatile": volatile,
            "range_pips": round(range_pips, 1),
            "change_pips": round(change_pips, 1),
            "threshold": threshold,
        }
    except Exception as exc:
        logger.warning("Volatility check failed: %s", exc)
        return {"volatile": False, "range_pips": 0, "change_pips": 0}


# ======================================================================
# Private API
# ======================================================================
def get_account() -> dict[str, Any]:
    """Get account balance."""
    return api_get("/private/v1/account/assets")


def get_positions() -> dict[str, Any]:
    """Get open positions."""
    return api_get("/private/v1/openPositions")


def get_active_orders() -> dict[str, Any]:
    """Get active orders."""
    return api_get("/private/v1/activeOrders")


def place_order(
    symbol: str,
    side: str,
    size: int,
    order_type: str = "MARKET",
    price: Optional[float] = None,
    losscut_price: Optional[float] = None,
    take_profit: Optional[float] = None,
) -> dict[str, Any]:
    """Place new order."""
    body: dict[str, Any] = {
        "symbol": symbol,
        "side": side,
        "size": str(size),
        "executionType": order_type,
    }
    if price and order_type != "MARKET":
        body["price"] = str(price)
    if losscut_price:
        body["losscutPrice"] = str(losscut_price)
    return api_post("/private/v1/order", body)


def place_ifdoco_order(
    symbol: str,
    side: str,
    size: int,
    entry_price: Optional[float] = None,
    entry_type: str = "LIMIT",
    take_profit_price: Optional[float] = None,
    stop_loss_price: Optional[float] = None,
) -> dict[str, Any]:
    """Place IFD-OCO order (entry + TP/SL simultaneously).

    GMO IFD-OCO API (/private/v1/ifoOrder) parameters:
      firstSide:          "BUY" or "SELL"
      firstExecutionType: "LIMIT", "STOP", or "MARKET"
      firstSize:          position size (e.g. "100")
      firstPrice:         entry price (omit for MARKET)
      secondSize:         close size (usually same as firstSize)
      secondLimitPrice:   take profit price
      secondStopPrice:    stop loss price
    """
    body: dict[str, Any] = {
        "symbol": symbol,
        "side": side,
        "firstSide": side,
        "firstExecutionType": entry_type,
        "firstSize": str(size),
        "secondSize": str(size),
    }

    if entry_type == "MARKET":
        # No firstPrice for market entry
        pass
    elif entry_price is not None:
        body["firstPrice"] = str(entry_price)

    if take_profit_price is not None:
        body["secondLimitPrice"] = str(take_profit_price)
    if stop_loss_price is not None:
        body["secondStopPrice"] = str(stop_loss_price)

    return api_post("/private/v1/ifoOrder", body)


def close_order(
    position_id: str,
    size: str | int,
    symbol: str = "USD_JPY",
    position_side: str = "SELL",
    order_type: str = "MARKET",
    price: Optional[float] = None,
) -> dict[str, Any]:
    """Close a position."""
    close_side = "BUY" if position_side == "SELL" else "SELL"
    settle: dict[str, Any] = {
        "positionId": str(position_id),
        "size": str(size),
        "executionType": order_type,
    }
    if price and order_type != "MARKET":
        settle["price"] = str(price)

    body: dict[str, Any] = {
        "symbol": symbol,
        "side": close_side,
        "executionType": order_type,
        "settlePosition": [settle],
    }
    return api_post("/private/v1/closeOrder", body)


def cancel_order(order_id: str) -> dict[str, Any]:
    """Cancel an order."""
    return api_post("/private/v1/cancelOrder", {"orderId": order_id})


# ======================================================================
# Position Helpers
# ======================================================================
def _extract_positions(positions_resp: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract position list from API response."""
    if "data" not in positions_resp or not positions_resp["data"]:
        return []
    data = positions_resp["data"]
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        return data.get("list", [])
    return []


# ======================================================================
# Trade History & Sizing (JSON files)
# ======================================================================
def _load_json(path: str, default: Any = None) -> Any:
    """Load JSON file, return default if not found or invalid."""
    if default is None:
        default = []
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return default


def _save_json(path: str, data: Any) -> None:
    """Save data to JSON file."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def log_trade_open(symbol: str, side: str, units: int, entry: float,
                   reason: str = "auto_signal") -> dict[str, Any]:
    """Log a new trade opening to fx_trade_history.json."""
    history = _load_json(TRADE_HISTORY_FILE, [])
    entry_record = {
        "timestamp": datetime.now().isoformat(),
        "symbol": symbol,
        "side": side,
        "units": units,
        "entry": entry,
        "exit": None,
        "pnl_pips": None,
        "reason": reason,
    }
    history.append(entry_record)
    _save_json(TRADE_HISTORY_FILE, history)
    return entry_record


def log_trade_close(symbol: str, side: str, exit_price: float,
                    entry_price: Optional[float] = None) -> Optional[dict[str, Any]]:
    """Update trade history with close price and PnL.

    Finds the most recent open trade for the symbol/side and updates it.
    """
    history = _load_json(TRADE_HISTORY_FILE, [])
    pm = _pip_mult(symbol)
    updated = None

    # Search from most recent to oldest for matching open trade
    for record in reversed(history):
        if (record.get("symbol") == symbol
                and record.get("side") == side
                and record.get("exit") is None):
            record["exit"] = exit_price
            entry = entry_price or record.get("entry", exit_price)
            if side == "BUY":
                pnl = (exit_price - entry) * pm
            else:
                pnl = (entry - exit_price) * pm
            record["pnl_pips"] = round(pnl, 1)
            record["closed_at"] = datetime.now().isoformat()
            updated = record
            break

    if updated:
        _save_json(TRADE_HISTORY_FILE, history)
    return updated


def get_sizing(symbol: str = "DEFAULT") -> int:
    """Read current position sizing from fx_sizing.json."""
    sizing = _load_json(SIZING_FILE, {"units": CONFIG["DEFAULT_UNITS"]})
    return int(sizing.get("units", CONFIG["DEFAULT_UNITS"]))


def set_sizing(units: int) -> None:
    """Save position sizing to fx_sizing.json."""
    _save_json(SIZING_FILE, {
        "units": units,
        "updated": datetime.now().isoformat(),
    })


def cmd_adjust_units() -> None:
    """Adjust position size based on recent trade history.

    Rules:
    - Last 3 trades wins -> increase 50% (min 100, max 1000)
    - Last 2 trades losses -> decrease 50% (min 100)
    - Win rate over last 10 trades > 55% -> increase 25%
    - Win rate over last 10 trades < 40% -> decrease 25%
    """
    history = _load_json(TRADE_HISTORY_FILE, [])
    closed = [t for t in history if t.get("pnl_pips") is not None]

    if not closed:
        print("No closed trades in history. Using default sizing.")
        set_sizing(CONFIG["DEFAULT_UNITS"])
        print(f"  Units: {CONFIG['DEFAULT_UNITS']}")
        return

    current_units = get_sizing()
    new_units = current_units
    reasons = []

    # Rule 1: Last 3 trades
    recent_3 = closed[-3:]
    if len(recent_3) >= 3:
        wins_3 = sum(1 for t in recent_3 if t["pnl_pips"] > 0)
        if wins_3 == 3:
            new_units = min(int(current_units * 1.5), 1000)
            reasons.append(f"Last 3 wins -> 1.5x ({current_units} -> {new_units})")

    # Rule 2: Last 2 trades losses
    recent_2 = closed[-2:]
    if len(recent_2) >= 2:
        losses_2 = sum(1 for t in recent_2 if t["pnl_pips"] <= 0)
        if losses_2 == 2:
            new_units = max(int(current_units * 0.5), 100)
            reasons.append(f"Last 2 losses -> 0.5x ({current_units} -> {new_units})")

    # Rule 3: Win rate over last 10 trades
    recent_10 = closed[-10:]
    if len(recent_10) >= 5:
        wins_10 = sum(1 for t in recent_10 if t["pnl_pips"] > 0)
        win_rate = wins_10 / len(recent_10)
        if win_rate > 0.55:
            adj = min(int(current_units * 1.25), 1000)
            if adj != new_units:
                reasons.append(f"Win rate {win_rate:.0%} > 55% -> 1.25x ({current_units} -> {adj})")
                new_units = max(new_units, adj)  # Take the larger adjustment
        elif win_rate < 0.40:
            adj = max(int(current_units * 0.75), 100)
            if adj != new_units:
                reasons.append(f"Win rate {win_rate:.0%} < 40% -> 0.75x ({current_units} -> {adj})")
                new_units = min(new_units, adj)  # Take the smaller adjustment

    # Ensure bounds
    new_units = max(100, min(1000, new_units))

    # Summary
    total_wins = sum(1 for t in closed if t["pnl_pips"] > 0)
    total_pnl = sum(t["pnl_pips"] for t in closed)
    print(f"Position Sizing Adjustment")
    print(f"  Total closed trades: {len(closed)}")
    print(f"  Total wins: {total_wins} (win rate: {total_wins/len(closed):.1%})")
    print(f"  Total PnL: {total_pnl:+.1f} pips")
    print(f"  Current units: {current_units}")
    if reasons:
        for r in reasons:
            print(f"  {r}")
    else:
        print(f"  No adjustment triggers met.")
    print(f"  New units: {new_units}")
    set_sizing(new_units)


# ======================================================================
# Strategy Engine (from fx_pipeline_v2, self-contained)
# ======================================================================
class SignalResult:
    """Signal result container."""
    def __init__(self, signal: str = "HOLD", score: int = 0,
                 reasons: Optional[list[str]] = None, tf: Optional[str] = None):
        self.signal = signal
        self.score = score
        self.reasons = reasons or []
        self.tf = tf

    def to_dict(self) -> dict[str, Any]:
        return {"signal": self.signal, "score": self.score, "reasons": self.reasons}


def strategy_trend(row: "pd.Series", prev: Optional["pd.Series"] = None) -> SignalResult:
    """Trend Following strategy."""
    import pandas as pd

    score = 0
    reasons = []

    # SMA alignment (2 pts)
    if pd.notna(row.get("sma20")) and pd.notna(row.get("sma50")):
        if row["close"] > row["sma20"] > row["sma50"]:
            score += 2; reasons.append("SMA aligned (bullish)")
        elif row["close"] > row["sma20"]:
            score += 1; reasons.append("Above SMA20")
        elif row["close"] < row["sma20"] < row["sma50"]:
            score -= 2; reasons.append("SMA aligned (bearish)")
        elif row["close"] < row["sma20"]:
            score -= 1; reasons.append("Below SMA20")

    # EMA cross (1 pt)
    if pd.notna(row.get("ema9")) and pd.notna(row.get("ema21")):
        if row["ema9"] > row["ema21"]:
            score += 1; reasons.append("EMA GC")
        else:
            score -= 1; reasons.append("EMA DC")

    # ADX modulation
    adx = row.get("ADX_14", float("nan"))
    if pd.notna(adx):
        if adx > 25:
            reasons.append(f"ADX strong ({adx:.0f})")
        elif adx <= 20:
            score = int(score * 0.6) if score != 0 else 0
            reasons.append(f"ADX low ({adx:.0f})")

    # MACD histogram (1 pt)
    mc = "MACDh_12_26_9"
    if pd.notna(row.get(mc)) and prev is not None and pd.notna(prev.get(mc)):
        h, hp = row[mc], prev[mc]
        if h > 0 and h > hp:
            score += 1; reasons.append("MACD+ expanding")
        elif h < 0 and h < hp:
            score -= 1; reasons.append("MACD- expanding")

    if score >= 2:
        return SignalResult("BUY", score, reasons)
    elif score <= -2:
        return SignalResult("SELL", abs(score), reasons)
    return SignalResult("HOLD", abs(score), reasons)


def strategy_meanrev(row: "pd.Series", prev: Optional["pd.Series"] = None) -> SignalResult:
    """Mean Reversion strategy."""
    import pandas as pd

    score = 0
    reasons = []

    rsi = row.get("rsi14", float("nan"))
    if pd.notna(rsi):
        if rsi < 35:
            score += 2; reasons.append(f"RSI oversold ({rsi:.0f})")
        elif rsi < 42:
            score += 1; reasons.append(f"RSI low ({rsi:.0f})")
        elif rsi > 65:
            score -= 2; reasons.append(f"RSI overbought ({rsi:.0f})")
        elif rsi > 58:
            score -= 1; reasons.append(f"RSI high ({rsi:.0f})")

    # Bollinger position
    bbu = row.get("BBU_20_2.0", float("nan"))
    bbl = row.get("BBL_20_2.0", float("nan"))
    if pd.notna(bbu) and pd.notna(bbl):
        rng = bbu - bbl
        if rng > 0:
            pos = (row["close"] - bbl) / rng
            if pos < 0.15:
                score += 2; reasons.append(f"BB lower (pos={pos:.1f})")
            elif pos < 0.30:
                score += 1; reasons.append(f"BB slightly lower (pos={pos:.1f})")
            elif pos > 0.85:
                score -= 2; reasons.append(f"BB upper (pos={pos:.1f})")
            elif pos > 0.70:
                score -= 1; reasons.append(f"BB slightly upper (pos={pos:.1f})")

    # Stochastic
    sk = row.get("STOCHk_14_3_3", float("nan"))
    sd = row.get("STOCHd_14_3_3", float("nan"))
    if pd.notna(sk) and pd.notna(sd):
        if sk < 25 and sk > sd:
            score += 2; reasons.append("Stoch GC (oversold)")
        elif sk > 75 and sk < sd:
            score -= 2; reasons.append("Stoch DC (overbought)")

    # MACD histogram reversal
    mc = "MACDh_12_26_9"
    if pd.notna(row.get(mc)) and prev is not None and pd.notna(prev.get(mc)):
        h, hp = row[mc], prev[mc]
        if h > 0 and hp <= 0:
            score += 1; reasons.append("MACD histogram reversal (+)")
        elif h < 0 and hp >= 0:
            score -= 1; reasons.append("MACD histogram reversal (-)")

    if score >= 2:
        return SignalResult("BUY", score, reasons)
    elif score <= -2:
        return SignalResult("SELL", abs(score), reasons)
    return SignalResult("HOLD", abs(score), reasons)


def strategy_breakout(row: "pd.Series", prev: Optional["pd.Series"] = None) -> SignalResult:
    """Breakout strategy."""
    import pandas as pd

    score = 0
    reasons = []

    bbu = row.get("BBU_20_2.0", float("nan"))
    bbl = row.get("BBL_20_2.0", float("nan"))
    atr = row.get("atr14", float("nan"))
    adx = row.get("ADX_14", float("nan"))

    # BB breakout
    if pd.notna(bbu) and prev is not None and pd.notna(prev.get("close")):
        if row["close"] > bbu and prev["close"] <= bbu:
            score += 2; reasons.append("BB upper breakout")
        elif row["close"] > bbu:
            score += 1; reasons.append("Above BB upper")

    if pd.notna(bbl) and prev is not None and pd.notna(prev.get("close")):
        if row["close"] < bbl and prev["close"] >= bbl:
            score -= 2; reasons.append("BB lower breakout")
        elif row["close"] < bbl:
            score -= 1; reasons.append("Below BB lower")

    # ATR expansion
    if pd.notna(atr) and prev is not None and pd.notna(prev.get("atr14")):
        if pd.notna(prev["atr14"]) and atr > prev["atr14"] * 1.05:
            if score > 0:
                score += 1
            elif score < 0:
                score -= 1
            reasons.append("ATR expanding")

    # ADX confirmation
    if pd.notna(adx):
        if adx > 25 and abs(score) >= 1:
            score = score + (1 if score > 0 else -1)
            reasons.append(f"ADX confirmed ({adx:.0f})")

    # Body strength
    if pd.notna(atr) and atr > 0:
        body = abs(row["close"] - row["open"])
        ratio = body / atr
        if ratio > 0.8:
            if row["close"] > row["open"]:
                score += 1; reasons.append(f"Strong bullish candle (r={ratio:.1f})")
            else:
                score -= 1; reasons.append(f"Strong bearish candle (r={ratio:.1f})")

    if score >= 2:
        return SignalResult("BUY", score, reasons)
    elif score <= -2:
        return SignalResult("SELL", abs(score), reasons)
    return SignalResult("HOLD", abs(score), reasons)


def stochrsi_vote(row: "pd.Series") -> tuple[int, Optional[float]]:
    """Get Stochastic RSI vote.

    Returns:
        (vote, stochrsi_value): +1 for oversold, -1 for overbought, 0 for neutral
    """
    import pandas as pd

    k = row.get("StochRSI_K", float("nan"))
    if pd.isna(k):
        return 0, None

    if k > 80:
        return -1, float(k)   # overbought -> sell
    elif k < 20:
        return 1, float(k)    # oversold -> buy
    return 0, float(k)


def fetch_mtf_data_gmo(symbol: str = "USD_JPY") -> dict[str, "pd.DataFrame"]:
    """Fetch multi-timeframe data from GMO API.

    Returns dict with keys "1h", "4h", "daily", each containing
    a DataFrame with all indicators calculated.
    """
    result = {}

    # Daily
    try:
        df_d = get_gmo_candles(symbol, "1day", count=200)
        result["daily"] = calc_all_indicators(df_d)
    except Exception as exc:
        logger.warning("Failed to fetch daily candles for %s: %s", symbol, exc)

    # 4H
    try:
        df_4h = get_gmo_candles(symbol, "4hour", count=200)
        result["4h"] = calc_all_indicators(df_4h)
    except Exception as exc:
        logger.warning("Failed to fetch 4H candles for %s: %s", symbol, exc)

    # 1H
    try:
        df_1h = get_gmo_candles(symbol, "1hour", count=200)
        result["1h"] = calc_all_indicators(df_1h)
    except Exception as exc:
        logger.warning("Failed to fetch 1H candles for %s: %s", symbol, exc)

    return result


def composite_mtf(mtf_data: dict[str, "pd.DataFrame"],
                  vote_threshold: float = 1.5,
                  pair: str = "USDJPY") -> dict[str, Any]:
    """Multi-timeframe composite signal with Stochastic RSI.

    Replicates fx_pipeline_v2.composite_mtf but adds StochRSI voting.
    """
    import pandas as pd

    tf_weights = {"daily": 2.0, "4h": 1.5, "1h": 1.0}
    tf_results = {}
    total_vote = 0.0

    for tf_name, df in mtf_data.items():
        if df is None or len(df) < 2:
            continue

        row = df.iloc[-1]
        prev = df.iloc[-2]
        w = tf_weights.get(tf_name, 1.0)

        t = strategy_trend(row, prev)
        m = strategy_meanrev(row, prev)
        b = strategy_breakout(row, prev)
        sr_vote, sr_val = stochrsi_vote(row)

        # Weighted composite
        tf_vote = 0.0
        adx = row.get("ADX_14", 20)
        is_trending = pd.notna(adx) and adx > 22

        pair_weight = {"EURJPY": "A", "CHFJPY": "A", "USDJPY": "B",
                       "AUDJPY": "B", "GBPJPY": "A", "CADJPY": "A"}.get(pair, "A")
        if pair_weight == "B":
            tw = 1.5 if is_trending else 1.0
            mw = 1.0 if is_trending else 1.5
            bw = 0.5 if is_trending else 0.5
        else:
            tw = 1.0 if is_trending else 0.5
            mw = 1.5 if is_trending else 2.2
            bw = 0.5 if is_trending else 0.3

        for sig, sc, sw in [(t.signal, t.score, tw),
                            (m.signal, m.score, mw),
                            (b.signal, b.score, bw)]:
            if sig == "BUY":
                tf_vote += sc * sw
            elif sig == "SELL":
                tf_vote -= sc * sw

        # Add StochRSI vote (weight 0.5, lighter than main strategies)
        tf_vote += sr_vote * 0.5
        total_vote += tf_vote * w

        tf_results[tf_name] = {
            "trend": t.to_dict(),
            "meanrev": m.to_dict(),
            "breakout": b.to_dict(),
            "vote": round(tf_vote, 1),
            "price": round(float(row["close"]), 3),
            "rsi": round(float(row["rsi14"]), 1) if pd.notna(row.get("rsi14")) else None,
            "adx": round(float(adx), 1) if pd.notna(adx) else None,
            "stochrsi": round(sr_val, 1) if sr_val is not None else None,
            "stochrsi_signal": "OB" if sr_val and sr_val > 80 else ("OS" if sr_val and sr_val < 20 else "-"),
        }

    if total_vote >= vote_threshold:
        signal = "BUY"
    elif total_vote <= -vote_threshold:
        signal = "SELL"
    else:
        signal = "HOLD"

    return {
        "signal": signal,
        "score": round(abs(total_vote), 1),
        "total_vote": round(total_vote, 1),
        "vote_threshold": vote_threshold,
        "timeframes": tf_results,
    }


def calc_sltp(signal: str, entry_price: float, atr: float,
              rr_ratio: float = 2.0) -> tuple[Optional[float], Optional[float]]:
    """ATR-based SL/TP calculation.

    Mean Rev mode: R:R 2.0 (optimized backtest best).
    """
    if signal == "HOLD":
        return None, None

    sl_dist = atr * CONFIG["SL_ATR_MULT"]
    tp_dist = sl_dist * CONFIG["TP_ATR_MULT"]

    if signal == "BUY":
        return round(entry_price - sl_dist, 3), round(entry_price + tp_dist, 3)
    else:
        return round(entry_price + sl_dist, 3), round(entry_price - tp_dist, 3)


def check_rr_ratio(signal: str, sl: float, tp: float, current_price: float,
                   symbol: str = "USD_JPY") -> dict[str, Any]:
    """Check Risk/Reward ratio before entry.

    Returns:
        {
            "ok": bool,
            "sl_pips": float,
            "tp_pips": float,
            "rr_ratio": float,
            "reason": str or None
        }
    """
    pm = _pip_mult(symbol)
    if signal == "BUY":
        sl_dist = abs(current_price - sl)
        tp_dist = abs(tp - current_price)
    else:
        sl_dist = abs(sl - current_price)
        tp_dist = abs(current_price - tp)

    sl_pips = sl_dist * pm
    tp_pips = tp_dist * pm
    rr = tp_pips / sl_pips if sl_pips > 0 else 0

    reasons = []
    if sl_pips > CONFIG["MAX_SL_PIPS"]:
        reasons.append(f"SL too wide ({sl_pips:.1f} > {CONFIG['MAX_SL_PIPS']} pips)")
    if tp_pips < CONFIG["MIN_TP_PIPS"]:
        reasons.append(f"TP too small ({tp_pips:.1f} < {CONFIG['MIN_TP_PIPS']} pips)")

    return {
        "ok": len(reasons) == 0,
        "sl_pips": round(sl_pips, 1),
        "tp_pips": round(tp_pips, 1),
        "rr_ratio": round(rr, 2),
        "reason": "; ".join(reasons) if reasons else None,
    }


# ======================================================================
# Commands
# ======================================================================
def cmd_status() -> None:
    """Show account status + rates."""
    print("=== GMO Coin FX Account Status ===")
    print("=" * 45)

    acct = get_account()
    if "data" in acct:
        d = acct["data"]
        print(f"  Balance: JPY {float(d.get('amount', 0)):,.0f}")
        print(f"  Available: JPY {float(d.get('availableAmount', 0)):,.0f}")
        print(f"  Position P&L: JPY {float(d.get('positionLossGain', 0)):,.0f}")
    else:
        print(f"  Error: {_translate_error(acct)}")

    for sym in ["USD_JPY", "EUR_JPY", "GBP_JPY"]:
        t = get_ticker_for(sym)
        if t:
            spread = float(t.get("ask", 0)) - float(t.get("bid", 0))
            print(f"  {sym}: Bid={t.get('bid', '?')} Ask={t.get('ask', '?')} Spread={spread:.3f}")
        else:
            print(f"  {sym}: rate fetch failed")

    positions = get_positions()
    open_pos = _extract_positions(positions)
    if open_pos:
        print(f"\n  Positions: {len(open_pos)}")
        for p in open_pos:
            print(
                f"    #{p.get('positionId', '?')} {p.get('symbol', '')} "
                f"{p.get('side', '')} {p.get('size', '')}u "
                f"P&L={p.get('lossGain', '')}"
            )
    else:
        print(f"\n  Positions: 0")


def cmd_positions() -> None:
    """Show open positions."""
    pos = get_positions()
    open_pos = _extract_positions(pos)
    if open_pos:
        print(f"Open Positions ({len(open_pos)}):")
        for p in open_pos:
            print(
                f"  #{p.get('positionId', '?')} {p.get('symbol', '')} "
                f"{p.get('side', '')} {p.get('size', '')}u "
                f"Entry={p.get('price', '')} P&L={p.get('lossGain', '')}"
            )
    else:
        print("No open positions")


def cmd_analyze(symbol: Optional[str] = None) -> Optional[dict[str, Any]]:
    """Multi-TF analysis using GMO candle data.

    Args:
        symbol: GMO symbol (e.g. "EUR_JPY"). None uses CONFIG default.

    Returns:
        Analysis result dict, or None if analysis failed.
    """
    import pandas as pd

    trade_symbol = symbol or CONFIG["TRADE_SYMBOL"]
    pair_key = GMO_TO_YF.get(trade_symbol, trade_symbol.replace("_", ""))

    print(f"=== Multi-TF Analysis -- {trade_symbol} (GMO data) ===")

    try:
        data = fetch_mtf_data_gmo(trade_symbol)
    except Exception as exc:
        print(f"Failed to fetch GMO candles: {exc}")
        return None

    if not data:
        print("No data available from GMO API.")
        return None

    result = composite_mtf(data, pair=pair_key)
    signal = result["signal"]
    print(f"Composite: {signal} (vote={result['total_vote']})")

    # Print per-TF details
    for tf_name, tf_data in result["timeframes"].items():
        sr_info = ""
        if tf_data.get("stochrsi") is not None:
            sr_info = f" StochRSI={tf_data['stochrsi']:.0f}({tf_data['stochrsi_signal']})"
        print(f"  [{tf_name.upper()}] Price={tf_data['price']} "
              f"RSI={tf_data.get('rsi', '?')} ADX={tf_data.get('adx', '?')}{sr_info}")
        for strat in ["trend", "meanrev", "breakout"]:
            s = tf_data[strat]
            if s["signal"] != "HOLD":
                print(f"    -> {strat}: {s['signal']} (score={s['score']}) "
                      + " / ".join(s['reasons']))

    if signal != "HOLD":
        daily = data.get("daily")
        if daily is not None and not daily.empty:
            price = float(daily.iloc[-1]["close"])
            atr = float(daily.iloc[-1].get("atr14", 1.0))
            sl, tp = calc_sltp(signal, price, atr)

            # R:R check
            rr = check_rr_ratio(signal, sl, tp, price, trade_symbol)
            print(f"  Price={price} ATR={atr:.3f}")
            print(f"  SL={sl} TP={tp}")
            print(f"  R:R = {rr['rr_ratio']} (SL={rr['sl_pips']}pips, TP={rr['tp_pips']}pips)")
            if not rr["ok"]:
                print(f"  [R:R CHECK FAILED] {rr['reason']}")

            result["atr"] = atr
            result["sl"] = sl
            result["tp"] = tp
            result["rr_check"] = rr

    result["symbol"] = trade_symbol
    result["pair_key"] = pair_key
    return result


def cmd_trade(
    dry_run: bool = False,
    units: Optional[int] = None,
    symbol: Optional[str] = None,
) -> None:
    """Signal -> order execution.

    Flow:
    1. Check entry filters (time, weekday, volatility)
    2. Get real-time candles from GMO API
    3. Run multi-TF analysis with Stochastic RSI
    4. Check R:R ratio (skip if SL > 30 pips)
    5. Read position sizing from fx_sizing.json
    6. Place IFD-OCO order with SL/TP
    7. Log trade to fx_trade_history.json
    8. Print summary
    """
    if not API_KEY or not SECRET_KEY:
        print("ERROR: GMO_API_KEY / GMO_SECRET_KEY not set")
        return

    trade_symbol = symbol or CONFIG["TRADE_SYMBOL"]
    trade_units = units or get_sizing()

    # -- Time/weekday filter --
    now = datetime.now()
    current_hour = now.hour
    current_weekday = now.weekday()

    filt = ENTRY_FILTER
    qs, qe = filt["quiet_hours_start"], filt["quiet_hours_end"]
    if qs != qe:
        if qs > qe:
            if current_hour >= qs or current_hour < qe:
                print(f"BLOCKED: Quiet Hours {current_hour}:00 JST ({qs}:00-{qe}:00)")
                return
        else:
            if current_hour >= qs and current_hour < qe:
                print(f"BLOCKED: Quiet Hours {current_hour}:00 JST ({qs}:00-{qe}:00)")
                return

    if current_hour in filt["block_hours"]:
        print(f"BLOCKED: Hour {current_hour}:00 JST (low win rate)")
        return

    if current_weekday in filt["block_weekdays"]:
        weekday_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        print(f"BLOCKED: {weekday_names[current_weekday]} (low win rate)")
        return

    print(f"Entry Filter: OK ({current_hour}:00 {['Mon','Tue','Wed','Thu','Fri','Sat','Sun'][current_weekday]})")

    # Research filter
    script_dir = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, script_dir)
    try:
        from fx_research import should_trade
        tf = should_trade()
        if not tf["ok"]:
            print(f"Trade Filter: BLOCKED (score={tf['score']}/100)")
            for issue in tf["issues"]:
                print(f"  {issue}")
            return
        print(f"Trade Filter: OK (score={tf['score']}/100)")
    except ImportError:
        pass
    except Exception as exc:
        logger.warning("fx_research check error: %s", exc)

    # Analyze (GMO data, with StochRSI)
    result = cmd_analyze(symbol=trade_symbol)
    if not result or result["signal"] == "HOLD":
        print("-> HOLD. No action.")
        return

    # Vote threshold check
    vote_threshold = result.get("vote_threshold", 3.0)
    total_vote = abs(result.get("total_vote", 0))
    if total_vote < vote_threshold:
        print(f"BLOCKED: vote={result.get('total_vote', 0)} < threshold={vote_threshold}")
        print("-> HOLD. No action.")
        return

    signal = result["signal"]
    side = "BUY" if signal == "BUY" else "SELL"

    # Allowed sides check
    allowed_sides = CONFIG.get("ALLOWED_SIDES", ["BUY", "SELL"])
    if side not in allowed_sides:
        print(f"BLOCKED: {side} not in ALLOWED_SIDES={allowed_sides}")
        print("-> HOLD. No action.")
        return

    # Get current price
    t = get_ticker_for(trade_symbol)
    if t:
        price = float(t.get("bid" if side == "BUY" else "ask", 0))
    else:
        print(f"ERROR: {trade_symbol} rate fetch failed")
        return

    # SL/TP calculation
    atr = result.get("atr", 1.2)

    # Volatility filter
    vol = check_yesterday_volatility()
    if vol["volatile"]:
        shrink = VOLATILITY_FILTER["sl_shrink_ratio"]
        print(f"Volatility Alert: yesterday {vol['range_pips']:.0f}pips -> SL shrink to {int(shrink*100)}%")
        sl, tp = calc_sltp(signal, price, atr * shrink)
    else:
        sl, tp = calc_sltp(signal, price, atr)

    if sl is None or tp is None:
        print("ERROR: SL/TP calculation failed")
        return

    # R:R check
    rr = check_rr_ratio(signal, sl, tp, price, trade_symbol)
    if not rr["ok"]:
        print(f"BLOCKED: R:R check failed - {rr['reason']}")
        print(f"  SL={rr['sl_pips']}pips, TP={rr['tp_pips']}pips, R:R={rr['rr_ratio']}")
        print("-> HOLD. No action.")
        return

    print(f"\n=== Order Plan ===")
    print(f"  {side} {trade_units} {trade_symbol} @ ~{price}")
    vol_marker = " [VOLATILE]" if vol["volatile"] else ""
    print(f"  SL={sl} TP={tp}{vol_marker}")
    print(f"  R:R = {rr['rr_ratio']} (SL={rr['sl_pips']}pips, TP={rr['tp_pips']}pips)")

    if dry_run:
        print("  [DRY RUN] Order skipped")
        return

    # Check existing positions
    positions = get_positions()
    open_pos = _extract_positions(positions)
    for p in open_pos:
        if p.get("symbol") == trade_symbol and p.get("side") == side:
            print(f"  WARNING: Same-direction position exists (#{p.get('positionId')}) -> skip")
            return

    # Place IFD-OCO order
    resp = place_ifdoco_order(
        trade_symbol,
        side,
        trade_units,
        entry_price=price,
        entry_type="LIMIT",
        stop_loss_price=sl,
        take_profit_price=tp,
    )

    resp_status = resp.get("status")
    if resp_status == 0 or resp_status == "0" or "data" in resp:
        print("  Order placed!")
        if "data" in resp:
            print(f"    Response: {json.dumps(resp['data'], indent=2, ensure_ascii=False)}")
        # Log trade
        log_trade_open(trade_symbol, side, trade_units, price, reason="auto_signal")
        print(f"  Trade logged to fx_trade_history.json")
    else:
        print(f"  Order FAILED: {_translate_error(resp)}")


def cmd_trail() -> None:
    """Trailing stop: gradually raise SL on profitable positions."""
    pos = get_positions()
    open_pos = _extract_positions(pos)
    if not open_pos:
        print("No trailing targets (no positions)")
        return

    activation = TRAIL_CONFIG["activation_pips"]
    trail_dist = TRAIL_CONFIG["trail_distance"]

    print(f"Trailing Stop Check ({len(open_pos)} positions)")
    print(f"  Activation: {activation}pips profit / Trail distance: {trail_dist}pips")

    for p in open_pos:
        pid = p.get("positionId", "?")
        sym = p.get("symbol", "USD_JPY")
        side = p.get("side", "SELL")
        size = p.get("size", "0")
        entry = float(p.get("price", 0))
        pnl = float(p.get("lossGain", 0))

        t = get_ticker_for(sym)
        if not t:
            print(f"  WARNING: #{pid} {sym}: rate fetch failed")
            continue

        bid = float(t.get("bid", 0))
        ask = float(t.get("ask", 0))
        current = bid if side == "BUY" else ask

        pm = _pip_mult(sym)
        if side == "BUY":
            pips = (current - entry) * pm
        else:
            pips = (entry - current) * pm

        print(f"  #{pid} {sym} {side} {size}u: Entry={entry} Current={current} P&L=JPY{pnl} ({pips:+.1f}pips)")

        if pips < activation:
            print(f"    -> Not activated yet ({pips:.1f} < {activation}pips)")
            continue

        state_file = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "..", "memory", "fx-trades", "trail_state.json"
        )
        state_file = os.path.normpath(state_file)
        os.makedirs(os.path.dirname(state_file), exist_ok=True)

        trail_state: dict[str, Any] = {}
        if os.path.exists(state_file):
            try:
                with open(state_file, "r", encoding="utf-8") as f:
                    trail_state = json.load(f)
            except (json.JSONDecodeError, OSError):
                trail_state = {}

        key = str(pid)
        prev = trail_state.get(key, {})
        best_pips = max(prev.get("best_pips", pips), pips)

        trail_state[key] = {
            "symbol": sym,
            "side": side,
            "entry": entry,
            "best_pips": best_pips,
            "updated": datetime.now().isoformat(),
        }
        with open(state_file, "w", encoding="utf-8") as f:
            json.dump(trail_state, f, indent=2, ensure_ascii=False)

        print(f"    -> Trailing activated! Best={best_pips:.1f}pips / Now={pips:.1f}pips")

        if (best_pips - pips) >= trail_dist:
            print(f"    {trail_dist}pips retraced -> Closing!")
            resp = close_order(pid, size, symbol=sym, position_side=side)
            resp_status = resp.get("status")
            ok = resp_status == 0 or resp_status == "0" or "data" in resp
            if ok:
                print(f"    Trail close OK (P&L locked: JPY{pnl})")
                # Log the close
                log_trade_close(sym, side, current, entry_price=entry)
                del trail_state[key]
                with open(state_file, "w", encoding="utf-8") as f:
                    json.dump(trail_state, f, indent=2, ensure_ascii=False)
            else:
                print(f"    Close FAILED: {_translate_error(resp)}")
        else:
            remaining = trail_dist - (best_pips - pips)
            print(f"    -> Hold (close if {remaining:.1f}pips more retrace)")


def cmd_close_all() -> None:
    """Close all open positions."""
    pos = get_positions()
    open_pos = _extract_positions(pos)
    if not open_pos:
        print("No positions to close")
        return

    print(f"Closing {len(open_pos)} positions:")
    for p in open_pos:
        pid = p.get("positionId")
        size = p.get("size", "0")
        sym = p.get("symbol", "USD_JPY")
        sd = p.get("side", "SELL")
        entry = float(p.get("price", 0))

        resp = close_order(pid, size, symbol=sym, position_side=sd)
        resp_status = resp.get("status")
        ok = resp_status == 0 or resp_status == "0" or "data" in resp
        status_text = "OK" if ok else _translate_error(resp)
        print(f"  {'OK' if ok else 'FAIL'} #{pid} {sym} {sd} {size}u -> {status_text}")

        # Log close
        t = get_ticker_for(sym)
        if t and ok:
            close_price = float(t.get("bid" if sd == "BUY" else "ask", entry))
            log_trade_close(sym, sd, close_price, entry_price=entry)


# ======================================================================
# Main
# ======================================================================
def build_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser."""
    p = argparse.ArgumentParser(description="GMO Coin FX Pipeline")
    p.add_argument(
        "cmd",
        choices=["status", "positions", "analyze", "trade",
                 "close-all", "close", "trail", "adjust-units"],
        help="Command to execute",
    )
    p.add_argument("--dry-run", action="store_true", help="Dry run (no order)")
    p.add_argument(
        "--units", type=int, default=None,
        help=f"Trade units (min={CONFIG['MIN_UNITS']}, default={CONFIG['DEFAULT_UNITS']})",
    )
    p.add_argument(
        "--symbol", type=str, default=None,
        help=f"Symbol (default: {CONFIG['TRADE_SYMBOL']})",
    )
    return p


def main() -> None:
    """Entry point."""
    parser = build_parser()
    args = parser.parse_args()

    if not API_KEY or not SECRET_KEY:
        print("WARNING: GMO_API_KEY / GMO_SECRET_KEY not set")
        print("  Example: $env:GMO_API_KEY='xxx'; $env:GMO_SECRET_KEY='yyy'")

    cmd_map: dict[str, callable] = {
        "status": lambda: cmd_status(),
        "positions": lambda: cmd_positions(),
        "analyze": lambda: cmd_analyze(symbol=args.symbol),
        "trade": lambda: cmd_trade(
            dry_run=args.dry_run,
            units=args.units,
            symbol=args.symbol,
        ),
        "close-all": lambda: cmd_close_all(),
        "close": lambda: cmd_close_all(),
        "trail": lambda: cmd_trail(),
        "adjust-units": lambda: cmd_adjust_units(),
    }

    handler = cmd_map.get(args.cmd)
    if handler:
        handler()


if __name__ == "__main__":
    main()
