import os
import yfinance as yf
import pandas as pd
import requests
import io
from datetime import datetime

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("CHAT_ID")

def send_telegram(msg):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    requests.post(url, data={"chat_id": CHAT_ID, "text": msg})

def send_telegram_photo(photo_bytes, caption):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendPhoto"
    files = {"photo": ("chart.png", photo_bytes)}
    data = {"chat_id": CHAT_ID, "caption": caption}
    requests.post(url, files=files, data=data)

def get_rsi(prices, period=14):
    delta = prices.diff()
    gain = delta.where(delta > 0, 0).rolling(period).mean()
    loss = -delta.where(delta < 0, 0).rolling(period).mean()
    rs = gain / loss
    return (100 - (100 / (1 + rs))).iloc[-1]

PAIRS = [("EURUSD=X", "EUR/USD"), ("GC=F", "GOLD"), ("BTC-USD", "BTC"), ("YM=F", "US30"), ("NQ=F", "NAS100")]

# ===== Tswira bla matplotlib - b requests li 3ndek deja =====
def make_chart_no_matplotlib(df, name, entry, sl, tp1, tp2, simple=False):
    data = df.tail(50 if simple else 80).copy()
    closes = [round(float(x), 2) for x in data["Close"].tolist()]
    labels = [str(i) for i in range(len(closes))]
    ma20 = data["Close"].rolling(20).mean().tolist()
    ma20 = [round(float(x), 2) if pd.notna(x) else None for x in ma20]
    ma50 = data["Close"].rolling(50).mean().tolist()
    ma50 = [round(float(x), 2) if pd.notna(x) else None for x in ma50]

    # QuickChart - kaysayeb tswira men internet, bla ma tzid walo f requirements
    import json
    chart_config = {
        "type": "line",
        "data": {
            "labels": labels,
            "datasets": [
                {"label": "Prix", "data": closes, "borderColor": "black", "fill": False, "pointRadius": 0, "borderWidth": 2},
                {"label": "MA20", "data": ma20, "borderColor": "blue", "fill": False, "pointRadius": 0, "borderWidth": 1.5},
                {"label": "MA50", "data": ma50, "borderColor": "red", "fill": False, "pointRadius": 0, "borderWidth": 1.5},
            ]
        },
        "options": {
            "title": {"display": True, "text": f"{name} - Entry {entry} | SL {sl} | TP1 {tp1} | TP2 {tp2}"},
            "scales": {"yAxes": [{"ticks": {"beginAtZero": False}}]}
        }
    }
    url = f"https://quickchart.io/chart?c={requests.utils.quote(json.dumps(chart_config))}&w=800&h=400"
    r = requests.get(url, timeout=20)
    return io.BytesIO(r.content)

def check_pair(sym, name):
    df = yf.download(sym, period="5d", interval="15m", progress=False)
    if df.empty or len(df) < 60:
        return None
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)

    close = df["Close"].iloc[:-1]
    price = float(close.iloc[-1])
    ma20 = float(close.rolling(20).mean().iloc[-1])
    ma50 = float(close.rolling(50).mean().iloc[-1])
    rsi = float(get_rsi(close))
    atr = float((df["High"] - df["Low"]).rolling(14).mean().iloc[-1])
    vol = float(df["Volume"].iloc[-2])
    vol_avg = float(df["Volume"].rolling(20).mean().iloc[-2])
    prev_high = float(df["High"].iloc[-20:-1].max())

    score = 0
    reasons_ok = []
    if ma20 > ma50:
        score += 20
        reasons_ok.append("MA20 > MA50 ✅")
    if price > ma20 and price > ma50:
        score += 20
        reasons_ok.append("Prix fo9 MA20 w MA50 ✅")
    if 40 <= rsi <= 55: