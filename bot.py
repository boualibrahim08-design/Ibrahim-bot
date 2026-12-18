import os
import yfinance as yf
import pandas as pd
import numpy as np
import requests
from datetime import datetime

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("CHAT_ID")

def send_telegram(msg):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    data = {"chat_id": CHAT_ID, "text": msg}
    r = requests.post(url, data=data)
    print(r.text)

def get_rsi(prices, period=14):
    delta = prices.diff()
    gain = delta.where(delta > 0, 0).rolling(period).mean()
    loss = -delta.where(delta < 0, 0).rolling(period).mean()
    rs = gain / loss
    rsi = 100 - (100 / (1 + rs))
    return rsi.iloc[-1]

def get_data(sym):
    df = yf.download(sym, period="3mo", interval="1d", progress=False)
    if df.empty:
        return None
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    return df

def analyze_pair(sym, name):
    df = get_data(sym)
    if df is None or len(df) < 50:
        return None
    close = df["Close"]
    price = float(close.iloc[-1])
    ma20 = float(close.rolling(20).mean().iloc[-1])
    ma50 = float(close.rolling(50).mean().iloc[-1])
    rsi = float(get_rsi(close))
    atr = float((df["High"] - df["Low"]).rolling(14).mean().iloc[-1])
    if price > ma20 and price > ma50:
        trend = "SAA3ID"
        score = 70
    elif price < ma20 and price < ma50:
        trend = "HABET"
        score = 20
    else:
        trend = "3ARDI"
        score = 45
    if rsi < 30:
        score += 15
    elif rsi < 45:
        score += 10
    elif rsi > 70:
        score -= 20
    elif rsi > 60:
        score -= 10
    if score >= 65 and trend == "SAA3ID":
        decision = "DKHOL"
        action = "ACHAT"
        entry = round(price, 2)
        sl = round(price - atr * 1.5, 2)
        tp1 = round(price + atr * 1.5, 2)
        tp2 = round(price + atr * 3, 2)
        tp3 = round(price + atr * 4.5, 2)
        rr = "1:3"
        lot = 0.01
        reason = "Trend tale3 w RSI mzyan"
    elif score <= 30 or rsi > 72:
        decision = "KHROJ"
        action = "KHROJ"
        entry = round(price, 2)
        sl = 0
        tp1 = 0
        tp2 = 0
        tp3 = 0
        rr = "-"
        lot = 0
        reason = "Souk skhoun bzaf wla trend habet - khroj"
    else:
        decision = "MA DKHOLCH"
        action = "TSSENA"
        entry = round(price, 2)
        sl = 0
        tp1 = 0
        tp2 = 0
        tp3 = 0
        rr = "-"
        lot = 0
        reason = "Makanch signal wadeh - tsena"
    return {"name": name, "price": round(price, 2), "trend": trend, "rsi": round(rsi, 1), "score": score, "decision": decision, "action": action, "entry": entry, "sl": sl, "tp1": tp1, "tp2": tp2, "tp3": tp3, "rr": rr, "lot": lot, "reason": reason}

def make_daily_report():
    pairs = [("EURUSD=X", "EUR/USD"), ("GC=F", "GOLD"), ("BTC-USD", "BTC")]
    hour = datetime.now().hour
    titre = "Tقرير الصباح" if hour == 7 else f"مراقبة - {hour}:00"
    report = f"🤖 {titre} - {datetime.now().strftime('%d/%m/%Y %H:%M')}\n\n"
    for sym, name in pairs:
        sig = analyze_pair(sym, name)
        if not sig:
            continue
        if sig["decision"] == "DKHOL":
            report += f"✅ DKHOL - {sig['name']} - {sig['price']}\n"
            report += f"Trend: {sig['trend']} | RSI: {sig['rsi']} | Score: {sig['score']}/100 | R:R: {sig['rr']}\n"
            report += f"👉 {sig['action']} men {sig['entry']}\n⛔ Stop: {sig['sl']}\n🎯 TP1: {sig['tp1']} | TP2: {sig['tp2']} | TP3: {sig['tp3']}\n📦 Lot: {sig['lot']}\n\n"
        elif sig["decision"] == "KHROJ":
            report += f"🔴 KHROJ - {sig['name']} - {sig['price']} | RSI: {sig['rsi']}\n"
            report += f"⚠️ {sig['reason']}\n\n"
        else:
            report += f"⛔ MA DKHOLCH - {sig['name']} - {sig['price']} | RSI: {sig['rsi']}\n"
            report += f"3lach: {sig['reason']}\n\n"
    report += "⚠️ Bot kay9arar 3la 7sab ta7lil, walakin l9arar lakher dyalek. Mkhatra 1% fa9at."
    return report

if __name__ == "__main__":
    send_telegram(make_daily_report())
    print("Tm ✅")