import os
import requests
import yfinance as yf
from datetime import datetime

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
CHAT_ID = os.environ.get("CHAT_ID")
CAPITAL = 1000  # bedel hna capital dyalek

def send_telegram(text):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    requests.post(url, json={"chat_id": CHAT_ID, "text": text}, timeout=20)

def get_4h_data(symbol):
    t = yf.Ticker(symbol)
    data = t.history(period="60d", interval="1h", auto_adjust=False)
    if data is None or data.empty:
        return None
    data.columns = [c[0] if isinstance(c, tuple) else c for c in data.columns]
    data_4h = data.resample("4h").agg({"Open":"first","High":"max","Low":"min","Close":"last"}).dropna()
    return data_4h

def analyze_pair(symbol, name):
    try:
        data = get_4h_data(symbol)
        if data is None or len(data) < 30:
            return None
        last = float(data['Close'].iloc[-1])
        high = float(data['High'].tail(30).max())
        low = float(data['Low'].tail(30).min())
        diff = high - low
        if diff == 0:
            return None
        atr = float((data['High'] - data['Low']).tail(14).mean())
        if atr == 0:
            atr = diff * 0.1
        fib_618 = high - diff * 0.618
        fib_382 = high - diff * 0.382
        fib_786 = high - diff * 0.786
        sma = float(data['Close'].tail(20).mean())
        trend = "طالع ⬆️" if last > sma else "هابط ⬇️"
        if trend == "طالع ⬆️":
            action, entry, sl, tp1, tp2, tp3 = "شري BUY", fib_618, fib_618 - atr*1.5, fib_382, high, high + atr*3
        else:
            action, entry, sl, tp1, tp2, tp3 = "بيع SELL", fib_618, fib_618 + atr*1.5, fib_786, low, low - atr*3
        risk_money = CAPITAL * 0.01
        sl_distance = abs(entry - sl)
        lot = round(risk_money / sl_distance, 2) if sl_distance > 0 else 0
        if "BTC" in name and lot > 0.05:
            lot = 0.01
        return {"name": name, "trend": trend, "price": round(last,2), "action": action, "entry": round(entry,2), "sl": round(sl,2), "tp1": round(tp1,2), "tp2": round(tp2,2), "tp3": round(tp3,2), "lot": lot}
    except Exception as e:
        print(f"Erreur {name}: {e}")
        return None

def make_daily_report():
    pairs = [("EURUSD=X", "EUR/USD"), ("GC=F", "GOLD"), ("BTC-USD", "BTC")]
    report = f"☀️ صباح الخير إبراهيم - تحليل اليوم {datetime.now().strftime('%d/%m/%Y')}\n\n"
    n = 0
    for sym, name in pairs:
        sig = analyze_pair(sym, name)
        if not sig:
            continue
        n += 1
        report += f"🔥 إشارة {n}/3 - {sig['name']} - {sig['price']}\n"
        report += f"الترند 4H: {sig['trend']}\n"
        report += f"✅ {sig['action']} من {sig['entry']}\n"
        report += f"⛔ ستوب: {sig['sl']}\n"
        report += f"🎯 TP1: {sig['tp1']}\n"
        report += f"🎯 TP2: {sig['tp2']}\n"
        report += f"🎯 TP3: {sig['tp3']}\n"
        report += f"📦 Lot: {sig['lot']} - risque 1% = {round(CAPITAL*0.01,2)}$\n\n"
    if n == 0:
        report += "ما قدرتش نجيب الأسعار دابا، نعاود من بعد.\n"
    report += "⚠️ مخاطرة 1% فقط."
    return report

if __name__ == "__main__":
    send_telegram(make_daily_report())
    print("تم ✅")