#!/usr/bin/env python3
"""pk on stock options: every F&O stock whose own 5-minute chart is fully up (calls) or fully down (puts),
then that stock's near-the-money options checked on their own 5-minute charts with pk's checkpoints.

    python3 -I tools/stock_option_scan.py .claude/skills/pk/pk.py [--strikes 3] [--min-oi 100]

Checkpoints per option: Supertrend (7, 0.8) and (7, 1.6) up, RSI (14) above 50, SMI above signal,
the stock agrees (its own 5-minute side), NIFTY agrees, inside the entry window, open interest,
and 1 lot fits the max loss per trade (stop = the option's Supertrend (7, 1.6) line).
Two guards from the 18 Dec journal (RELIANCE and HINDALCO calls stopped out within minutes):
the stock's own 5-minute RSI must not be stretched (calls: 72 or less, puts: 28 or more), and the
option stop must sit at least 0.4% of the stock's price away in stock terms (stop gap / |delta|).
Two rules from the 18 Dec review: no new entry after 13:30 (late entries lost to IV and theta into the close),
and the option's IV must not be dear against the stock's own 20-day realised volatility (IV <= 1.3x HV20).
Day-level sweep (19 Dec reel rule): no option within an hour after the stock swept its previous-day high,
low or 50% level on a 15-minute close pointing the other way (day_levels.py).
Prints PASS lines with SL-limit and KITE QTY (one lot), near misses, and the daily-limits line.
Nothing is ordered.
"""
import argparse
import datetime
import math
import importlib.util
import sys
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

ap = argparse.ArgumentParser()
ap.add_argument("pk_py")
ap.add_argument("--strikes", type=int, default=3, help="strikes per stock on its side, from the money outward")
ap.add_argument("--min-oi", type=int, default=100, help="minimum open interest (contracts)")
ap.add_argument("--min-bars", type=int, default=15)
ap.add_argument("--last-entry", default="13:30", help="no new stock-option entry after this IST time")
ap.add_argument("--max-iv-hv", type=float, default=1.3, help="option IV at most this multiple of the stock's 20-day HV")
ap.add_argument("--max-stocks", type=int, default=25, help="stocks whose options are checked (NIFTY's side first)")
ap.add_argument("--budget-s", type=int, default=220, help="stop checking options after this many seconds")
ap.add_argument("--min-premium", type=float, default=10.0, help="skip options below this premium (tick noise)")
ap.add_argument("--min-stop-pct", type=float, default=6.0, help="a stop closer than this %% of the premium is noise")
ap.add_argument("--max-spread-pct", type=float, default=3.0, help="bid-ask spread as %% of the premium")
ap.add_argument("--max-stock-rsi", type=float, default=72.0,
                help="calls: skip when the stock's 5-minute RSI is above this (puts: below 100 minus this)")
ap.add_argument("--min-stock-stop-pct", type=float, default=0.4,
                help="the option stop, in stock terms (gap / delta), must be at least this %% of the stock price")
ap.add_argument("--symbols", help="comma-separated F&O stocks only (for a check or a replay)")
ap.add_argument("--verbose", action="store_true", help="print every option's checks")
ap.add_argument("--now")
a = ap.parse_args()
spec = importlib.util.spec_from_file_location("pk", a.pk_py)
pk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pk)
p, tm = pk.piyush, pk.trader_market
t0 = time.time()
now, cfg = p.parse_now(a.now), p.read_config("trader/config.json")
today = now.date().isoformat()

# daily limits, same rules as pk.py (including a one-day override)
day_pnl, day_n, day_lost = pk.day_so_far(today, pk.JOURNAL, losers=True)
left = float(cfg.get("max_daily_loss_usd", cfg["max_loss_per_trade_usd"])) + min(day_pnl, 0)
max_lost = int(cfg.get("pk_max_losing_trades", 0) or 0)
ov = cfg.get("pk_day_override") or {}
if max_lost and ov.get("date") == today:
    max_lost += int(ov.get("extra_losing_trades", 0) or 0)
target = float(cfg.get("daily_profit_target", 0) or 0)
blocked = (left <= 0 or day_n >= int(cfg.get("max_trades_per_day", 99)) or (target > 0 and day_pnl >= target)
           or (max_lost and day_lost >= max_lost))
print("Daily limits (journal): %d trade(s), P&L Rs %s; daily loss left Rs %s; losing trades %d of %s%s"
      % (day_n, "{:+,.0f}".format(day_pnl), "{:,.0f}".format(max(left, 0)), day_lost, max_lost or "-", "  -> NO NEW TRADES TODAY" if blocked else ""))

def bs_delta(spot, strike, expiry, iv, typ):
    """Black-Scholes delta from NSE's IV (percent); 0 when IV is missing."""
    try:
        t = max((datetime.datetime.combine(expiry, datetime.time(15, 30)) - now).total_seconds(), 3600) / (365 * 86400)
        v = float(iv) / 100
        if v <= 0:
            return 0.0
        d1 = (math.log(spot / strike) + 0.5 * v * v * t) / (v * math.sqrt(t))
        nd1 = 0.5 * (1 + math.erf(d1 / math.sqrt(2)))
        return nd1 if typ == "CE" else nd1 - 1
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0


session = tm.NSESession()
lots = {}
for line in session.get(pk.LOTS).decode("utf-8", "replace").splitlines():
    cells = [c.strip() for c in line.split(",")]
    if len(cells) > 2 and cells[1] and cells[1] not in pk.INDEXES and cells[1] != "SYMBOL":
        d = next((c for c in cells[2:] if c.isdigit()), None)
        if d:
            lots[cells[1].upper()] = int(d)
market = p.evaluate("NIFTY 50", p.fetch_bars(p.INDEX), now)
nside = pk.nifty_direction(market)
print("NIFTY 50 %.2f (bar %s): side %s | F&O stocks: %d" % (market["close"], market["bar"].strftime("%H:%M"),
      {"CE": "up (calls)", "PE": "down (puts)", None: "mixed"}[nside], len(lots)))


def one(sym):
    try:
        return sym, p.evaluate(sym, p.fetch_bars(sym), now)
    except Exception:
        return sym, None


if a.symbols:
    want = {x.strip().upper() for x in a.symbols.split(",")}
    lots = {k: v for k, v in lots.items() if k in want}
with ThreadPoolExecutor(getattr(pk, "WORKERS", 8)) as pool:
    evs = list(pool.map(one, sorted(lots)))
cands = [(s, ev, pk.nifty_direction(ev)) for s, ev in evs if ev is not None]
sided = [c for c in cands if c[2]]
print("Stocks with a clear 5-minute side: %d of %d (calls %d, puts %d)" % (
    len(sided), len(cands), sum(c[2] == "CE" for c in sided), sum(c[2] == "PE" for c in sided)))
# NIFTY-agreeing stocks first, then the rest (they can still be near misses)
# strongest first: RSI furthest from 50 in the side's direction
sided.sort(key=lambda c: (c[2] != nside, -abs(c[1]["rsi"] - 50)))
sided = sided[:a.max_stocks]

budget = cfg["budget"] * (1 - cfg.get("cash_buffer_pct", 0) / 100.0)
max_loss = float(cfg["max_loss_per_trade_usd"])
results = []
_hv = {}


def hv20(sym):
    """Annualised 20-day realised volatility (%) of the stock's daily closes; None when unavailable."""
    if sym in _hv:
        return _hv[sym]
    import json as _j
    import urllib.request
    v = None
    try:
        req = urllib.request.Request("https://query2.finance.yahoo.com/v8/finance/chart/%s.NS?range=3mo&interval=1d"
                                     % urllib.parse.quote(sym), headers={"User-Agent": p.UA})
        r = _j.loads(urllib.request.urlopen(req, timeout=15).read())["chart"]["result"][0]
        c = [x for x in r["indicators"]["quote"][0]["close"] if x][-21:]
        rets = [math.log(c[i] / c[i - 1]) for i in range(1, len(c))]
        m = sum(rets) / len(rets)
        v = math.sqrt(sum((x - m) ** 2 for x in rets) / (len(rets) - 1)) * math.sqrt(252) * 100
    except Exception:
        v = None
    _hv[sym] = v
    return v


_le = datetime.time(*map(int, a.last_entry.split(":")))
_dl = {}


