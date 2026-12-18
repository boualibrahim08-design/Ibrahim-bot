import os
import requests
import yfinance as yf
import numpy as np
from datetime import datetime

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
CHAT_ID = os.environ.get("CHAT_ID")
CAPITAL = 1000

def send_telegram(text):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    requests.post(url, json={"chat_id": CHAT_ID, "text": text}, timeout=20)

def calc_rsi(close, period=14):
    delta = close.diff()
    gain = delta.where(delta > 0, 0).rolling(period).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(period).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - (100 / (1 + rs))).fillna(50)

def get_4h_data(symbol):
    t = yf.Ticker(symbol)
    data = t.history(period="90d", interval="1h", auto_adjust=False)
    if data is None or data.empty:
        return None
    data.columns = [c[0] if isinstance(c, tuple) else c for c in data.columns]
    return data.resample("4h").agg({"Open":"first","High":"max","Low":"min","Close":"last","Volume":"sum"}).dropna()

def analyze_pair(symbol, name):
    try:
        data = get_4h_data(symbol)
        if data is None or len(data) < 60:
            return None
        close = data['Close']
        last = float(close.iloc[-1])
        prev_close = float(close.iloc[-2])
        ema50 = float(close.ewm(span=50).mean().iloc[-1])
        ema200 = float(close.ewm(span=200).mean().iloc[-1]) if len(close) >= 200 else ema50
        rsi = float(calc_rsi(close).iloc[-1])
        atr = float((data['High'] - data['Low']).tail(14).mean())
        if atr == 0:
            return None
        vol = data['Volume']
        vol_avg = float(vol.tail(20).mean()) if vol.sum() > 0 else 1
        vol_ok = float(vol.iloc[-1]) >= vol_avg * 0.7 if vol.sum() > 0 else True

        uptrend = last > ema50 and ema50 > ema200
        downtrend = last < ema50 and ema50 < ema200

        high = float(data['High'].tail(30).max())
        low = float(data['Low'].tail(30).min())
        diff = high - low
        fib_618 = high - diff * 0.618
        fib_382 = high - diff * 0.382
        fib_786 = high - diff * 0.786

        # --- KHROJ ---
        trend_broken_up = prev_close > ema50 and last < ema50
        trend_broken_down = prev_close < ema50 and last > ema50
        if trend_broken_up or trend_broken_down:
            return {"name": name, "decision": "KHROJ", "price": round(last,2), "rsi": round(rsi,1),
                    "reason": "الترند تكسر - خرج دابا و حمي الربح / قلل الخسارة", "entry": round(fib_618,2)}

        # --- MA DKHOLCH ---
        if not uptrend and not downtrend:
            return {"name": name, "decision": "MA_DKHOLCH", "price": round(last,2), "rsi": round(rsi,1), "reason": "Marché ranging - ما كاين ترند واضح"}
        if uptrend and rsi > 68:
            return {"name": name, "decision": "MA_DKHOLCH", "price": round(last,2), "rsi": round(rsi,1), "reason": f"RSI {round(rsi,1)} عالي - السوق عيان، تسنى التصحيح"}
        if downtrend and rsi < 32:
            return {"name": name, "decision": "MA_DKHOLCH", "price": round(last,2), "rsi": round(rsi,1), "reason": f"RSI {round(rsi,1)} هابط - السوق تحرق، تسنى الارتداد"}
        if not vol_ok:
            return {"name": name, "decision": "MA_DKHOLCH", "price": round(last,2), "rsi": round(rsi,1), "reason": "Volume ميت - السوق ناعس، ما تدخلش"}

        entry = fib_618
        if abs(last - entry) > atr * 2.5:
            return {"name": name, "decision": "MA_DKHOLCH", "price": round(last,2), "rsi": round(rsi,1), "reason": f"السعر بعيد على منطقة الدخول {round(entry,2)} - تسنى يرجع ليها"}

        # --- Score ---
        score = 50
        if uptrend or downtrend: score += 15
        if 45 <= rsi <= 60: score += 15
        elif 35 <= rsi <= 65: score += 8
        if vol_ok: score += 10
        if abs(last - entry) < atr * 0.8: score += 10
        score = min(score, 95)

        if score < 60:
            return {"name": name, "decision": "MA_DKHOLCH", "price": round(last,2), "rsi": round(rsi,1), "reason": f"Score ضعيف {score}/100 - ما يستاهلش المخاطرة"}

        if uptrend:
            action, sl, tp1, tp2, tp3, trend_txt = "شري BUY", entry - atr*1.5, fib_382, high, high + atr*3, "طالع ⬆️"
        else:
            action, sl, tp1, tp2, tp3, trend_txt = "بيع SELL", entry + atr*1.5, fib_786, low, low - atr*3, "هابط ⬇️"

        rr = abs(tp1 - entry) / abs(entry - sl) if abs(entry - sl) > 0 else 0
        if rr < 1.2:
            return {"name": name, "decision": "MA_DKHOLCH", "price": round(last,2), "rsi": round(rsi,1), "reason": f"Risk/Reward ضعيف {round(rr,2)}"}

        lot = round((CAPITAL * 0.01) / abs(entry - sl), 2) if abs(entry - sl) > 0 else 0
        if "BTC" in name: lot = 0.01
        elif "EUR" in name: lot = min(lot, 0.10)
        elif "GOLD" in name: lot = min(lot, 0.20)

        return {"name": name, "decision": "DKHOL", "price": round(last,2), "trend": trend_txt, "action": action,
                "entry": round(entry,2), "sl": round(sl,2), "tp1": round(tp1,2), "tp2": round(tp2,2), "tp3": round(tp3,2),
                "lot": lot, "rsi": round(rsi,1), "score": score, "rr": round(rr,2)}
    except Exception as e:
        print(f"Erreur {name}: {e}")
        return None

