import io
import json
import os
from datetime import datetime, timezone

import pandas as pd
import requests
import yfinance as yf

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("CHAT_ID")
REPORT_HOUR = int(os.getenv("REPORT_HOUR", "23"))
STATE_FILE = os.getenv("STATE_FILE", "last_signals.json")

# --- Strategy & Risk Settings (V3: H1 + Score 100) ---
TIMEFRAME = os.getenv("TIMEFRAME", "1h")  # "1h" (H1) or "15m" (M15)
DATA_PERIOD = os.getenv("DATA_PERIOD", "60d" if TIMEFRAME == "1h" else "5d")
MIN_SCORE = int(os.getenv("MIN_SCORE", "100"))
REQUIRE_BREAKOUT = os.getenv("REQUIRE_BREAKOUT", "1") == "1"
MAX_DAILY_SIGNALS = int(os.getenv("MAX_DAILY_SIGNALS", "0"))  # 0 = bla limite
MAX_OPEN_TRADES = int(os.getenv("MAX_OPEN_TRADES", "2"))
DAILY_LOSS_LIMIT_USD = float(os.getenv("DAILY_LOSS_LIMIT_USD", "-30"))  # Stop day at -3% (-$30)
COOLDOWN_MINUTES = int(os.getenv("COOLDOWN_MINUTES", "240" if TIMEFRAME == "1h" else "120"))
SESSION_FILTER_ENABLED = os.getenv("SESSION_FILTER_ENABLED", "1") == "1"
# Block low-liquidity / rollover hours (UTC): 21:00 -> 01:59
BLOCKED_HOURS_UTC = {
    int(h.strip())
    for h in os.getenv("BLOCKED_HOURS_UTC", "21,22,23,0,1").split(",")
    if h.strip().isdigit()
}
NTFY_TOPIC = os.getenv("NTFY_TOPIC", "Brahim-24h-signal")

US_INDICES = {"US30", "US500", "NAS100"}
METALS = {"XAU/USD", "XAG/USD"}

