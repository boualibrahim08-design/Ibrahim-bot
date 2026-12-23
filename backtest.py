from datetime import datetime, timedelta, timezone

import pandas as pd
import yfinance as yf

import bot

RISK_USD = 10.0
SPREAD_COST_USD = 1.50  # Conservative average spread/commission estimate per trade


def _run_sim(data_map, test_ts, min_score=100, cooldown_minutes=240):
    orig_min_score = bot.MIN_SCORE
    orig_cooldown = bot.COOLDOWN_MINUTES
    bot.MIN_SCORE = min_score
    bot.COOLDOWN_MINUTES = cooldown_minutes

    state = {"_open_trades": [], "_last_open_ts": {}, "_closed_trades": []}
    closed = []
    try:
        for ts in test_ts:
            # 1) Check open trades at this candle
            still_open = []
            for trade in state["_open_trades"]:
                sym = trade["sym"]
                if sym not in data_map:
                    still_open.append(trade)
                    continue
                _, _, df = data_map[sym]
                if ts not in df.index:
                    still_open.append(trade)
                    continue

                row = df.loc[ts]
                high = float(row["High"])
                low = float(row["Low"])
                sl = float(trade["sl"])
                tp1 = float(trade["tp1"])
                tp2 = float(trade["tp2"])

                if trade["direction"] == "BUY":
                    hit_sl, hit_tp2, hit_tp1 = low <= sl, high >= tp2, high >= tp1
                else:
                    hit_sl, hit_tp2, hit_tp1 = high >= sl, low <= tp2, low <= tp1

                if hit_sl:
                    res = "TP1" if trade["tp1_hit"] else "SL"
                    pnl = RISK_USD * 0.5 if res == "TP1" else -RISK_USD
                    date_str = str(ts)[:10]
                    rec = {**trade, "result": res, "pnl": pnl, "date": date_str, "closed_at": str(ts)}
                    closed.append(rec)
                    state["_closed_trades"].append(rec)
                elif hit_tp2:
                    date_str = str(ts)[:10]
                    rec = {**trade, "result": "TP2", "pnl": RISK_USD * 2, "date": date_str, "closed_at": str(ts)}
                    closed.append(rec)
                    state["_closed_trades"].append(rec)
                else:
                    if not trade["tp1_hit"] and hit_tp1:
                        trade["tp1_hit"] = True
                        trade["sl"] = float(trade["entry"])  # Move SL to Break-Even
                    still_open.append(trade)
            state["_open_trades"] = still_
