import requests
import yfinance as yf
from datetime import datetime

TELEGRAM_TOKEN = "
9298949134:AAGrn_vG2FdrgG_4Cl3ZtBm1dn6aJ9csagY"
CHAT_ID = "7253847663"

def send_telegram(text):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    requests.post(url, json={"chat_id": CHAT_ID, "text": text}, timeout=20)

def analyze_pair(symbol, name):
    try:
        t = yf.Ticker(symbol)
        data = t.history(period="1mo", interval="1d", auto_adjust=False)
        if data is None or data.empty:
            return None
        data.columns = [c[0] if isinstance(c, tuple) else c for c in data.columns]
        high = float(data['High'].tail(50).max())
        low = float(data['Low'].tail(50).min())
        last = float(data['Close'].iloc[-1])
        diff = high - low
        if diff == 0:
            return None
        fib_618 = high - diff * 0.618
        fib_382 = high - diff * 0.382
        fib_786 = high - diff * 0.786
        sma = float(data['Close'].tail(20).mean())
        trend = "طالع ⬆️" if last > sma else "هابط ⬇️"
        if trend == "طالع ⬆️":
            action, entry, sl, tp1, tp2, tp3 = "شري BUY", fib_618, low - diff*0.02, fib_382, high, high + diff*0.5
        else:
            action, entry, sl, tp1, tp2, tp3 = "بيع SELL", fib_618, high + diff*0.02, fib_786, low, low - diff*0.5
        return {"name": name, "trend": trend, "price": round(last,2), "action": action, "entry": round(entry,2), "sl": round(sl,2), "tp1": round(tp1,2), "tp2": round(tp2,2), "tp3": round(tp3,2)}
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
        report += f"🎯 TP3: {sig['tp3']}\n\n"
    if n == 0:
        report += "ما قدرتش نجيب الأسعار دابا، نعاود من بعد.\n"
    report += "⚠️ مخاطرة 1% فقط."
    return report

if __name__ == "__main__":
    send_telegram(make_daily_report())
    print("تم ✅")