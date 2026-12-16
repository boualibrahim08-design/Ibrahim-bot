from flask import Flask
import requests
import yfinance as yf
from datetime import datetime

app = Flask(__name__)

TELEGRAM_TOKEN = "9298949134:AAG3Z8C6V2zCGDDnXesYw0sx_25vhgxaF1s"
CHAT_ID = "7253847663"

def send_telegram(text):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    requests.post(url, json={"chat_id": CHAT_ID, "text": text})

def analyze_pair(symbol, name):
    try:
        data = yf.download(symbol, period="5d", interval="4h", progress=False)
        high = float(data['High'].tail(50).max())
        low = float(data['Low'].tail(50).min())
        last = float(data['Close'].iloc[-1])
        diff = high - low
        fib_618 = high - diff * 0.618
        fib_382 = high - diff * 0.382
        sma = float(data['Close'].tail(20).mean())
        trend = "طالع"
        if last < sma:
            trend = "هابط"
        if trend == "طالع":
            action, entry, sl, tp1, tp2, tp3 = "شري BUY", fib_618, low - diff*0.02, fib_382, high, high + diff*0.5
        else:
            action, entry, sl, tp1, tp2, tp3 = "بيع SELL", fib_618, high + diff*0.02, fib_382, low, low - diff*0.5
        return {"name": name, "trend": trend, "price": round(last,2), "entry": round(entry,2), "sl": round(sl,2), "tp1": round(tp1,2), "tp2": round(tp2,2), "tp3": round(tp3,2)}
    except:
        return None

def make_daily_report():
    pairs = [("EURUSD=X", "EUR/USD"), ("GC=F", "GOLD"), ("BTC-USD", "BTC")]
    report = f"صباح الخير ابراهيم - تحليل اليوم {datetime.now().strftime('%d/%m/%Y')}\n\n"
    for i, (sym, name) in enumerate(pairs, 1):
        sig = analyze_pair(sym, name)
        if sig:
            report += f"اشارة {i}/3 - {sig['name']} - {sig['price']}\n"
            report += f"الترند: {sig['trend']}\n"
            report += f"{sig['action']} من {sig['entry']}\nستوب: {sig['sl']} | TP1: {sig['tp1']} | TP2: {sig['tp2']} | TP3: {sig['tp3']}\n\n"
    report += "مخاطرة 1% فقط."
    return report

@app.route('/send-signals')
def send_signals():
    send_telegram(make_daily_report())
    return "تم"

if __name__ == '__main__':
    app.run(port=5000)
