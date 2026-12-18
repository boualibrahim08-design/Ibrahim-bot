import os
import yfinance as yf
import pandas as pd
import requests
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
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

# ===== Tswira 1: 7a9i9ia =====
def make_real_chart(df, name, entry, sl, tp1, tp2):
    data = df.tail(80).copy()
    plt.figure(figsize=(10, 5))
    plt.plot(data.index, data["Close"], label='Prix 7a9i9i', color='black', linewidth=1.8)
    plt.plot(data.index, data["Close"].rolling(20).mean(), label='MA20', color='blue', linewidth=1.2)
    plt.plot(data.index, data["Close"].rolling(50).mean(), label='MA50', color='red', linewidth=1.2)
    plt.axhline(entry, color='green', linestyle='--', linewidth=1.5, label=f'Entry {entry}')
    plt.axhline(tp1, color='green', linestyle=':', linewidth=1.2, label=f'TP1 {tp1}')
    plt.axhline(tp2, color='green', linestyle=':', linewidth=1, label=f'TP2 {tp2}')
    plt.axhline(sl, color='red', linestyle=':', linewidth=1.2, label=f'SL {sl}')
    plt.title(f'{name} - 15m - Prix 7a9i9i - Brahim Bot')
    plt.legend(fontsize=8, loc='upper left')
    plt.grid(alpha=0.3)
    plt.tight_layout()
    buf = io.BytesIO()
    plt.savefig(buf, format='png', dpi=150)
    buf.seek(0)
    plt.close()
    return buf

# ===== Tswira 2: Wemya / Simple - Khlinaha - Fiha Entry, SL, TP, MA20, MA50 =====
def make_simple_chart(df, name, entry, sl, tp1, tp2):
    data = df.tail(50).copy()
    plt.figure(figsize=(10, 4.5))
    plt.plot(data.index, data["Close"], label='GOLD Price', color='black', linewidth=2)
    plt.plot(data.index, data["Close"].rolling(20).mean(), label='MA20', color='blue', linewidth=1.5)
    plt.plot(data.index, data["Close"].rolling(50).mean(), label='MA50', color='red', linewidth=1.5)
    plt.axhline(entry, color='green', linestyle='--', linewidth=2, label=f'Entry {entry}')
    plt.axhline(tp1, color='green', linestyle=':', linewidth=1.5, label=f'TP {tp1}')
    plt.axhline(tp2, color='green', linestyle=':', linewidth=1.2, label=f'TP2 {tp2}')
    plt.axhline(sl, color='red', linestyle=':', linewidth=1.5, label=f'SL {sl}')
    plt.title(f'{name} - 15m - Simple - Brahim Bot')
    plt.legend(fontsize=