def stock_sweep(sym, side):
    """(name, ok): the stock's previous-day high/low/50% sweep on 15-minute bars against the trade blocks it."""
    try:
        if sym not in _dl:
            _dl[sym] = p.fetch_bars(sym, rng="5d")
        n, ok, _ = pk.day_levels.sweep_check(_dl[sym], now, side, sym)
        return (n.replace(sym + " ", "", 1), ok)
    except Exception as e:
        return ("day-level sweep n/a (not blocking)", True)


for sym, ev, side in sided:
    if time.time() - t0 > a.budget_s:
        print("(time budget reached: options of the remaining stocks not checked)")
        break
    lot = lots[sym]
    try:
        info = session.api("option-chain-contract-info?symbol=%s" % urllib.parse.quote(sym))
        exps = sorted(datetime.datetime.strptime(e, "%d-%b-%Y").date() for e in info.get("expiryDates", []))
        live = [e for e in exps if e > now.date() or (e == now.date() and now.time() < datetime.time(15, 0))]
        if not live:
            continue
        exp = live[0]
        rec = session.api("option-chain-v3?type=Equity&symbol=%s&expiry=%s"
                          % (urllib.parse.quote(sym), exp.strftime("%d-%b-%Y")))["records"]
    except Exception as e:
        results.append({"sym": sym, "error": "chain: %s" % str(e)[:60]})
        continue
    spot = rec.get("underlyingValue") or ev["close"]
    rows = [r for r in rec.get("data") or [] if (r.get(side) or {}).get("lastPrice")]
    # on the call side: ATM and strikes above; put side: ATM and strikes below
    rows.sort(key=lambda r: r["strikePrice"])
    if side == "CE":
        pick = [r for r in rows if r["strikePrice"] >= spot * 0.99][:a.strikes]
    else:
        pick = [r for r in rows if r["strikePrice"] <= spot * 1.01][-a.strikes:]
    for r in pick:
        leg = r[side]
        ltp, oi = leg["lastPrice"], leg.get("openInterest") or 0
        item = {"sym": sym, "exp": exp.strftime("%d-%b-%Y"), "strike": r["strikePrice"], "type": side, "ltp": ltp,
                "lot": lot, "oi": oi, "iv": leg.get("impliedVolatility"), "spot": spot}
        bid, ask = leg.get("buyPrice1") or 0, leg.get("sellPrice1") or 0
        item["spread"] = (ask - bid) / ltp * 100 if bid and ask else None
        if ltp < a.min_premium:
            item["skip"] = "premium under Rs %g" % a.min_premium
            results.append(item)
            continue
        if ltp * lot > budget:
            item["skip"] = "1 lot costs Rs %s" % "{:,.0f}".format(ltp * lot)
            results.append(item)
            continue
        try:
            time.sleep(0.3)
            g = session.api("chart-databyindex?index=%s" % leg["identifier"])
            bars = pk.ticks_to_bars(g.get("grapthData") or [], now)
        except Exception as e:
            item["skip"] = "chart: %s" % str(e)[:40]
            results.append(item)
            continue
        if len(bars) < a.min_bars:
            item["skip"] = "only %d bars" % len(bars)
            results.append(item)
            continue
        fast, slow = p.supertrend(bars, *p.ST_FAST), p.supertrend(bars, *p.ST_SLOW)
        rs = p.rsi([b[4] for b in bars])
        delta = bs_delta(spot, r["strikePrice"], exp, item["iv"], side)
        s, sg = p.smi(bars, *p.SMI_ARGS)
        close, stop = bars[-1][4], int(slow[-1][0] * 20) / 20.0
        risk = close - stop
        srsi = ev["rsi"] or 50
        rsi_ok = srsi <= a.max_stock_rsi if side == "CE" else srsi >= 100 - a.max_stock_rsi
        stock_gap = risk / abs(delta) if delta else 0.0  # how far the stock moves before the option stop
        gap_ok = stock_gap >= spot * a.min_stock_stop_pct / 100
        hv = hv20(sym)
        iv = item["iv"] or 0
        iv_check = (("IV %.1f vs HV20 %.1f (<= %gx)" % (iv, hv, a.max_iv_hv), iv <= hv * a.max_iv_hv) if hv and iv
                    else ("IV vs HV20 n/a (not blocking)", True))
        item.update(stock_rsi=srsi, delta=delta, stock_gap=stock_gap, hv=hv)
        checks = [("ST(7,0.8) up", fast[-1][1] is True), ("ST(7,1.6) up", slow[-1][1] is True),
                  ("RSI>50", rs[-1] is not None and rs[-1] > 50),
                  ("SMI>signal", None not in (s[-1], sg[-1]) and s[-1] > sg[-1]),
                  ("stock agrees", True), ("NIFTY agrees", nside == side),
                  ("entry window", pk.in_window(now, cfg)), ("OI %d+" % a.min_oi, oi >= a.min_oi),
                  ("1 lot fits Rs %s" % "{:,.0f}".format(max_loss), 0 < risk and risk * lot <= max_loss),
                  ("stop %g%%+ away" % a.min_stop_pct, risk >= close * a.min_stop_pct / 100),
                  ("spread %g%% or less" % a.max_spread_pct, item["spread"] is not None and item["spread"] <= a.max_spread_pct),
                  ("stock RSI %s %g" % ("<=" if side == "CE" else ">=",
                                         a.max_stock_rsi if side == "CE" else 100 - a.max_stock_rsi), rsi_ok),
                  ("stop %g%%+ of stock" % a.min_stock_stop_pct, gap_ok),
                  ("entry by %s" % a.last_entry, now.time() <= _le),
                  iv_check,
                  stock_sweep(sym, side),
                  ("daily limits", not blocked)]
        item.update(checks=checks, close=close, stop=stop, risk=risk, bars=len(bars), bar=bars[-1][0].strftime("%H:%M"),
                    rsi=rs[-1] or 0, score=sum(ok for _, ok in checks), passed=all(ok for _, ok in checks))
        results.append(item)

