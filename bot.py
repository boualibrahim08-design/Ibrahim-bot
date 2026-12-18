import os
import yfinance as yf
import pandas as pd
import numpy as np
import requests
import json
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
        entry = round(price, 2)
        sl = round(price - atr * 1.5, 2)
        tp1 = round(price + atr * 1.5, 2)
        tp2 = round(price + atr * 3, 2)
        tp3 = round(price + atr * 4.5, 2)
    elif rsi > 72:
        decision = "KHROJ"
        entry = round(price, 2)
        sl = 0
        tp1 = 0
        tp2 = 0
        tp3 = 0
    else:
        decision = "MA DKHOLCH"
        entry = round(price, 2)
        sl = 0
        tp1 = 0
        tp2 = 0
        tp3 = 0
    return {"name": name, "sym": sym, "price": round(price, 2), "trend": trend, "rsi": round(rsi, 1), "score": score, "decision": decision, "entry": entry, "sl": sl, "tp1": tp1, "tp2": tp2, "tp3": tp3}

def check_old_signals():
    if not os.path.exists("signals.json"):
        return ""
    try:
        with open("signals.json", "r") as f:
            old = json.load(f)
    except:
        return ""
    if not old:
        return ""
    msg = "📊 RAPPORT 24H - Natija dyal l bare7:\n\n"
    wins = 0
    losses = 0
    for s in old:
        df = get_data(s["sym"])
        if df is None:
            continue
        now_price = float(df["Close"].iloc[-1])
        name = s["name"]
        if now_price >= s["tp1"] and s["tp1"] > 0:
            msg += f"🎉 MABROUK! {name} drb TP1! Dkhelti men {s['entry']} w wsel {now_price}\n"
            wins += 1
        elif now_price <= s["sl"] and s["sl"] > 0:
            msg += f"❌ {name} drb SL. Dkhelti men {s['entry']} w nzel l {now_price}\n"
            losses += 1
        else:
            msg += f"⏳ {name} mazal khdam - Dkhelti men {s['entry']}, daba {now_price}\n"
    msg += f"\n✅ RAB7IN: {wins} | ❌ KHASRIN: {losses}\n\n---\n\n"
    return msg

def make_daily_report():
    pairs = [("EURUSD=X", "EUR/USD"), ("GC=F", "GOLD"), ("BTC-USD", "BTC"), ("YM=F", "US30"), ("NQ=F", "NAS100")]
    hour = datetime.now().hour
    titre = "Tقرير الصباح - DKHOL T9IL" if hour == 7 else f"مراقبة لعشية - {hour}:00 - KHfIF"
    report = check_old_signals()
    report += f"🤖 {titre} - {datetime.now().strftime('%d/%m/%Y %H:%M')}\n\n"
    new_signals = []
    for sym, name in pairs:
        sig = analyze_pair(sym, name)
        if not sig:
            continue
        if sig["decision"] == "DKHOL":
            report += f"✅ DKHOL - {sig['name']} - {sig['price']}\n"
            report += f"Trend: {sig['trend']} | RSI: {sig['rsi']} | Score: {sig['score']}/100\n"
            report += f"👉 ACHAT men {sig['entry']}\n⛔ Stop: {sig['sl']}\n🎯 TP1: {sig['tp1']} | TP2: {sig['tp2']} | TP3: {sig['tp3']}\n\n"
            new_signals.append(sig)
        elif sig["decision"] == "KHROJ":
            report += f"🔴 KHROJ - {sig['name']} - {sig['price']} | RSI: {sig['rsi']}\n\n"
        else:
            report += f"⛔ MA DKHOLCH - {sig['name']} - {sig['price']} | RSI: {sig['rsi']}\n\n"
    with open("signals.json", "w") as f:
        json.dump(new_signals, f)
    report += "⚠️ Bot kay9arar 3la 7sab ta7lil, walakin l9arar lakher dyalek. Mkhatra 1% fa9at."
    return report

if __name__ == "__main__":
    send_telegram(make_daily_report())
    print("Tm ✅")