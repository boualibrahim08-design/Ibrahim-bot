"""Ibrahim Bot — 24/7 H1 Trading Signal Scanner, Chart Generator & Trade Tracker.

Key improvements in this refactored edition:
- Typed dataclass configuration (`BotConfig`) loaded cleanly from environment variables.
- Structured logging with automatic redaction of `TELEGRAM_TOKEN` from error messages.
- Reused `requests.Session` with retry/backoff policy for Telegram, QuickChart, and ntfy.
- Per-run Yahoo Finance DataFrame cache so each symbol is downloaded at most once.
- Atomic state persistence (`tempfile` + `os.replace`) to prevent corrupt JSON files.
- HTML escaping (`html.escape`) and header sanitization for safe notification payloads.
- Configurable UTC rollover-hour filter (`BLOCKED_HOURS_UTC`, default `21,22`) based on
  live journal results where 21:00–22:59 UTC had low liquidity and heavy SL clusters.
- Full backward compatibility with `backtest.py` and `last_signals.json` / `dashboard.html`.
"""

from __future__ import annotations

import html
import io
import json
import logging
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import yfinance as yf

# ---------------------------------------------------------------------------
# Logging & Secret Redaction
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("ibrahim_bot")


def _parse_int_set(raw: str) -> frozenset[int]:
    """Parse a comma-separated list of integers (e.g. '21,22') safely."""
    values: set[int] = set()
    for token in raw.split(","):
        token = token.strip()
        if not token:
            continue
        try:
            values.add(int(token))
        except ValueError:
            logger.warning("Ignoring invalid integer in env config: %r", token)
    return frozenset(values)


@dataclass(frozen=True)
class BotConfig:
    telegram_token: Optional[str]
    chat_id: Optional[str]
    report_hour: int = 23
    state_file: str = "last_signals.json"
    min_score: int = 100
    max_daily_signals: int = 0  # 0 = unlimited
    ntfy_topic: str = "Brahim-24h-signal"
    cooldown_minutes: int = 120
    max_open_trades: int = 2
    timeframe: str = "1h"
    fetch_period: str = "30d"
    blocked_hours_utc: frozenset[int] = frozenset({21, 22})
    http_timeout_sec: int = 20
    chart_timeout_sec: int = 25
    max_closed_trades: int = 200
    risk_usd: int = 10


def load_config() -> BotConfig:
    """Load runtime configuration from environment variables with safe defaults."""
    return BotConfig(
        telegram_token=os.getenv("TELEGRAM_TOKEN"),
        chat_id=os.getenv("CHAT_ID"),
        report_hour=int(os.getenv("REPORT_HOUR", "23")),
        state_file=os.getenv("STATE_FILE", "last_signals.json"),
        min_score=int(os.getenv("MIN_SCORE", "100")),
        max_daily_signals=int(os.getenv("MAX_DAILY_SIGNALS", "0")),
        ntfy_topic=os.getenv("NTFY_TOPIC", "Brahim-24h-signal"),
        cooldown_minutes=int(os.getenv("COOLDOWN_MINUTES", "120")),
        max_open_trades=int(os.getenv("MAX_OPEN_TRADES", "2")),
        timeframe=os.getenv("TIMEFRAME", "1h"),
        fetch_period=os.getenv("FETCH_PERIOD", "30d"),
        blocked_hours_utc=_parse_int_set(os.getenv("BLOCKED_HOURS_UTC", "21,22")),
    )


CONFIG = load_config()

# Backward-compatible module-level constants used by backtest.py and tests.
TELEGRAM_TOKEN = CONFIG.telegram_token
CHAT_ID = CONFIG.chat_id
REPORT_HOUR = CONFIG.report_hour
STATE_FILE = CONFIG.state_file
MIN_SCORE = CONFIG.min_score
MAX_DAILY_SIGNALS = CONFIG.max_daily_signals
NTFY_TOPIC = CONFIG.ntfy_topic
COOLDOWN_MINUTES = CONFIG.cooldown_minutes
MAX_OPEN_TRADES = CONFIG.max_open_trades
TIMEFRAME = CONFIG.timeframe
FETCH_PERIOD = CONFIG.fetch_period
BLOCKED_HOURS_UTC = CONFIG.blocked_hours_utc
US_INDICES = frozenset({"US30", "US500", "NAS100"})

# (yahoo_symbol, display_name, price_decimals)
PAIRS: List[Tuple[str, str, int]] = [
    # Forex Majors
    ("EURUSD=X", "EUR/USD", 5),
    ("GBPUSD=X", "GBP/USD", 5),
    ("USDJPY=X", "USD/JPY", 3),
    ("AUDUSD=X", "AUD/USD", 5),
    ("USDCHF=X", "USD/CHF", 5),
    # Metals
    ("GC=F", "XAU/USD", 2),
    ("SI=F", "XAG/USD", 3),
    # US Indices
    ("NQ=F", "NAS100", 2),
    ("YM=F", "US30", 2),
    ("ES=F", "US500", 2),
]


def redact_token(text: str, token: Optional[str] = None) -> str:
    """Strip bot tokens from error strings so secrets never leak into CI logs."""
    active_token = token if token is not None else TELEGRAM_TOKEN
    if active_token and active_token in text:
        return text.replace(active_token, "***REDACTED***")
    return text