done = [r for r in results if "checks" in r]
done.sort(key=lambda r: (-r["score"], r["sym"]))
passes = [r for r in done if r["passed"]]
print("Options checked: %d (%d s)" % (len(done), time.time() - t0))
for r in passes:
    lim = round(r["stop"] - max(0.5, 0.03 * r["stop"]), 2)
    tgt = round(r["close"] + 2 * r["risk"], 2)
    print("PASS %s %s %g %s LTP %.2f (bar %s) | stop %.2f (Rs %s/lot) | target %.2f | OI %s IV %s spread %.1f%%"
          % (r["sym"], r["exp"], r["strike"], r["type"], r["close"], r["bar"], r["stop"],
             "{:,.0f}".format(r["risk"] * r["lot"]), tgt, "{:,}".format(r["oi"]), r["iv"], r["spread"]))
    print("  SL ORDER with the entry: SL-limit trigger %.2f, limit %.2f | KITE QTY %d (1 lot)" % (r["stop"], lim, r["lot"]))
    print("  stock RSI %.1f | delta %+.2f | stop is %.1f points of %s away (%.2f%%)" % (
        r["stock_rsi"], r["delta"], r["stock_gap"], r["sym"], r["stock_gap"] / r["spot"] * 100))
if a.verbose:
    for r in done:
        print("  %s %g%s LTP %.2f stop %.2f | stock RSI %.1f, delta %+.2f, stop %.1f pts (%.2f%%) | %s" % (
            r["sym"], r["strike"], r["type"], r["close"], r["stop"], r["stock_rsi"], r["delta"], r["stock_gap"],
            r["stock_gap"] / r["spot"] * 100, ", ".join(("ok " if ok else "FAIL ") + n for n, ok in r["checks"])))
print("Near misses:")
for r in [r for r in done if not r["passed"]][:10]:
    print("  %s %s %g %s LTP %.2f lot %d: %d/%d, fails: %s" % (
        r["sym"], r["exp"], r["strike"], r["type"], r["close"], r["lot"], r["score"], len(r["checks"]),
        ", ".join(n for n, ok in r["checks"] if not ok)))
print("SUMMARY STOCK OPTIONS: %s" % ("; ".join("%s %g%s %.2f SL %.2f QTY %d" % (
    r["sym"], r["strike"], r["type"], r["close"], r["stop"], r["lot"]) for r in passes) or "no signal"))
