import os
import yfinance as yf
import pandas as pd
import requests
import io
import json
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

def make_chart_no_matplotlib(df, name, entry, sl, tp1, tp2, simple=False):
    data = df.tail(50 if simple else 80).copy()
    closes = [round(float(x), 2) for x in data["Close"].tolist()]
    labels = [str(i) for i in range(len(closes))]
    ma20_list = data["Close"].rolling(20).mean().tolist()
    ma20_list = [round(float(x), 2) if pd.notna(x) else None for x in ma20_list]
    ma50_list = data["Close"].rolling(50).mean().tolist()
    ma50_list = [round(float(x), 2) if pd.notna(x) else None for x in ma50_list]
    chart_config = {
        "type": "line",
        "data": {
            "labels": labels,
            "datasets": [
                {"label": "Prix", "data": closes, "borderColor": "black", "fill": False, "pointRadius": 0, "borderWidth": 2},
                {"label": "MA20", "data": ma20_list, "borderColor": "blue", "fill": False, "pointRadius": 0, "borderWidth": 1.5},
                {"label": "MA50", "data": ma50_list, "borderColor": "red", "fill": False, "pointRadius": 0, "borderWidth": 1.5}
            ]
        },
        "options": {"title": {"display": True, "text": f"{name} - Entry {entry} | SL {sl} | TP1 {tp1} | TP2 {tp2}"}, "scales": {"yAxes": [{"ticks": {"beginAtZero": False}}]}}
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
        score += 20
        reasons_ok.append(f"RSI mzyan {round(rsi,1)} ✅")
    if price > prev_high:
        score += 20
        reasons_ok.append("Kser High ✅")
    if vol > vol_avg:
        score += 20
        reasons_ok.append("Volume tale3 ✅")
    if score >= 90:
        entry = round(price, 2)
        sl = round(price - atr * 1.5, 2)
        tp1 = round(price + atr * 1.5, 2)
        tp2 = round(price + atr * 3, 2)
        msg = f"✅ SAF9A DKHLET - {name} - {datetime.now().strftime('%H:%M')}\n\n🔥 Saf9a 9wiya - Score: {score}/100\n👉 DKHOL DABA men: {entry}\n⛔ SL: {sl}\n🎯 TP1: {tp1} | TP2: {tp2}\n\n--- 3LACH DKHOL? ---\n" + "\n".join(reasons_ok) + "\n\n⚠️ 1% mkhatra fa9at"
        chart_real = make_chart_no_matplotlib(df, name, entry, sl, tp1, tp2, simple=False)
        chart_simple = make_chart_no_matplotlib(df, name, entry, sl, tp1, tp2, simple=True)
        return {"msg": msg, "chart_real": chart_real, "chart_simple": chart_simple}
    return None

def daily_report():
    if datetime.now().hour != 23:
        return None
    total = 0
    details = ""
    for sym, name in PAIRS:
        df = yf.download(sym, period="2d", interval="15m", progress=False)
        if df.empty or len(df) < 60:
            continue
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        found = False
        for i in range(len(df)-30, len(df)-1):
            close2 = df["Close"].iloc[:i+1]
            if len(close2) < 60:
                continue
            price2 = float(close2.iloc[-1])
            ma20_2 = float(close2.rolling(20).mean().iloc[-1])
            ma50_2 = float(close2.rolling(50).mean().iloc[-1])
            rsi2 = float(get_rsi(close2))
            if ma20_2 > ma50_2 and price2 > ma20_2 and price2 > ma50_2 and 40 <= rsi2 <= 55:
                found = True
                break
        if found:
            total += 1
            details += f"✅ {name} - Saf9a 9wiya DKHLET lyouma\n"
    if total == 0:
        return f"📊 RAPPORT DYAL LYOUMA - {datetime.now().strftime('%d/%m/%Y')}\n\n⛔ Lyouma ma bant 7ta saf9a 9wiya 90+\nL bot b9a 7adi 24/24, walakin l chorot ma tjm3och.\nGheda inchaalah 7sen."
    return f"📊 RAPPORT DYAL LYOUMA - {datetime.now().strftime('%d/%m/%Y')}\n\n🔥 Total saf9at li 3tak l bot: {total}\n\n{details}\n✅ Kolhom kano 90+ / 100\n⚠️ 9eleb l saf9at dyalek f MT5, wach drbo TP wla SL.\nGheda nbdaw jdid."

if __name__ == "__main__":
    # TEST - Kayssift msg bach n3erfo wach Telegram khdam
    send_telegram("TEST ✅ - Brahim Bot khdam - Ila wslek had l msg, rah Telegram m9ad 100%")
    rep = daily_report()
    if rep:
        send_telegram(rep)
        print("Rapport sent")
    else:
        for sym, name in PAIRS:
            res = check_pair(sym, name)
            if res:
                send_telegram_photo(res["chart_real"], res["msg"] + "\n\n📊 Tswira 1: 7a9i9ia")
                send_telegram_photo(res["chart_simple"], "📊 Tswira 2: Simple / Wemya - Entry / SL / TP / MA20 / MA50")
    print("Tm ✅")