def _build_http_session() -> requests.Session:
    """Create a pooled HTTP session with exponential retry on transient failures."""
    session = requests.Session()
    retry = Retry(
        total=2,
        backoff_factor=0.6,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=("POST", "GET"),
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


_HTTP = _build_http_session()

# ---------------------------------------------------------------------------
# Notifications (Telegram & ntfy)
# ---------------------------------------------------------------------------


def send_telegram(msg: str, parse_mode: Optional[str] = None) -> bool:
    """Send a text message to Telegram without exposing bot credentials on errors."""
    if not TELEGRAM_TOKEN or not CHAT_ID:
        logger.error("TELEGRAM_TOKEN or CHAT_ID is missing from environment.")
        return False
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload: Dict[str, Any] = {"chat_id": CHAT_ID, "text": msg}
    if parse_mode:
        payload["parse_mode"] = parse_mode
    try:
        resp = _HTTP.post(url, data=payload, timeout=CONFIG.http_timeout_sec)
        resp.raise_for_status()
        return True
    except requests.RequestException as exc:
        logger.error("Telegram sendMessage error: %s", redact_token(str(exc)))
        return False


def send_telegram_photo(photo_bytes: Optional[io.BytesIO], caption: str) -> bool:
    """Send a PNG chart photo to Telegram, falling back to text if unavailable."""
    if not TELEGRAM_TOKEN or not CHAT_ID:
        logger.error("TELEGRAM_TOKEN or CHAT_ID is missing from environment.")
        return False
    if not photo_bytes:
        return send_telegram(caption)
    if hasattr(photo_bytes, "seek"):
        photo_bytes.seek(0)
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendPhoto"
    files = {"photo": ("chart.png", photo_bytes, "image/png")}
    data = {"chat_id": CHAT_ID, "caption": caption[:1024]}
    try:
        resp = _HTTP.post(url, files=files, data=data, timeout=30)
        resp.raise_for_status()
        return True
    except requests.RequestException as exc:
        logger.error("Telegram sendPhoto error: %s", redact_token(str(exc)))
        return False


def _sanitize_header_value(value: str) -> str:
    """Prevent CRLF header injection and ensure latin-1 compatibility for HTTP headers."""
    clean = value.replace("\r", " ").replace("\n", " ").strip()
    return clean.encode("utf-8").decode("latin-1", errors="ignore")


def send_ntfy(
    title: str,
    msg: str,
    priority: str = "high",
    tags: str = "chart_with_upwards_trend",
) -> bool:
    """Push a real-time alert to ntfy.sh with sanitized headers and topic validation."""
    topic = (NTFY_TOPIC or "").strip().strip("/")
    if not topic or "/" in topic or " " in topic:
        logger.debug("ntfy skipped (empty or invalid topic).")
        return False
    url = f"https://ntfy.sh/{topic}"
    headers = {
        "Title": _sanitize_header_value(title),
        "Priority": _sanitize_header_value(priority),
        "Tags": _sanitize_header_value(tags),
    }
    try:
        resp = _HTTP.post(url, data=msg.encode("utf-8"), headers=headers, timeout=15)
        resp.raise_for_status()
        return True
    except requests.RequestException as exc:
        logger.error("ntfy error: %s", exc)
        return False


# ---------------------------------------------------------------------------
# Atomic State Persistence
# ---------------------------------------------------------------------------


def load_state(path: Optional[str] = None) -> Dict[str, Any]:
    """Load persisted bot state safely; return empty dict if missing or corrupted."""
    target = path or STATE_FILE
    if not os.path.exists(target):
        return {}
    try:
        with open(target, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Failed to load state from %s (%s); starting fresh.", target, exc)
        return {}


def save_state(state: Dict[str, Any], path: Optional[str] = None) -> bool:
    """Persist state atomically via temp file + os.replace to avoid half-written JSON."""
    target = path or STATE_FILE
    directory = os.path.dirname(os.path.abspath(target)) or "."
    tmp_path: Optional[str] = None
    try:
        os.makedirs(directory, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=directory,
            prefix=".state_",
            suffix=".tmp",
            delete=False,
        ) as tmp:
            json.dump(state, tmp, indent=2, ensure_ascii=False)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp_path = tmp.name
        os.replace(tmp_path, target)
        return True
    except OSError as exc:
        logger.error("State save error for %s: %s", target, exc)
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        return False


# ---------------------------------------------------------------------------
# Market Data & Technical Indicators
# ---------------------------------------------------------------------------


def normalize_df(df: Optional[pd.DataFrame]) -> Optional[pd.DataFrame]:
    """Flatten MultiIndex columns returned by yfinance and drop incomplete OHLC rows."""
    if df is None or df.empty:
        return df
    out = df.copy()
    if isinstance(out.columns, pd.MultiIndex):
        out.columns = out.columns.get_level_values(0)
    return out.dropna(subset=["Close", "High", "Low"])


def fetch_ohlcv(
    sym: str,
    name: str,
    cache: Optional[Dict[str, Optional[pd.DataFrame]]] = None,
    period: Optional[str] = None,
    interval: Optional[str] = None,
) -> Optional[pd.DataFrame]:
    """Fetch normalized OHLCV data once per symbol per run using an optional dict cache."""
    if cache is not None and sym in cache:
        return cache[sym]
    try:
        raw_df = yf.download(sym, period=period or FETCH_PERIOD, interval=interval or TIMEFRAME, progress=False)
        norm = normalize_df(raw_df)
    except Exception as exc:
        logger.warning("yfinance error for %s (%s): %s", name, sym, exc)
        norm = None
    if cache is not None:
        cache[sym] = norm
    return norm


def get_rsi(prices: pd.Series, period: int = 14) -> float:
    """Compute simple RSI with safe zero-loss handling."""
    delta = prices.diff()
    gain = delta.clip(lower=0).rolling(period).mean()
    loss = (-delta.clip(upper=0)).rolling(period).mean()
    last_gain = float(gain.iloc[-1])
    last_loss = float(loss.iloc[-1])
    if pd.isna(last_gain) or pd.isna(last_loss):
        return float("nan")
    if last_loss == 0:
        return 100.0 if last_gain > 0 else 50.0
    rs = last_gain / last_loss
    return 100.0 - (100.0 / (1.0 + rs))


def get_atr(df: pd.DataFrame, period: int = 14) -> float:
    """Compute Average True Range (ATR) across High/Low/Previous Close."""
    prev_close = df["Close"].shift(1)
    true_range = pd.concat(
        [
            df["High"] - df["Low"],
            (df["High"] - prev_close).abs(),
            (df["Low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return float(true_range.rolling(period).mean().iloc[-1])


# ---------------------------------------------------------------------------
# Strategy Evaluation & Risk Guards
# ---------------------------------------------------------------------------


def is_blocked_hour_utc(candle_time_str: str, blocked_hours: Optional[frozenset[int]] = None) -> bool:
    """Return True when a candle closes during configured low-liquidity rollover hours."""
    hours = BLOCKED_HOURS_UTC if blocked_hours is None else blocked_hours
    if not hours:
        return False
    try:
        dt = pd.to_datetime(candle_time_str, utc=True)
        return int(dt.hour) in hours
    except Exception:
        return False


def evaluate_signal(closed_df: Optional[pd.DataFrame], decimals: int = 2) -> Optional[Dict[str, Any]]:
    """Evaluate closed candles for a BUY or SELL setup with Forex zero-volume parity."""
    if closed_df is None or len(closed_df) < 55:
        return None

    close = closed_df["Close"]
    price = float(close.iloc[-1])
    ma20 = float(close.rolling(20).mean().iloc[-1])
    ma50 = float(close.rolling(50).mean().iloc[-1])
    rsi = float(get_rsi(close))
    atr = float(get_atr(closed_df))

    if any(pd.isna(v) for v in (ma20, ma50, rsi, atr)) or atr <= 0:
        return None

    # Exclude the signal candle itself so breakout/breakdown detection is mathematically valid.
    prev_high = float(closed_df["High"].iloc[-21:-1].max())
    prev_low = float(closed_df["Low"].iloc[-21:-1].min())

    has_volume = False
    vol = 0.0
    vol_avg = 0.0
    if "Volume" in closed_df.columns:
        vol_series = closed_df["Volume"].fillna(0)
        vol = float(vol_series.iloc[-1])
        vol_avg = float(vol_series.iloc[-21:-1].mean())
        has_volume = vol_avg > 0

    open_p = float(closed_df["Open"].iloc[-1])
    buy_confirm = (vol > vol_avg, "Volume tale3 ✅") if has_volume else (price > open_p, "Bougie khadra (Bullish confirmation) ✅")
    sell_confirm = (vol > vol_avg, "Volume tale3 ✅") if has_volume else (price < open_p, "Bougie 7amra (Bearish confirmation) ✅")

    buy_checks = [
        (ma20 > ma50, "MA20 > MA50 ✅"),
        (price > ma20 and price > ma50, "Prix fo9 MA20 w MA50 ✅"),
        (45 <= rsi <= 68, f"RSI mzyan l BUY ({round(rsi, 1)}) ✅"),
        (price > prev_high, "Kser High (Breakout) ✅"),
        buy_confirm,
    ]
    sell_checks = [
        (ma20 < ma50, "MA20 < MA50 ✅"),
        (price < ma20 and price < ma50, "Prix t7t MA20 w MA50 ✅"),
        (32 <= rsi <= 55, f"RSI mzyan l SELL ({round(rsi, 1)}) ✅"),
        (price < prev_low, "Kser Low (Breakdown) ✅"),
        sell_confirm,
    ]

    buy_ok = [text for ok, text in buy_checks if ok]
    sell_ok = [text for ok, text in sell_checks if ok]
    buy_score = round((len(buy_ok) / len(buy_checks)) * 100)
    sell_score = round((len(sell_ok) / len(sell_checks)) * 100)

    if buy_score >= sell_score:
        direction, score, reasons_ok = "BUY", buy_score, buy_ok
    else:
        direction, score, reasons_ok = "SELL", sell_score, sell_ok

    if score < MIN_SCORE:
        return None

    sign = 1.0 if direction == "BUY" else -1.0
    entry = round(price, decimals)
    sl = round(price - sign * atr * 1.5, decimals)
    tp1 = round(price + sign * atr * 1.5, decimals)
    tp2 = round(price + sign * atr * 3.0, decimals)

    return {
        "direction": direction,
        "score": score,
        "entry": entry,
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "rsi": round(rsi, 1),
        "ma20": round(ma20, decimals),
        "ma50": round(ma50, decimals),
        "reasons_ok": reasons_ok,
        "candle_time": str(closed_df.index[-1]),
        "has_volume": has_volume,
    }


def _can_open_trade(sym: str, name: str, state: Dict[str, Any], candle_time_str: str) -> bool:
    """Enforce no-stacking, US index correlation cap, per-pair cooldown, and rollover filter."""
    # Rule 0: Skip configured low-liquidity rollover hours (UTC).
    if is_blocked_hour_utc(candle_time_str):
        logger.info("%s: rollover hour blocked (%s) — skip.", name, candle_time_str)
        return False

    open_trades = state.get("_open_trades", [])

    # Rule 0.5: Global cap on concurrent open trades across all markets.
    active_open = [t for t in open_trades if not t.get("closed")]
    if MAX_OPEN_TRADES > 0 and len(active_open) >= MAX_OPEN_TRADES:
        logger.info("%s: max open trades reached (%d/%d) — skip.", name, len(active_open), MAX_OPEN_TRADES)
        return False

    # Rule 1: Never stack two open trades on the same pair.
    if any(t.get("sym") == sym and not t.get("closed") for t in open_trades):
        logger.info("%s: deja 3ndna saf9a maftou7a — skip.", name)
        return False

    # Rule 2: Max 1 open trade across correlated US indices (US30 / US500 / NAS100).
    if name in US_INDICES and any(
        t.get("name") in US_INDICES and not t.get("closed") for t in open_trades
    ):
        logger.info("%s: deja 3ndna saf9a maftou7a f US Indices — skip.", name)
        return False

    # Rule 3: Cooldown per pair to prevent repeated chop re-entries.
    last_ts_str = state.get("_last_open_ts", {}).get(sym)
    if last_ts_str and COOLDOWN_MINUTES > 0:
        try:
            last_dt = pd.to_datetime(last_ts_str, utc=True)
            cur_dt = pd.to_datetime(candle_time_str, utc=True)
            diff_min = (cur_dt - last_dt).total_seconds() / 60.0
            if 0 <= diff_min < COOLDOWN_MINUTES:
                logger.info("%s: cooldown (%d/%dm) — skip.", name, int(diff_min), COOLDOWN_MINUTES)
                return False
        except Exception:
            pass
    return True


# ---------------------------------------------------------------------------
# MT5-Style Chart Rendering (QuickChart v3 + Fallback Line Chart)
# ---------------------------------------------------------------------------


def _post_quickchart(payload: Dict[str, Any], name: str, label: str) -> Optional[io.BytesIO]:
    try:
        resp = _HTTP.post(
            "https://quickchart.io/chart",
            json=payload,
            timeout=CONFIG.chart_timeout_sec,
        )
        resp.raise_for_status()
        return io.BytesIO(resp.content)
    except requests.RequestException as exc:
        logger.warning("QuickChart %s error for %s: %s", label, name, exc)
        return None


def make_chart_no_matplotlib(
    df: pd.DataFrame,
    name: str,
    direction: str,
    entry: float,
    sl: float,
    tp1: float,
    tp2: float,
    decimals: int = 2,
    simple: bool = False,
) -> Optional[io.BytesIO]:
    """Render an MT5-style dark candlestick chart with MA20/MA50 and Entry/SL/TP lines."""
    # Compute MAs on the full frame BEFORE slicing so MA50 renders cleanly on 50-candle zoom.
    full = df.copy()
    full["MA20"] = full["Close"].rolling(20).mean()
    full["MA50"] = full["Close"].rolling(50).mean()
    data = full.tail(50 if simple else 80).copy()

    base_ms = 1_700_000_000_000
    step_ms = 60 * 60 * 1000 if TIMEFRAME == "1h" else 15 * 60 * 1000  # Remove weekend gaps like MT5.
    candles: List[Dict[str, Any]] = []
    ma20_pts: List[Dict[str, Any]] = []
    ma50_pts: List[Dict[str, Any]] = []
    labels: List[str] = []

    for i, (idx, row) in enumerate(data.iterrows()):
        x_val = base_ms + i * step_ms
        labels.append(idx.strftime("%d %H:%M") if hasattr(idx, "strftime") else str(i))
        candles.append({
            "x": x_val,
            "o": round(float(row["Open"]), decimals),
            "h": round(float(row["High"]), decimals),
            "l": round(float(row["Low"]), decimals),
            "c": round(float(row["Close"]), decimals),
        })
        if pd.notna(row["MA20"]):
            ma20_pts.append({"x": x_val, "y": round(float(row["MA20"]), decimals)})
        if pd.notna(row["MA50"]):
            ma50_pts.append({"x": x_val, "y": round(float(row["MA50"]), decimals)})

    x_first = base_ms
    x_last = base_ms + max(0, len(data) - 1) * step_ms

    def hline(label: str, value: float, color: str, dash: List[int]) -> Dict[str, Any]:
        return {
            "type": "line",
            "label": label,
            "data": [{"x": x_first, "y": value}, {"x": x_last, "y": value}],
            "borderColor": color,
            "borderDash": dash,
            "fill": False,
            "pointRadius": 0,
            "borderWidth": 1.5,
        }

    chart_config = {
        "type": "candlestick",
        "data": {
            "datasets": [
                {
                    "type": "candlestick",
                    "label": name,
                    "data": candles,
                    "color": {"up": "#00c853", "down": "#ff1744", "unchanged": "#9ca3af"},
                    "borderColor": {"up": "#00c853", "down": "#ff1744", "unchanged": "#9ca3af"},
                },
                {"type": "line", "label": "MA20", "data": ma20_pts, "borderColor": "#2962ff", "fill": False, "pointRadius": 0, "borderWidth": 1.8},
                {"type": "line", "label": "MA50", "data": ma50_pts, "borderColor": "#ff9800", "fill": False, "pointRadius": 0, "borderWidth": 1.8},
                hline(f"Entry {entry}", entry, "#cbd5e1", [5, 5]),
                hline(f"SL {sl}", sl, "#ff5252", [6, 4]),
                hline(f"TP1 {tp1}", tp1, "#00e676", [6, 4]),
                hline(f"TP2 {tp2}", tp2, "#00b0ff", [3, 3]),
            ]
        },
        "options": {
            "plugins": {
                "title": {
                    "display": True,
                    "text": f"{name} {TIMEFRAME.upper()} [{direction}]  |  Entry: {entry}  SL: {sl}  TP1: {tp1}  TP2: {tp2}",
                    "color": "#e5e7eb",
                    "font": {"size": 14, "weight": "bold"},
                },
                "legend": {"labels": {"color": "#cbd5e1", "boxWidth": 14, "font": {"size": 11}}},
            },
            "scales": {
                "x": {"type": "timeseries", "grid": {"color": "#1f2937"}, "ticks": {"color": "#9ca3af", "display": False}},
                "y": {"position": "right", "grid": {"color": "#1f2937"}, "ticks": {"color": "#cbd5e1"}},
            },
        },
    }

    img = _post_quickchart(
        {"version": "3", "width": 900, "height": 500, "backgroundColor": "#131722", "chart": chart_config},
        name,
        "candlestick",
    )
    if img is not None:
        return img

    # Fallback dark line chart ensures Telegram still receives a visual if v3 plugin fails.
    fallback_config = {
        "type": "line",
        "data": {
            "labels": labels,
            "datasets": [
                {"label": "Prix", "data": [round(float(x), decimals) for x in data["Close"].tolist()], "borderColor": "#00e676", "fill": False, "pointRadius": 0, "borderWidth": 2},
                {"label": "MA20", "data": [round(float(x), decimals) if pd.notna(x) else None for x in data["MA20"].tolist()], "borderColor": "#2962ff", "fill": False, "pointRadius": 0, "borderWidth": 1.6},
                {"label": "MA50", "data": [round(float(x), decimals) if pd.notna(x) else None for x in data["MA50"].tolist()], "borderColor": "#ff9800", "fill": False, "pointRadius": 0, "borderWidth": 1.6},
                {"label": f"Entry {entry}", "data": [entry] * len(labels), "borderColor": "#cbd5e1", "borderDash": [5, 5], "fill": False, "pointRadius": 0, "borderWidth": 1.5},
                {"label": f"SL {sl}", "data": [sl] * len(labels), "borderColor": "#ff5252", "borderDash": [6, 4], "fill": False, "pointRadius": 0, "borderWidth": 1.5},
                {"label": f"TP1 {tp1}", "data": [tp1] * len(labels), "borderColor": "#00e676", "borderDash": [6, 4], "fill": False, "pointRadius": 0, "borderWidth": 1.5},
                {"label": f"TP2 {tp2}", "data": [tp2] * len(labels), "borderColor": "#00b0ff", "borderDash": [3, 3], "fill": False, "pointRadius": 0, "borderWidth": 1.5},
            ],
        },
        "options": {
            "title": {"display": True, "text": f"{name} {TIMEFRAME.upper()} [{direction}] - Entry {entry} | SL {sl} | TP1 {tp1} | TP2 {tp2}", "fontColor": "#e5e7eb"},
            "legend": {"labels": {"fontColor": "#cbd5e1"}},
            "scales": {
                "yAxes": [{"position": "right", "gridLines": {"color": "#1f2937"}, "ticks": {"beginAtZero": False, "fontColor": "#cbd5e1"}}],
                "xAxes": [{"gridLines": {"color": "#1f2937"}, "ticks": {"maxTicksLimit": 8, "fontColor": "#9ca3af"}}],
            },
        },
    }
    return _post_quickchart(
        {"width": 900, "height": 500, "backgroundColor": "#131722", "chart": fallback_config},
        name,
        "fallback",
    )


# ---------------------------------------------------------------------------
# Signal Scanning, Daily Report & Open Trade Tracking
# ---------------------------------------------------------------------------


def _build_signal_message(name: str, sig: Dict[str, Any]) -> str:
    arrow = "🟢 BUY" if sig["direction"] == "BUY" else "🔴 SELL"
    now_str = datetime.now(timezone.utc).strftime("%H:%M")
    vol_note = "" if sig["has_volume"] else "\nℹ️ Forex: confirmation b bougie (5 chorot)"
    return (
        f"✅ SAF9A DKHLET - {name} [{TIMEFRAME.upper()}] ({arrow}) - {now_str} UTC\n\n"
        f"🔥 Score: {sig['score']}/100\n"
        f"👉 DKHOL DABA men: {sig['entry']}\n"
        f"⛔ SL: {sig['sl']}\n"
        f"🎯 TP1 (1:1): {sig['tp1']} | TP2 (1:2): {sig['tp2']}\n\n"
        f"--- 3LACH DKHOL? ---\n"
        + "\n".join(sig["reasons_ok"])
        + f"\n📊 MA20: {sig['ma20']} | MA50: {sig['ma50']} | RSI: {sig['rsi']}"
        + vol_note
        + "\n\n⚠️ 1% mkhatra fa9at | Chouf spread qbel dkhol"
    )


def check_pair(
    sym: str,
    name: str,
    decimals: int,
    state: Dict[str, Any],
    data_cache: Optional[Dict[str, Optional[pd.DataFrame]]] = None,
) -> Optional[Dict[str, Any]]:
    """Scan a single symbol on its last closed M15 candle and prepare alert payload."""
    df = fetch_ohlcv(sym, name, cache=data_cache)
    if df is None or len(df) < 60:
        return None

    closed_df = df.iloc[:-1].copy()
    sig = evaluate_signal(closed_df, decimals=decimals)
    if not sig:
        return None

    signal_key = f"{sig['direction']}|{sig['candle_time']}"
    if state.get(sym) == signal_key:
        logger.info("%s: signal %s deja tsift.", name, signal_key)
        return None
    if not _can_open_trade(sym, name, state, sig["candle_time"]):
        return None

    msg = _build_signal_message(name, sig)
    chart_real = make_chart_no_matplotlib(
        closed_df, name, sig["direction"], sig["entry"], sig["sl"], sig["tp1"], sig["tp2"], decimals=decimals, simple=False
    )
    chart_simple = make_chart_no_matplotlib(
        closed_df, name, sig["direction"], sig["entry"], sig["sl"], sig["tp1"], sig["tp2"], decimals=decimals, simple=True
    )

    return {
        "sym": sym,
        "name": name,
        "decimals": decimals,
        "direction": sig["direction"],
        "score": sig["score"],
        "reasons_ok": sig["reasons_ok"],
        "entry": sig["entry"],
        "sl": sig["sl"],
        "tp1": sig["tp1"],
        "tp2": sig["tp2"],
        "candle_time": sig["candle_time"],
        "signal_key": signal_key,
        "msg": msg,
        "chart_real": chart_real,
        "chart_simple": chart_simple,
    }


def _format_report_group(title: str, items: List[Dict[str, Any]]) -> str:
    if not items:
        return ""
    lines = [title]
    for i, item in enumerate(items, 1):
        safe_name = html.escape(str(item["name"]))
        lines.append(
            f"{i}. <b>{safe_name}</b> — Score <b>{item['score']}/100</b>\n"
            f"   • Entry: <code>{item['entry']}</code> | SL: <code>{item['sl']}</code>\n"
            f"   • TP1: <code>{item['tp1']}</code> | TP2: <code>{item['tp2']}</code>\n"
            f"   • Wa9t: {html.escape(str(item['time_short']))}"
        )
    return "\n\n".join(lines)


def _build_chart_caption(item: Dict[str, Any]) -> str:
    arrow = "🟢 BUY" if item["direction"] == "BUY" else "🔴 SELL"
    vol_note = "" if item["has_volume"] else "\nℹ️ Volume ma kaynch f Yahoo l had pair"
    return (
        f"📊 {item['name']} ({arrow}) — {item['time_short']}\n"
        f"🔥 Score: {item['score']}/100\n"
        f"👉 Entry: {item['entry']} | ⛔ SL: {item['sl']}\n"
        f"🎯 TP1 (1:1): {item['tp1']} | TP2 (1:2): {item['tp2']}\n\n"
        f"--- 3LACH DKHOL? ---\n"
        + "\n".join(item["reasons_ok"])
        + f"\n📊 MA20: {item['ma20']} | MA50: {item['ma50']} | RSI: {item['rsi']}"
        + vol_note
    )


def daily_report(
    state: Dict[str, Any],
    data_cache: Optional[Dict[str, Optional[pd.DataFrame]]] = None,
) -> Tuple[Optional[str], List[Dict[str, Any]]]:
    """Generate the once-per-day HTML summary report during REPORT_HOUR (00–14m UTC)."""
    now = datetime.now(timezone.utc)
    today_key = now.strftime("%Y-%m-%d")
    if now.hour != REPORT_HOUR or now.minute >= 15:
        return None, []
    if state.get("_last_report_date") == today_key:
        logger.info("Rapport dyal lyouma deja tsift.")
        return None, []

    buys: List[Dict[str, Any]] = []
    sells: List[Dict[str, Any]] = []
    no_signal: List[str] = []
    charts: List[Dict[str, Any]] = []

    for sym, name, decimals in PAIRS:
        df = fetch_ohlcv(sym, name, cache=data_cache)
        if df is None or len(df) < 60:
            no_signal.append(name)
            continue

        closed_df = df.iloc[:-1].copy()
        lookback = 24 if TIMEFRAME == "1h" else 96
        start_idx = max(55, len(closed_df) - lookback)
        found = None
        found_idx = None
        for i in range(len(closed_df), start_idx, -1):
            sig = evaluate_signal(closed_df.iloc[:i], decimals=decimals)
            if sig:
                found = sig
                found_idx = i
                break

        if found and found_idx is not None:
            idx_ts = closed_df.index[found_idx - 1]
            time_short = idx_ts.strftime("%H:%M") if hasattr(idx_ts, "strftime") else found["candle_time"][11:16]
            entry_data = {
                "name": name,
                "direction": found["direction"],
                "score": found["score"],
                "entry": found["entry"],
                "sl": found["sl"],
                "tp1": found["tp1"],
                "tp2": found["tp2"],
                "rsi": found["rsi"],
                "ma20": found["ma20"],
                "ma50": found["ma50"],
                "reasons_ok": found["reasons_ok"],
                "has_volume": found["has_volume"],
                "time_short": time_short,
            }
            (buys if found["direction"] == "BUY" else sells).append(entry_data)
            chart_img = make_chart_no_matplotlib(
                closed_df.iloc[:found_idx],
                name,
                found["direction"],
                found["entry"],
                found["sl"],
                found["tp1"],
                found["tp2"],
                decimals=decimals,
                simple=False,
            )
            charts.append({"photo": chart_img, "caption": _build_chart_caption(entry_data)})
        else:
            no_signal.append(name)

    buys.sort(key=lambda x: x["score"], reverse=True)
    sells.sort(key=lambda x: x["score"], reverse=True)

    total = len(buys) + len(sells)
    date_str = now.strftime("%d/%m/%Y")
    if total == 0:
        return (
            f"📊 <b>RAPPORT DYAL LYOUMA</b>\n📅 {date_str}\n\n"
            f"⛔ Ma bant 7ta saf9a 9wiya ({MIN_SCORE}+) lyouma.\n"
            f"L bot b9a 7adi l sou9, walakin l chorot ma tjm3och.\n\n"
            f"<i>Gheda inchaalah 7sen.</i>",
            [],
        )

    sections = [
        f"📊 <b>RAPPORT DYAL LYOUMA</b>\n📅 {date_str}",
        f"📌 <b>L'kholasa:</b> {total}/{len(PAIRS)} pairs (🟢 {len(buys)} BUY | 🔴 {len(sells)} SELL)",
    ]
    if buys:
        sections.append(_format_report_group("🟢 <b>BUY (Chra)</b>", buys))
    if sells:
        sections.append(_format_report_group("🔴 <b>SELL (Bi3)</b>", sells))
    if no_signal:
        sections.append(f"⚪ <b>Bla signal:</b> {html.escape(', '.join(no_signal))}")
    sections.append(
        "⚠️ <i>9eleb l saf9at f MT5 wach drbo TP wla SL.</i>\n"
        "📸 Tssawer d'chart + char7 jayin t7t had l'message."
    )
    return "\n\n".join(sections), charts


def _record_closed_trade(state: Dict[str, Any], trade: Dict[str, Any], result: str, hit_idx: Any) -> None:
    closed = state.setdefault("_closed_trades", [])
    if any(t.get("id") == trade.get("id") for t in closed):
        return
    # TP1 assumes realistic 0.5R partial close + BE (+$5 when 1R=$10).
    pnl = CONFIG.risk_usd * 2 if result == "TP2" else CONFIG.risk_usd * 0.5 if result == "TP1" else -CONFIG.risk_usd
    date_str = hit_idx.strftime("%Y-%m-%d") if hasattr(hit_idx, "strftime") else str(hit_idx)[:10]
    hour_val = int(hit_idx.hour) if hasattr(hit_idx, "hour") else 0
    closed.append({
        "id": trade.get("id"),
        "date": date_str,
        "hour": hour_val,
        "pair": trade.get("name"),
        "direction": trade.get("direction"),
        "score": trade.get("score", 80),
        "result": result,
        "riskUsd": CONFIG.risk_usd,
        "pnl": pnl,
        "entry": trade.get("entry"),
        "sl": trade.get("sl"),
        "tp1": trade.get("tp1"),
        "tp2": trade.get("tp2"),
        "reasons_ok": trade.get("reasons_ok", []),
        "notes": " | ".join(trade.get("reasons_ok", [])),
    })
    if len(closed) > CONFIG.max_closed_trades:
        state["_closed_trades"] = closed[-CONFIG.max_closed_trades:]


def check_open_trades(
    state: Dict[str, Any],
    data_cache: Optional[Dict[str, Optional[pd.DataFrame]]] = None,
) -> bool:
    """Monitor open trades for TP1 (Break-Even advice), TP2 (+2R), and SL (-1R / TP1)."""
    open_trades = state.get("_open_trades", [])
    if not open_trades:
        return False

    cache = data_cache if data_cache is not None else {}
    changed = False
    still_open: List[Dict[str, Any]] = []

    for trade in open_trades:
        if trade.get("closed"):
            changed = True
            continue

        df = fetch_ohlcv(trade["sym"], trade["name"], cache=cache)
        if df is None or df.empty:
            still_open.append(trade)
            continue

        opened_at_str = str(trade["opened_at"])
        after_df = df[df.index.astype(str) > opened_at_str]
        if after_df.empty:
            still_open.append(trade)
            continue

        direction = trade["direction"]
        sl = float(trade["sl"])
        tp1 = float(trade["tp1"])
        tp2 = float(trade["tp2"])
        entry = trade["entry"]
        name = str(trade["name"])
        safe_name = html.escape(name)
        arrow = "🟢 BUY" if direction == "BUY" else "🔴 SELL"

        closed_now = False
        for idx, row in after_df.iterrows():
            high = float(row["High"])
            low = float(row["Low"])
            hit_time = idx.strftime("%H:%M") if hasattr(idx, "strftime") else str(idx)[11:16]

            if direction == "BUY":
                hit_sl, hit_tp2, hit_tp1 = low <= sl, high >= tp2, high >= tp1
            else:
                hit_sl, hit_tp2, hit_tp1 = high >= sl, low <= tp2, low <= tp1

            if hit_sl:
                result = "TP1" if trade.get("tp1_hit") else "SL"
                send_telegram(
                    f"⛔ <b>SL DREB — {safe_name} ({arrow})</b>\n\n"
                    f"• Entry: <code>{entry}</code>\n"
                    f"• SL: <code>{sl}</code>\n"
                    f"• Wa9t: {hit_time}",
                    parse_mode="HTML",
                )
                send_ntfy(
                    f"SL DREB - {name} ({direction})",
                    f"Entry: {entry} | SL: {sl} | Wa9t: {hit_time}",
                    priority="high",
                    tags="octagonal_sign",
                )
                _record_closed_trade(state, trade, result, idx)
                closed_now = True
                changed = True
                break

            if hit_tp2:
                send_telegram(
                    f"🔥 <b>TP2 DREB — {safe_name} ({arrow})</b>\n\n"
                    f"• Entry: <code>{entry}</code>\n"
                    f"• TP2 (1:2): <code>{tp2}</code>\n"
                    f"• Wa9t: {hit_time}\n\n"
                    f"🎉 Mabrouk! Saf9a salaat b rba7 kamil.",
                    parse_mode="HTML",
                )
                send_ntfy(
                    f"TP2 DREB - {name} ({direction})",
                    f"Entry: {entry} | TP2: {tp2} | Wa9t: {hit_time}",
                    priority="high",
                    tags="fire",
                )
                _record_closed_trade(state, trade, "TP2", idx)
                closed_now = True
                changed = True
                break

            if not trade.get("tp1_hit") and hit_tp1:
                send_telegram(
                    f"🎯 <b>TP1 DREB — {safe_name} ({arrow})</b>\n\n"
                    f"• Entry: <code>{entry}</code>\n"
                    f"• TP1 (1:1): <code>{tp1}</code>\n"
                    f"• Wa9t: {hit_time}\n\n"
                    f"💡 T9der tsadd nos l'lot o dir SL f Break-Even ({entry}).",
                    parse_mode="HTML",
                )
                send_ntfy(
                    f"TP1 DREB - {name} ({direction})",
                    f"Entry: {entry} | TP1: {tp1} | Wa9t: {hit_time} | Break-Even: {entry}",
                    priority="high",
                    tags="dart",
                )
                trade["tp1_hit"] = True
                changed = True

        if not closed_now:
            still_open.append(trade)

    if changed:
        state["_open_trades"] = still_open
    return changed


def _register_open_trade(state: Dict[str, Any], res: Dict[str, Any]) -> None:
    open_trades = state.setdefault("_open_trades", [])
    trade_id = f"{res['sym']}|{res['signal_key']}"
    if any(t.get("id") == trade_id for t in open_trades):
        return
    open_trades.append({
        "id": trade_id,
        "sym": res["sym"],
        "name": res["name"],
        "direction": res["direction"],
        "score": res["score"],
        "reasons_ok": res["reasons_ok"],
        "entry": res["entry"],
        "sl": res["sl"],
        "tp1": res["tp1"],
        "tp2": res["tp2"],
        "decimals": res["decimals"],
        "opened_at": res["candle_time"],
        "tp1_hit": False,
        "closed": False,
    })


def main() -> None:
    now_utc = datetime.now(timezone.utc)
    logger.info("Start check @ %s UTC (tf=%s, pairs=%d, min_score=%d, max_open=%d, cooldown=%dm, blocked_hours=%s)",
                now_utc.strftime("%Y-%m-%d %H:%M"), TIMEFRAME, len(PAIRS), MIN_SCORE, MAX_OPEN_TRADES, COOLDOWN_MINUTES, sorted(BLOCKED_HOURS_UTC))

    state = load_state()
    data_cache: Dict[str, Optional[pd.DataFrame]] = {}

    if check_open_trades(state, data_cache=data_cache):
        save_state(state)

    rep, rep_charts = daily_report(state, data_cache=data_cache)
    if rep:
        if send_telegram(rep, parse_mode="HTML"):
            send_ntfy(
                "RAPPORT DYAL LYOUMA",
                f"Wsselk rapport f Telegram ({len(rep_charts)} saf9a + chart).",
                priority="default",
                tags="bar_chart",
            )
            for item in rep_charts:
                send_telegram_photo(item["photo"], item["caption"])
            state["_last_report_date"] = now_utc.strftime("%Y-%m-%d")
            save_state(state)
            logger.info("Rapport sent (%d charts).", len(rep_charts))
    else:
        today_key = now_utc.strftime("%Y-%m-%d")
        if state.get("_daily_date") != today_key:
            state["_daily_date"] = today_key
            state["_daily_count"] = 0

        daily_count = int(state.get("_daily_count", 0))
        for sym, name, decimals in PAIRS:
            if MAX_DAILY_SIGNALS > 0 and daily_count >= MAX_DAILY_SIGNALS:
                logger.info("Reached daily limit (%d/%d).", daily_count, MAX_DAILY_SIGNALS)
                break
            res = check_pair(sym, name, decimals, state, data_cache=data_cache)
            if not res:
                continue
            ok1 = send_telegram_photo(res["chart_real"], res["msg"] + "\n\n📊 Tswira 1: 80 candles")
            ok2 = send_telegram_photo(
                res["chart_simple"], "📊 Tswira 2: Zoom 50 candles - Entry / SL / TP / MA20 / MA50"
            )
            if ok1 or ok2:
                send_ntfy(
                    f"{res['name']} - {res['direction']} ({res['entry']})",
                    f"SL: {res['sl']} | TP1: {res['tp1']} | TP2: {res['tp2']} — Chouf chart f Telegram.",
                    priority="urgent",
                    tags="rotating_light",
                )
                daily_count += 1
                state[res["sym"]] = res["signal_key"]
                state["_daily_count"] = daily_count
                state.setdefault("_last_open_ts", {})[res["sym"]] = res["candle_time"]
                _register_open_trade(state, res)
                save_state(state)

    logger.info("Tm ✅")


if __name__ == "__main__":
    main()