def make_daily_report():
        pairs = [("EURUSD=X", "EUR/USD"), ("GC=F", "GOLD"), ("BTC-USD", "BTC")]
        hour = datetime.now().hour
    if hour == 7:
        titre = "☀️ تقرير الصباح - قرار اليوم"
    else:
        titre = f"👀 مراقبة - {hour}:00 - واش نبقى داخل ولا نخرج؟"
    report = f"🤖 {titre} - {datetime.now().strftime('%d/%m/%Y %H:%M')}\n\n"
    for sym, name in pairs:
        sig = analyze_pair(sym, name)
        if not sig:
            continue
        if sig["decision"] == "DKHOL":
            report += f"✅ DKHOL - {sig['name']} - {sig['price']}\n"
            report += f"الترند: {sig['trend']} | RSI: {sig['rsi']} | Score: {sig['score']}/100 | R:R: {sig['rr']}\n"
            report += f"👉 {sig['action']} من {sig['entry']}\n⛔ ستوب: {sig['sl']}\n🎯 TP1: {sig['tp1']} | TP2: {sig['tp2']} | TP3: {sig['tp3']}\n📦 Lot: {sig['lot']}\n"
            report += "دخل دابا، و حط الستوب و TP فالمنصة.\n\n"
        elif sig["decision"] == "KHROJ":
            report += f"🔴 KHROJ - {sig['name']} - {sig['price']} | RSI: {sig['rsi']}\n"
            report += f"⚠️ {sig['reason']}\n"
            report += "إلا كنت داخل فصفقة، سكرها دابا.\nإلا ما كنتش داخل، ما تدخلش.\n\n"
        else:
            report += f"⛔ MA DKHOLCH - {sig['name']} - {sig['price']} | RSI: {sig['rsi']}\n"
            report += f"علاش: {sig['reason']}\n"
            report += "خلي فلوسك فجيبك اليوم.\n\n"
    report += "⚠️ البوت كيقرر على حساب التحليل، ولكن القرار الأخير ديالك. مخاطرة 1% فقط."
    return report

if __name__ == "__main__":
    send_telegram(make_daily_report())
    print("تم ✅")