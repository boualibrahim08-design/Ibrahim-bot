from datetime import datetime, timedelta, timezone

import pandas as pd
import yfinance as yf

import bot

RISK_USD = 10.0
SPREAD_COST_USD = 1.50  # Realistic average spread/commission estimate per trade (~0.15R)


def _run_sim(data_map, test_ts, min_score=80, cooldown_minutes=120):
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
            state["_open_trades"] = still_open

            # 2) Check for new entries using bot.py's exact evaluate_signal & guards
            for sym, (name, decimals, df) in data_map.items():
                if ts not in df.index:
                    continue
                sub = df.loc[:ts]
                if len(sub) < 60:
                    continue
                sig = bot.evaluate_signal(sub, decimals=decimals)
                if not sig:
                    continue
                if not bot._can_open_trade(sym, name, state, sig["candle_time"], direction=sig["direction"]):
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
    finally:
        bot.MIN_SCORE = orig_min_score
        bot.COOLDOWN_MINUTES = orig_cooldown

    return closed, state["_open_trades"]


def _calc_metrics(closed):
    total = len(closed)
    wins = [t for t in closed if t["pnl"] > 0]
    losses = [t for t in closed if t["pnl"] < 0]
    tp2_c = sum(1 for t in closed if t["result"] == "TP2")
    tp1_c = sum(1 for t in closed if t["result"] == "TP1")
    sl_c = sum(1 for t in closed if t["result"] == "SL")

    gross = sum(t["pnl"] for t in closed)
    spread_total = total * SPREAD_COST_USD
    net_real = gross - spread_total
    wr = (len(wins) / total * 100) if total > 0 else 0.0

    # Profit factor (using net-after-spread per trade)
    net_wins = sum((t["pnl"] - SPREAD_COST_USD) for t in wins)
    net_losses = sum(abs(t["pnl"] - SPREAD_COST_USD) for t in losses)
    pf = (net_wins / net_losses) if net_losses > 0 else 0.0

    # Max Drawdown (after spread)
    equity = 0.0
    peak = 0.0
    max_dd = 0.0
    for t in closed:
        equity += t["pnl"] - SPREAD_COST_USD
        if equity > peak:
            peak = equity
        dd = peak - equity
        if dd > max_dd:
            max_dd = dd

    return {
        "total": total,
        "wins": len(wins),
        "losses": len(losses),
        "tp2": tp2_c,
        "tp1": tp1_c,
        "sl": sl_c,
        "wr": wr,
        "gross": gross,
        "spread": spread_total,
        "net": net_real,
        "pf": pf,
        "max_dd": max_dd,
    }


def backtest_last_days(days=7):
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days)

    print(f"=== BACKTEST (last {days} days, M15, spread=${SPREAD_COST_USD:.2f}/trade) ===")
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

    all_ts = sorted({ts for (_, _, df) in data_map.values() for ts in df.index})
    test_ts = [ts for ts in all_ts if pd.to_datetime(ts, utc=True) >= cutoff]

    closed_main, open_main = _run_sim(
        data_map, test_ts, min_score=bot.MIN_SCORE, cooldown_minutes=bot.COOLDOWN_MINUTES
    )
    m = _calc_metrics(closed_main)

    # Compare Score 80 vs Score 100 on the same data
    closed_100, _ = _run_sim(
        data_map, test_ts, min_score=100, cooldown_minutes=bot.COOLDOWN_MINUTES
    )
    m100 = _calc_metrics(closed_100)

    by_pair = {}
    for t in closed_main:
        p = t["name"]
        entry = by_pair.setdefault(p, {"n": 0, "w": 0, "l": 0, "gross": 0.0, "net": 0.0})
        entry["n"] += 1
        entry["gross"] += t["pnl"]
        entry["net"] += t["pnl"] - SPREAD_COST_USD
        if t["pnl"] > 0:
            entry["w"] += 1
        else:
            entry["l"] += 1

    lines = [
        f"📊 <b>BACKTEST REALISTE — {days} ayam (M15)</b>",
        f"⚙️ {len(bot.PAIRS)} pairs | Score≥{bot.MIN_SCORE} | Breakout={'ON' if bot.REQUIRE_BREAKOUT else 'OFF'} | MaxOpen={bot.MAX_OPEN_TRADES}",
        f"📌 Closed: <b>{m['total']}</b> (Open: {len(open_main)})",
        f"✅ Wins: <b>{m['wins']}</b> (TP2: {m['tp2']} | TP1: {m['tp1']}) | ⛔ SL: <b>{m['sl']}</b>",
        f"🎯 Win Rate: <b>{m['wr']:.1f}%</b> | PF: <b>{m['pf']:.2f}</b>",
        f"💵 Gross P&amp;L: <b>{'+' if m['gross'] >= 0 else ''}${m['gross']:.2f}</b>",
        f"💸 Spread (~${SPREAD_COST_USD:.2f}/trade): <b>-${m['spread']:.2f}</b>",
        f"💰 Real Net P&amp;L: <b>{'+' if m['net'] >= 0 else ''}${m['net']:.2f}</b>",
        f"📉 Max Drawdown: <b>-${m['max_dd']:.2f}</b>",
        "",
        f"🔬 <b>Score≥100 check:</b> {m100['total']} trades | WR {m100['wr']:.1f}% | Real Net {'+' if m100['net'] >= 0 else ''}${m100['net']:.2f} | DD -${m100['max_dd']:.2f}",
        "",
        "<b>Nataij b Pair (ba3d spread):</b>",
    ]
    for p, st in sorted(by_pair.items(), key=lambda x: x[1]["net"], reverse=True):
        s_sign = "+" if st["net"] >= 0 else ""
        lines.append(f"• <b>{p}</b>: {st['w']}W/{st['l']}L — {s_sign}${st['net']:.2f}")

    if not by_pair:
        lines.append("• Ma bant 7ta saf9a msddoda f had l'fatra.")

    report = "\n".join(lines)
    print(report.replace("<b>", "").replace("</b>", "").replace("&amp;", "&"))
    bot.send_telegram(report, parse_mode="HTML")


if __name__ == "__main__":
    backtest_last_days(days=7)