# (symbol, display_name, price_decimals)
PAIRS = [
    # Forex Majors & Best Cross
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


def _tf_label():
    return "H1" if TIMEFRAME == "1h" else TIMEFRAME.upper()


def _usd_exposure(name, direction):
    """Return 'LONG_USD', 'SHORT_USD', or None for USD correlation guard."""
    if not name or not direction:
        return None
    if name in {"EUR/USD", "GBP/USD", "AUD/USD"}:
        return "SHORT_USD" if direction == "BUY" else "LONG_USD"
    if name in {"USD/JPY", "USD/CHF"}:
        return "LONG_USD" if direction == "BUY" else "SHORT_USD"
    return None


def _is_blocked_session(candle_time_str):
    if not SESSION_FILTER_ENABLED or not BLOCKED_HOURS_UTC:
        return False
    try:
        dt = pd.to_datetime(candle_time_str, utc=True)
        return int(dt.hour) in BLOCKED_HOURS_UTC
    except Exception:
        return False


def _today_realized_pnl(state, candle_time_str):
    """Sum realized P&L of closed trades for the UTC date of candle_time_str."""
    try:
        today_str = pd.to_datetime(candle_time_str, utc=True).strftime("%Y-%m-%d")
    except Exception:
        today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    closed = state.get("_closed_trades", [])
    return sum(float(t.get("pnl", 0.0)) for t in closed if str(t.get("date", ""))[:10] == today_str)


def send_telegram(msg, parse_mode=None):
    if not TELEGRAM_TOKEN or not CHAT_ID:
        print("Error: TELEGRAM_TOKEN wla CHAT_ID ma m7totinch f env.")
        return False
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {"chat_id": CHAT_ID, "text": msg}
    if parse_mode:
        payload["parse_mode"] = parse_mode
    try:
        r = requests.post(url, data=payload, timeout=20)
        r.raise_for_status()
        return True
    except requests.RequestException as exc:
        print(f"Telegram sendMessage error: {exc}")
        return False


def send_telegram_photo(photo_bytes, caption):
    if not TELEGRAM_TOKEN or not CHAT_ID:
        print("Error: TELEGRAM_TOKEN wla CHAT_ID ma m7totinch f env.")
        return False
    if not photo_bytes:
        return send_telegram(caption)
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendPhoto"
    files = {"photo": ("chart.png", photo_bytes)}
    data = {"chat_id": CHAT_ID, "caption": caption[:1024]}
    try:
        r = requests.post(url, files=files, data=data, timeout=30)
        r.raise_for_status()
        return True
    except requests.RequestException as exc:
        print(f"Telegram sendPhoto error: {exc}")
        return False


def send_ntfy(title, msg, priority="high", tags="chart_with_upwards_trend"):
    if not NTFY_TOPIC:
        return False
    url = f"https://ntfy.sh/{NTFY_TOPIC}"
    headers = {
        "Title": title.encode("utf-8").decode("latin-1", errors="ignore"),
        "Priority": priority,
        "Tags": tags,
    }
    try:
        r = requests.post(url, data=msg.encode("utf-8"), headers=headers, timeout=15)
        r.raise_for_status()
        return True
    except requests.RequestException as exc:
        print(f"ntfy error: {exc}")
        return False


def load_state():
    if not os.path.exists(STATE_FILE):
        return {}
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(state):
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
    except OSError as exc:
        print(f"State save error: {exc}")


def normalize_df(df):
    if df is None or df.empty:
        return df
    if isinstance(df.columns, pd.MultiIndex):
        df = df.copy()
        df.columns = df.columns.get_level_values(0)
    return df.dropna(subset=["Close", "High", "Low"])


def get_rsi(prices, period=14):
    delta = prices.diff()
    gain = delta.clip(lower=0).rolling(period).mean()
    loss = (-delta.clip(upper=0)).rolling(period).mean()
    last_gain = float(gain.iloc[-1])
    last_loss = float(loss.iloc[-1])
    if last_loss == 0:
        return 100.0 if last_gain > 0 else 50.0
    rs = last_gain / last_loss
    return 100.0 - (100.0 / (1.0 + rs))


def get_atr(df, period=14):
    high = df["High"]
    low = df["Low"]
    prev_close = df["Close"].shift(1)
    tr = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return float(tr.rolling(period).mean().iloc[-1])


def evaluate_signal(closed_df, decimals=2):
    """Evaluate closed candles for a BUY or SELL setup with tighter filters."""
    if closed_df is None or len(closed_df) < 55:
        return None

    close = closed_df["Close"]
    price = float(close.iloc[-1])
    ma20 = float(close.rolling(20).mean().iloc[-1])
    ma50 = float(close.rolling(50).mean().iloc[-1])
    rsi = float(get_rsi(close))
    atr = float(get_atr(closed_df))

    if pd.isna(ma20) or pd.isna(ma50) or pd.isna(rsi) or pd.isna(atr) or atr <= 0:
        return None

    # Exclude the signal candle itself so a breakout is actually possible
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

    buy_breakout = price > prev_high
    sell_breakdown = price < prev_low

    # --- BUY conditions (tighter RSI: 50..65) ---
    buy_checks = [
        (ma20 > ma50, "MA20 > MA50 ✅"),
        (price > ma20 and price > ma50, "Prix fo9 MA20 w MA50 ✅"),
        (50 <= rsi <= 65, f"RSI mzyan l BUY ({round(rsi, 1)}) ✅"),
        (buy_breakout, "Kser High (Breakout) ✅"),
    ]
    if has_volume:
        buy_checks.append((vol > vol_avg, "Volume tale3 ✅"))
    else:
        open_p = float(closed_df["Open"].iloc[-1])
        buy_checks.append((price > open_p, "Bougie khadra (Bullish confirmation) ✅"))

    # --- SELL conditions (tighter RSI: 35..50) ---
    sell_checks = [
        (ma20 < ma50, "MA20 < MA50 ✅"),
        (price < ma20 and price < ma50, "Prix t7t MA20 w MA50 ✅"),
        (35 <= rsi <= 50, f"RSI mzyan l SELL ({round(rsi, 1)}) ✅"),
        (sell_breakdown, "Kser Low (Breakdown) ✅"),
    ]
    if has_volume:
        sell_checks.append((vol > vol_avg, "Volume tale3 ✅"))
    else:
        open_p = float(closed_df["Open"].iloc[-1])
        sell_checks.append((price < open_p, "Bougie 7amra (Bearish confirmation) ✅"))

    buy_ok = [text for ok, text in buy_checks if ok]
    sell_ok = [text for ok, text in sell_checks if ok]
    buy_score = round((len(buy_ok) / len(buy_checks)) * 100)
    sell_score = round((len(sell_ok) / len(sell_checks)) * 100)

    if buy_score >= sell_score:
        direction, score, reasons_ok = "BUY", buy_score, buy_ok
        has_breakout = buy_breakout
    else:
        direction, score, reasons_ok = "SELL", sell_score, sell_ok
        has_breakout = sell_breakdown

    if score < MIN_SCORE:
        return None
    if REQUIRE_BREAKOUT and not has_breakout:
        return None

    if direction == "BUY":
        entry = round(price, decimals)
        sl = round(price - atr * 1.5, decimals)
        tp1 = round(price + atr * 1.5, decimals)
        tp2 = round(price + atr * 3.0, decimals)
    else:
        entry = round(price, decimals)
        sl = round(price + atr * 1.5, decimals)
        tp1 = round(price - atr * 1.5, decimals)
        tp2 = round(price - atr * 3.0, decimals)

    candle_time = str(closed_df.index[-1])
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
        "candle_time": candle_time,
        "has_volume": has_volume,
    }


