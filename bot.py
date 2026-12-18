import os
import yfinance as yf
import pandas as pd
import requests

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")

CHAT_IDS = ["7253847663", "1482218980"]

def send_to_all(msg):
    url = "https://api.telegram.org/bot" + TELEGRAM_TOKEN + "/sendMessage"
    for chat_id in CHAT_IDS:
        requests.post(url, data={"chat_id": chat_id, "text": msg})

def get_rsi(prices, period=14):
    delta = prices.diff()
    gain = delta.where(delta > 0, 0).rolling(period).mean()
    loss = -delta.where(delta < 0, 0).rolling(period).mean()
    rs = gain / loss
    return (100 - (100 / (1 + rs))).iloc[-1]

PAIRS = [("EURUSD=X", "EUR/USD"), ("GC=F", "GOLD"), ("BTC-USD", "BTC"), ("^DJI", "US30"), ("^NDX", "NAS100")]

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
                msg = "DKHOL - " + name + " - " + str(round(price, 2)) + "\nRSI: " + str(round(rsi, 1)) + "\nPrix fo9 MA20 w MA50\nMkhatra 1% fa9at"
            else:
                msg = "MA DKHOLCH - " + name + " - " + str(round(price, 2)) + "\nRSI: " + str(round(rsi, 1)) + "\n\nBot kay9arar 3la 7sab ta7lil, walakin l9arar lakher dyalek.\nMkhatra 1% fa9at"
            send_to_all(msg)
        except Exception as e:
            print("Khatar:", name, e)

if __name__ == "__main__":
    check_all()
    send_to_all("TEST - Brahim Bot khdam - Ila wslek had l msg, rah Telegram m9ad 100%")
    print("Tm Brahim Bot - Bjoj")