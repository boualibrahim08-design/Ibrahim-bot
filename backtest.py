from datetime import datetime, timedelta, timezone

import pandas as pd
import yfinance as yf

import bot


def backtest_last_days(days=7):
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days)

    print(f"=== BACKTEST (last {days} days, M15) ===")
    data_map = {}
    for sym, name, decimals in bot.PAIRS:
        try:
            raw = yf.download(sym, period="14d", interval="15m", progress=False)
            df = bot.normalize_df(raw)
            if df is not None and len(df) >= 65:
                data_map[sym] = (name, decimals, df)
        except Exception as exc:
            print(f"Error downloading {name}: {exc}")

    if not data_map:
        print("Ma qdertch njib data mn Yahoo Finance.")
        return

    # Build a sorted timeline of all candle timestamps across the 12 pairs
    all_ts = sorted({ts for (_, _, df) in data_map.values() for ts in df.index})
    test_ts = [ts for ts in all_ts if pd.to_datetime(ts, utc=True) >= cutoff]

    state = {"_open_trades": [], "_last_open_ts": {}}
    closed = []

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
                pnl = 10 if res == "TP1" else -10
                closed.append({**trade, "result": res, "pnl": pnl, "closed_at": str(ts)})
            elif hit_tp2:
                closed.append({**trade, "result": "TP2", "pnl": 20, "closed_at": str(ts)})
            else:
                if not trade["tp1_hit"] and hit_tp1:
                    trade["tp1_hit"] = True
                still_open.append(trade)
        state["_open_trades"] = still_open

        # 2) Check for new entries using the exact same evaluate_signal & guards
        for sym, (name, decimals, df) in data_map.items():
            if ts not in df.index:
                continue
            sub = df.loc[:ts]
            if len(sub) < 60:
                continue
            sig = bot.evaluate_signal(sub, decimals=decimals)
            if not sig:
                continue
            if not bot._can_open_trade(sym, name, state, sig["candle_time"]):
                continue

            state["_last_open_ts"][sym] = sig["candle_time"]
            state["_open_trades"].append({
                "sym": sym,
                "name": name,
                "direction": sig["direction"],
                "score": sig["score"],
                "entry": sig["entry"],
                "sl": sig["sl"],
                "tp1": sig["tp1"],
                "tp2": sig["tp2"],
                "opened_at": sig["candle_time"],
                "tp1_hit": False,
                "closed": False,
            })

    # Summary stats
    total = len(closed)
    wins = [t for t in closed if t["pnl"] > 0]
    losses = [t for t in closed if t["pnl"] < 0]
    tp2_c = sum(1 for t in closed if t["result"] == "TP2")
    tp1_c = sum(1 for t in closed if t["result"] == "TP1")
    sl_c = sum(1 for t in closed if t["result"] == "SL")
    net = sum(t["pnl"] for t in closed)
    wr = (len(wins) / total * 100) if total > 0 else 0.0

    # Per-pair summary
    by_pair = {}
    for t in closed:
        p = t["name"]
        entry = by_pair.setdefault(p, {"n": 0, "w": 0, "l": 0, "pnl": 0})
        entry["n"] += 1
        entry["pnl"] += t["pnl"]
        if t["pnl"] > 0:
            entry["w"] += 1
        else:
            entry["l"] += 1

    lines = [
        f"📊 <b>BACKTEST — Akhir {days} ayam (M15)</b>",
        f"📌 Total closed: <b>{total}</b> (Open: {len(state['_open_trades'])})",
        f"✅ Wins: <b>{len(wins)}</b> (TP2: {tp2_c} | TP1: {tp1_c})",
        f"⛔ Losses (SL): <b>{sl_c}</b>",
        f"🎯 Win Rate: <b>{wr:.1f}%</b>",
        f"💰 Net P&amp;L (1R=$10): <b>{'+' if net >= 0 else ''}${net:.2f}</b>",
        "",
        "<b>Nataij b Pair:</b>",
    ]
    for p, st in sorted(by_pair.items(), key=lambda x: x[1]["pnl"], reverse=True):
        s_sign = "+" if st["pnl"] >= 0 else ""
        lines.append(f"• <b>{p}</b>: {st['w']}W / {st['l']}L — {s_sign}${st['pnl']}")

    if not by_pair:
        lines.append("• Ma bant 7ta saf9a msddoda f had l'fatra.")

    report = "\n".join(lines)
    print(report.replace("<b>", "").replace("</b>", "").replace("&amp;", "&"))
    bot.send_telegram(report, parse_mode="HTML")


if __name__ == "__main__":
    backtest_last_days(days=7)