def make_chart_no_matplotlib(df, name, direction, entry, sl, tp1, tp2, decimals=2, simple=False):
    full = df.copy()
    full["MA20"] = full["Close"].rolling(20).mean()
    full["MA50"] = full["Close"].rolling(50).mean()
    data = full.tail(50 if simple else 80).copy()

    candles = []
    ma20_pts = []
    ma50_pts = []
    labels = []

    base_ms = 1700000000000
    step_ms = (60 if TIMEFRAME == "1h" else 15) * 60 * 1000
    tf_lbl = _tf_label()

    for i, (idx, row) in enumerate(data.iterrows()):
        x_val = base_ms + i * step_ms
        lbl = idx.strftime("%d %H:%M") if hasattr(idx, "strftime") else str(i)
        labels.append(lbl)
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

    def hline_dataset(label, value, color, dash):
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

    datasets = [
        {
            "type": "candlestick",
            "label": name,
            "data": candles,
            "color": {"up": "#00c853", "down": "#ff1744", "unchanged": "#9ca3af"},
            "borderColor": {"up": "#00c853", "down": "#ff1744", "unchanged": "#9ca3af"},
        },
        {
            "type": "line",
            "label": "MA20",
            "data": ma20_pts,
            "borderColor": "#2962ff",
            "fill": False,
            "pointRadius": 0,
            "borderWidth": 1.8,
        },
        {
            "type": "line",
            "label": "MA50",
            "data": ma50_pts,
            "borderColor": "#ff9800",
            "fill": False,
            "pointRadius": 0,
            "borderWidth": 1.8,
        },
        hline_dataset(f"Entry {entry}", entry, "#cbd5e1", [5, 5]),
        hline_dataset(f"SL {sl}", sl, "#ff5252", [6, 4]),
        hline_dataset(f"TP1 {tp1}", tp1, "#00e676", [6, 4]),
        hline_dataset(f"TP2 {tp2}", tp2, "#00b0ff", [3, 3]),
    ]

    chart_config = {
        "type": "candlestick",
        "data": {"datasets": datasets},
        "options": {
            "plugins": {
                "title": {
                    "display": True,
                    "text": f"{name} {tf_lbl} [{direction}]  |  Entry: {entry}  SL: {sl}  TP1: {tp1}  TP2: {tp2}",
                    "color": "#e5e7eb",
                    "font": {"size": 14, "weight": "bold"},
                },
                "legend": {
                    "labels": {"color": "#cbd5e1", "boxWidth": 14, "font": {"size": 11}},
                },
            },
            "scales": {
                "x": {
                    "type": "timeseries",
                    "grid": {"color": "#1f2937"},
                    "ticks": {"color": "#9ca3af", "display": False},
                },
                "y": {
                    "position": "right",
                    "grid": {"color": "#1f2937"},
                    "ticks": {"color": "#cbd5e1"},
                },
            },
        },
    }

    try:
        r = requests.post(
            "https://quickchart.io/chart",
            json={
                "version": "3",
                "width": 900,
                "height": 500,
                "backgroundColor": "#131722",
                "chart": chart_config,
            },
            timeout=25,
        )
        r.raise_for_status()
        return io.BytesIO(r.content)
    except requests.RequestException as exc:
        print(f"QuickChart MT5 candlestick error for {name}: {exc}")
        fallback_config = {
            "type": "line",
            "data": {
                "labels": labels,
                "datasets": [
                    {
                        "label": "Prix",
                        "data": [round(float(x), decimals) for x in data["Close"].tolist()],
                        "borderColor": "#00e676",
                        "fill": False,
                        "pointRadius": 0,
                        "borderWidth": 2,
                    },
                    {
                        "label": "MA20",
                        "data": [round(float(x), decimals) if pd.notna(x) else None for x in data["MA20"].tolist()],
                        "borderColor": "#2962ff",
                        "fill": False,
                        "pointRadius": 0,
                        "borderWidth": 1.6,
                    },
                    {
                        "label": "MA50",
                        "data": [round(float(x), decimals) if pd.notna(x) else None for x in data["MA50"].tolist()],
                        "borderColor": "#ff9800",
                        "fill": False,
                        "pointRadius": 0,
                        "borderWidth": 1.6,
                    },
                    {"label": f"Entry {entry}", "data": [entry] * len(labels), "borderColor": "#cbd5e1", "borderDash": [5, 5], "fill": False, "pointRadius": 0, "borderWidth": 1.5},
                    {"label": f"SL {sl}", "data": [sl] * len(labels), "borderColor": "#ff5252", "borderDash": [6, 4], "fill": False, "pointRadius": 0, "borderWidth": 1.5},
                    {"label": f"TP1 {tp1}", "data": [tp1] * len(labels), "borderColor": "#00e676", "borderDash": [6, 4], "fill": False, "pointRadius": 0, "borderWidth": 1.5},
                    {"label": f"TP2 {tp2}", "data": [tp2] * len(labels), "borderColor": "#00b0ff", "borderDash": [3, 3], "fill": False, "pointRadius": 0, "borderWidth": 1.5},
                ],
            },
            "options": {
                "title": {"display": True, "text": f"{name} {tf_lbl} [{direction}] - Entry {entry} | SL {sl} | TP1 {tp1} | TP2 {tp2}", "fontColor": "#e5e7eb"},
                "legend": {"labels": {"fontColor": "#cbd5e1"}},
                "scales": {
                    "yAxes": [{"position": "right", "gridLines": {"color": "#1f2937"}, "ticks": {"beginAtZero": False, "fontColor": "#cbd5e1"}}],
                    "xAxes": [{"gridLines": {"color": "#1f2937"}, "ticks": {"maxTicksLimit": 8, "fontColor": "#9ca3af"}}],
                },
            },
        }
        try:
            r2 = requests.post(
                "https://quickchart.io/chart",
                json={"width": 900, "height": 500, "backgroundColor": "#131722", "chart": fallback_config},
                timeout=25,
            )
            r2.raise_for_status()
            return io.BytesIO(r2.content)
        except requests.RequestException as exc2:
            print(f"QuickChart fallback error for {name}: {exc2}")
            return None


