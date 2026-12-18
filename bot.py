import os
import yfinance as yf
import pandas as pd
import requests
from datetime import datetime

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")

# ===== BRAHIM BOT - BJOJ =====
CHAT_IDS = ["7253847663", "1482218980"]

def send_to_all(msg):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    for chat_id in CHAT_IDS:
        requests.post(url, data={"chat_id": chat_id, "text": msg})

def get_rsi(prices, period=14):
    delta = prices.diff()
    gain = delta.where(delta > 0, 0).rolling(period).mean()
    loss = -delta.where(delta < 0, 0).rolling(period).mean()
    rs = gain / loss
    return (100 - (100 / (1 + rs))).iloc[-1]

# PAIRS DYAL HAD L BOT - BHAL TSWIRA
PAIRS = [
    ("EURUSD=X", "EUR/USD"),
    ("GC=F", "GOLD"),
    ("BTC-USD", "BTC"),
    ("^DJI", "US30"),
    ("^NDX", "NAS100")
]

def check_all():
    for sym, name in PAIRS:
        try:
            df = yf.download(sym, period="2d", interval="15m", progress=False)
            if df.empty or len(df) < 30:
                continue
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
            close = df["Close"].iloc[:-1]
            price = float(close.iloc[-1])
            rsi = float(get_rsi(close))
            ma20 = float(close.rolling(20).mean().iloc[-1])
            ma50 = float(close.rolling(50).mean().iloc[-1])

            if rsi >= 40 and rsi <= 60 and price > ma20 and price > ma50:
                msg = f"🟢 DKHOL - {name} - {price:.2f}\nRSI: {rsi:.1f}\nPrix fo9 MA20 w MA50 ✅\n⚠️ Mkhatra 1% fa9at"
            else:
                msg = f"⛔ MA DKHOLCH - {name} - {price:.2f}\nRSI: {rsi:.1f}\n\n⚠️ Bot kay9arar 3la 7sab ta7lil, walakin l9arar lakher dyalek.\n⚠️ Mkhatra 1% fa9at - Ma tdkholch b flous li ma t9derch tkhsrhom"
            send_to_all(msg)
        except Exception as e:
            print(f"K