def _can_open_trade(sym, name, state, candle_time_str, direction=None):
    # Rule 0: Block low-liquidity / rollover session hours
    if _is_blocked_session(candle_time_str):
        print(f"{name}: session blocked (rollover/low liquidity) — skip.")
        return False

    # Rule 1: Daily loss limit (-$30 / -3%)
    if DAILY_LOSS_LIMIT_USD < 0:
        today_pnl = _today_realized_pnl(state, candle_time_str)
        if today_pnl <= DAILY_LOSS_LIMIT_USD:
            print(f"{name}: daily loss limit hit (${today_pnl:.2f} <= ${DAILY_LOSS_LIMIT_USD:.2f}) — skip.")
            return False

    open_trades = [t for t in state.get("_open_trades", []) if not t.get("closed")]

    # Rule 2: Global max open trades cap
    if MAX_OPEN_TRADES > 0 and len(open_trades) >= MAX_OPEN_TRADES:
        print(f"{name}: max open trades ({len(open_trades)}/{MAX_OPEN_TRADES}) — skip.")
        return False

    # Rule 3: Never stack two open trades on the same pair
    if any(t.get("sym") == sym for t in open_trades):
        print(f"{name}: deja 3ndna saf9a maftou7a — skip.")
        return False

    # Rule 4: Max 1 open trade across correlated US indices (US30 / US500 / NAS100)
    if name in US_INDICES and any(t.get("name") in US_INDICES for t in open_trades):
        print(f"{name}: deja 3ndna saf9a maftou7a f US Indices — skip.")
        return False

    # Rule 5: Max 1 open trade across correlated metals (XAU/USD / XAG/USD)
    if name in METALS and any(t.get("name") in METALS for t in open_trades):
        print(f"{name}: deja 3ndna saf9a maftou7a f Metals — skip.")
        return False

    # Rule 6: USD correlation guard — don't double-expose to same USD direction
    new_usd = _usd_exposure(name, direction)
    if new_usd:
        for t in open_trades:
            if _usd_exposure(t.get("name"), t.get("direction")) == new_usd:
                print(f"{name}: USD correlation ({new_usd}) m3a {t.get('name')} — skip.")
                return False

    # Rule 7: Cooldown per pair
    last_ts_str = state.get("_last_open_ts", {}).get(sym)
    if last_ts_str and COOLDOWN_MINUTES > 0:
        try:
            last_dt = pd.to_datetime(last_ts_str, utc=True)
            cur_dt = pd.to_datetime(candle_time_str, utc=True)
            diff_min = (cur_dt - last_dt).total_seconds() / 60.0
            if 0 <= diff_min < COOLDOWN_MINUTES:
                print(f"{name}: cooldown ({int(diff_min)}/{COOLDOWN_MINUTES}m) — skip.")
                return False
        except Exception:
            pass

    return True


def check_pair(sym, name, decimals, state):
    try:
        raw_df = yf.download(sym, period=DATA_PERIOD, interval=TIMEFRAME, progress=False)
    except Exception as exc:
        print(f"yfinance error for {name}: {exc}")
        return None

    df = normalize_df(raw_df)
    if df is None or len(df) < 60:
        return None

    # Use only closed candles to avoid repainting
    closed_df = df.iloc[:-1].copy()
    sig = evaluate_signal(closed_df, decimals=decimals)
    if not sig:
        return None

    signal_key = f"{sig['direction']}|{sig['candle_time']}"
    if state.get(sym) == signal_key:
        print(f"{name}: signal {signal_key} deja tsift.")
        return None
    if not _can_open_trade(sym, name, state, sig["candle_time"], direction=sig["direction"]):
        return None

    arrow = "🟢 BUY" if sig["direction"] == "BUY" else "🔴 SELL"
    now_str = datetime.now().strftime("%H:%M")
    vol_note = "" if sig["has_volume"] else "\nℹ️ Forex: confirmation b bougie (5 chorot)"
    msg = (
        f"✅ SAF9A DKHLET - {name} [{_tf_label()}] ({arrow}) - {now_str}\n\n"
        f"🔥 Score: {sig['score']}/100\n"
        f"👉 DKHOL DABA men: {sig['entry']}\n"
        f"⛔ SL: {sig['sl']}\n"
        f"🎯 TP1 (1:1): {sig['tp1']} | TP2 (1:2): {sig['tp2']}\n\n"
        f"--- 3LACH DKHOL? ---\n"
        + "\n".join(sig["reasons_ok"])
        + f"\n📊 MA20: {sig['ma20']} | MA50: {sig['ma50']} | RSI: {sig['rsi']}"
        + vol_note
        + "\n\n⚠️ 1% mkhatra fa9at"
    )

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


def _format_report_group(title, items):
    if not items:
        return ""
    lines = [title]
    for i, item in enumerate(items, 1):
        lines.append(
            f"{i}. <b>{item['name']}</b> — Score <b>{item['score']}/100</b>\n"
            f"   • Entry: <code>{item['entry']}</code> | SL: <code>{item['sl']}</code>\n"
            f"   • TP1: <code>{item['tp1']}</code> | TP2: <code>{item['tp2']}</code>\n"
            f"   • Wa9t: {item['time_short']}"
        )
    return "\n\n".join(lines)


def _build_chart_caption(item):
    arrow = "🟢 BUY" if item["direction"] == "BUY" else "🔴 SELL"
    vol_note = "" if item["has_volume"] else "\nℹ️ Volume ma kaynch f Yahoo l had pair"
    return (
        f"📊 {item['name']} [{_tf_label()}] ({arrow}) — {item['time_short']}\n"
        f"🔥 Score: {item['score']}/100\n"
        f"👉 Entry: {item['entry']} | ⛔ SL: {item['sl']}\n"
        f"🎯 TP1 (1:1): {item['tp1']} | TP2 (1:2): {item['tp2']}\n\n"
        f"--- 3LACH DKHOL? ---\n"
        + "\n".join(item["reasons_ok"])
        + f"\n📊 MA20: {item['ma20']} | MA50: {item['ma50']} | RSI: {item['rsi']}"
        + vol_note
    )


def daily_report(state):
    now = datetime.now()
    today_key = now.strftime("%Y-%m-%d")
    if now.hour != REPORT_HOUR or now.minute >= 15:
        return None, []
    if state.get("_last_report_date") == today_key:
        print("Rapport dyal lyouma deja tsift.")
        return None, []

    buys = []
    sells = []
    no_signal = []
    charts = []

    lookback_bars = 24 if TIMEFRAME == "1h" else 96

    for sym, name, decimals in PAIRS:
        try:
            raw_df = yf.download(sym, period=DATA_PERIOD, interval=TIMEFRAME, progress=False)
        except Exception as exc:
            print(f"yfinance error (report) for {name}: {exc}")
            no_signal.append(name)
            continue

        df = normalize_df(raw_df)
        if df is None or len(df) < 60:
            no_signal.append(name)
            continue

        closed_df = df.iloc[:-1].copy()
        start_idx = max(55, len(closed_df) - lookback_bars)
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
            if found["direction"] == "BUY":
                buys.append(entry_data)
            else:
                sells.append(entry_data)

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
        text = (
            f"📊 <b>RAPPORT DYAL LYOUMA [{_tf_label()}]</b>\n"
            f"📅 {date_str}\n\n"
            f"⛔ Ma bant 7ta saf9a 9wiya ({MIN_SCORE}+) lyouma.\n"
            f"L bot b9a 7adi l sou9, walakin l chorot ma tjm3och.\n\n"
            f"<i>Gheda inchaalah 7sen.</i>"
        )
        return text, []

    sections = [
        f"📊 <b>RAPPORT DYAL LYOUMA [{_tf_label()}]</b>\n📅 {date_str}",
        f"📌 <b>L'kholasa:</b> {total}/{len(PAIRS)} pairs (🟢 {len(buys)} BUY | 🔴 {len(sells)} SELL)",
    ]
    if buys:
        sections.append(_format_report_group("🟢 <b>BUY (Chra)</b>", buys))
    if sells:
        sections.append(_format_report_group("🔴 <b>SELL (Bi3)</b>", sells))
    if no_signal:
        sections.append(f"⚪ <b>Bla signal:</b> {', '.join(no_signal)}")
    sections.append("⚠️ <i>9eleb l saf9at f MT5 wach drbo TP wla SL.</i>\n📸 Tssawer d'chart + char7 jayin t7t had l'message.")

    return "\n\n".join(sections), charts


def _record_closed_trade(state, trade, result, hit_idx):
    closed = state.setdefault("_closed_trades", [])
    if any(t.get("id") == trade.get("id") for t in closed):
        return
    # TP1 = partial 50% closed at +1R (+$5) and rest stopped at Break-Even ($0) -> +$5
    pnl = 20 if result == "TP2" else 5 if result == "TP1" else -10
    date_str = hit_idx.strftime("%Y-%m-%d") if hasattr(hit_idx, "strftime") else str(hit_idx)[:10]
    hour_val = int(hit_idx.hour) if hasattr(hit_idx, "hour") else 0
    closed.append({
        "id": trade.get("id"),
        "date": date_str,
        "hour": hour_val,
        "pair": trade.get("name"),
        "direction": trade.get("direction"),
        "score": trade.get("score", MIN_SCORE),
        "result": result,
        "riskUsd": 10,
        "pnl": pnl,
        "entry": trade.get("entry"),
        "sl": trade.get("sl"),
        "tp1": trade.get("tp1"),
        "tp2": trade.get("tp2"),
        "reasons_ok": trade.get("reasons_ok", []),
        "notes": " | ".join(trade.get("reasons_ok", [])),
    })
    if len(closed) > 200:
        state["_closed_trades"] = closed[-200:]


def check_open_trades(state):
    open_trades = state.get("_open_trades", [])
    if not open_trades:
        return False

    changed = False
    still_open = []
    df_cache = {}

    for trade in open_trades:
        if trade.get("closed"):
            changed = True
            continue

        sym = trade["sym"]
        if sym not in df_cache:
            try:
                raw_df = yf.download(sym, period=DATA_PERIOD, interval=TIMEFRAME, progress=False)
                df_cache[sym] = normalize_df(raw_df)
            except Exception as exc:
                print(f"yfinance error (tracking) for {trade['name']}: {exc}")
                df_cache[sym] = None

        df = df_cache[sym]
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
        entry = float(trade["entry"])
        name = trade["name"]
        arrow = "🟢 BUY" if direction == "BUY" else "🔴 SELL"

        closed_now = False
        for idx, row in after_df.iterrows():
            high = float(row["High"])
            low = float(row["Low"])
            hit_time = idx.strftime("%H:%M") if hasattr(idx, "strftime") else str(idx)[11:16]

            if direction == "BUY":
                hit_sl = low <= sl
                hit_tp2 = high >= tp2
                hit_tp1 = high >= tp1
            else:
                hit_sl = high >= sl
                hit_tp2 = low <= tp2
                hit_tp1 = low <= tp1

            if hit_sl:
                is_be = bool(trade.get("tp1_hit"))
                if is_be:
                    send_telegram(
                        f"🟡 <b>BREAK-EVEN — {name} ({arrow})</b>\n\n"
                        f"• Entry / SL (BE): <code>{entry}</code>\n"
                        f"• Wa9t: {hit_time}\n"
                        f"✅ TP1 deja t-darb, b9at saf9a f Break-Even (+$5).",
                        parse_mode="HTML",
                    )
                    send_ntfy(
                        f"BREAK-EVEN - {name} ({direction})",
                        f"Entry/BE: {entry} | Wa9t: {hit_time}",
                        priority="default",
                        tags="shield",
                    )
                    _record_closed_trade(state, trade, "TP1", idx)
                else:
                    send_telegram(
                        f"⛔ <b>SL DREB — {name} ({arrow})</b>\n\n"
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
                    _record_closed_trade(state, trade, "SL", idx)
                closed_now = True
                changed = True
                break

            if hit_tp2:
                send_telegram(
                    f"🔥 <b>TP2 DREB — {name} ({arrow})</b>\n\n"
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
                    f"🎯 <b>TP1 DREB — {name} ({arrow})</b>\n\n"
                    f"• Entry: <code>{entry}</code>\n"
                    f"• TP1 (1:1): <code>{tp1}</code>\n"
                    f"• Wa9t: {hit_time}\n\n"
                    f"💡 T9der tsadd nos l'lot — SL t-7arrek automatiquement l Break-Even ({entry}).",
                    parse_mode="HTML",
                )
                send_ntfy(
                    f"TP1 DREB - {name} ({direction})",
                    f"Entry: {entry} | TP1: {tp1} | Wa9t: {hit_time} | Break-Even: {entry}",
                    priority="high",
                    tags="dart",
                )
                trade["tp1_hit"] = True
                trade["sl"] = entry
                sl = entry
                changed = True

        if not closed_now:
            still_open.append(trade)

    if changed:
        state["_open_trades"] = still_open
    return changed


if __name__ == "__main__":
    print(f"Start check [{_tf_label()} | Score>={MIN_SCORE}] @ {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
    state = load_state()
    if check_open_trades(state):
        save_state(state)
    rep, rep_charts = daily_report(state)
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
            state["_last_report_date"] = datetime.now().strftime("%Y-%m-%d")
            save_state(state)
            print(f"Rapport sent ({len(rep_charts)} charts)")
    else:
        today_key = datetime.now().strftime("%Y-%m-%d")
        if state.get("_daily_date") != today_key:
            state["_daily_date"] = today_key
            state["_daily_count"] = 0

        daily_count = int(state.get("_daily_count", 0))
        if MAX_DAILY_SIGNALS > 0 and daily_count >= MAX_DAILY_SIGNALS:
            print(f"Wsselna l limite dyal lyouma ({daily_count}/{MAX_DAILY_SIGNALS}).")
        else:
            for sym, name, decimals in PAIRS:
                if MAX_DAILY_SIGNALS > 0 and daily_count >= MAX_DAILY_SIGNALS:
                    print(f"Wsselna l limite dyal lyouma ({daily_count}/{MAX_DAILY_SIGNALS}).")
                    break
                res = check_pair(sym, name, decimals, state)
                if res:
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
                        open_trades = state.setdefault("_open_trades", [])
                        trade_id = f"{res['sym']}|{res['signal_key']}"
                        if not any(t.get("id") == trade_id for t in open_trades):
                            open_trades.append(
                                {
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
                                }
                            )
                        save_state(state)
    print("Tm ✅")
