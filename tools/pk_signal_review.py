#!/usr/bin/env python3
"""Review the pk index signal on ~60 days of Yahoo 5-minute bars and split the results by condition,
to find which conditions lose money.

    python3 -I tools/pk_signal_review.py .claude/skills/pk/pk.py [--symbols NIFTY,BANKNIFTY]

A signal is the first 5-minute bar (10:00-14:45 IST) where pk's index side turns to calls (both
Supertrends up, RSI 14 > 50, SMI above its signal) or puts (the mirror), after at least one bar
that was not on that side. Entry at that bar's close; stop at the Supertrend (7, 1.6) line, but at
least --min-stop points away; target 2R; flat at 15:10. Results are in R on the index itself
(before option theta and spread), so they show the direction edge only.
"""
import argparse
import collections
import datetime
import importlib.util
import os
import sys

ap = argparse.ArgumentParser()
ap.add_argument("pk_py")
ap.add_argument("--symbols", default="NIFTY,BANKNIFTY")
ap.add_argument("--rr", type=float, default=2.0)
ap.add_argument("--start", default="10:00", help="first entry time")
ap.add_argument("--with-day", type=float, default=None, help="skip signals against the day's move by more than this %%")
ap.add_argument("--max-stretch", type=float, default=None, help="skip when RSI stretch our way is above this")
ap.add_argument("--min-stop-pct", type=float, default=0.08, help="minimum stop distance, %% of index")
a = ap.parse_args()

skills = os.path.dirname(os.path.dirname(os.path.abspath(a.pk_py)))
spec = importlib.util.spec_from_file_location("piyush", os.path.join(skills, "trader-piyush", "piyush.py"))
p = importlib.util.module_from_spec(spec); spec.loader.exec_module(p)
YSYM = {"NIFTY": "^NSEI", "BANKNIFTY": "^NSEBANK"}
T0, CUT, FLAT = datetime.time(*map(int, a.start.split(":"))), datetime.time(14, 45), datetime.time(15, 10)


def side_at(st1, st2, r, s, sg, i):
    if None in (st1[i][1], st2[i][1], r[i], s[i], sg[i]):
        return None
    if st1[i][1] and st2[i][1] and r[i] > 50 and s[i] > sg[i]:
        return "CE"
    if not st1[i][1] and not st2[i][1] and r[i] < 50 and s[i] < sg[i]:
        return "PE"
    return None


def bucket(name, v, edges):
    for lo, hi, lab in edges:
        if lo <= v < hi:
            return lab
    return "?"


all_trades = []
for sym in a.symbols.split(","):
    bars = p.fetch_bars(YSYM.get(sym, sym), rng="60d")
    st1, st2 = p.supertrend(bars, 7, 0.8), p.supertrend(bars, 7, 1.6)
    closes = [b[4] for b in bars]
    r = p.rsi(closes)
    s, sg = p.smi(bars)
    ad, pdi, mdi = p.adx(bars)
    prev_side = None
    day_open = {}
    day_count = collections.Counter()
    for i, b in enumerate(bars):
        t, d = b[0].time(), b[0].date()
        day_open.setdefault(d, b[1])
        sd = side_at(st1, st2, r, s, sg, i)
        fresh = sd and sd != prev_side
        prev_side = sd
        if not fresh or not (T0 <= t <= CUT):
            continue
        entry = b[4]
        line = st2[i][0]
        risk = max(abs(entry - line), entry * a.min_stop_pct / 100)
        sign = 1 if sd == "CE" else -1
        stop, tgt = entry - sign * risk, entry + sign * a.rr * risk
        res, mfe, mae = None, 0.0, 0.0
        for j in range(i + 1, len(bars)):
            x = bars[j]
            if x[0].date() != d:
                break
            hi, lo = x[2], x[3]
            fav = (hi - entry) if sign > 0 else (entry - lo)
            adv = (entry - lo) if sign > 0 else (hi - entry)
            mfe, mae = max(mfe, fav), max(mae, adv)
            if adv >= risk:
                res = -1.0
                break
            if fav >= a.rr * risk:
                res = a.rr
                break
            if x[0].time() >= FLAT:
                res = sign * (x[4] - entry) / risk
                break
        if res is None:
            continue
        if a.with_day is not None and (entry / day_open[d] - 1) * 100 * sign < -a.with_day:
            continue
        if a.max_stretch is not None and (r[i] if sd == "CE" else 100 - r[i]) > a.max_stretch:
            continue
        day_count[d] += 1
        day_move = (entry / day_open[d] - 1) * 100 * sign  # + = already moved our way today
        stretch = r[i] if sd == "CE" else 100 - r[i]       # >= 65 = stretched our way
        all_trades.append(dict(sym=sym, d=d, t=t, side=sd, R=res, mfe=mfe / risk, risk_pct=risk / entry * 100,
                               rsi_stretch=stretch, adx=ad[i] or 0, nth=day_count[d], day_move=day_move,
                               st_gap=abs(entry - line) / entry * 100,
                               rng1h=(max(x[2] for x in bars[max(0, i - 11):i + 1]) - min(x[3] for x in bars[max(0, i - 11):i + 1])) / entry * 100))


def report(title, key):
    g = collections.defaultdict(list)
    for t in all_trades:
        g[key(t)].append(t["R"])
    print("\n" + title)
    for k in sorted(g, key=str):
        v = g[k]
        print("  %-22s n=%3d  win%% %3.0f  avg %+.2fR  total %+.1fR" % (k, len(v), 100 * sum(x > 0 for x in v) / len(v),
                                                               sum(v) / len(v), sum(v)))


print("pk index signals, %d trades (%s), stop = ST(7,1.6) line, target %.1fR, flat 15:10" % (len(all_trades), a.symbols, a.rr))
days = sorted({t["d"] for t in all_trades}); mid = days[len(days) // 2]
report("Halves (robustness)", lambda t: "1st half" if t["d"] < mid else "2nd half")
report("ALL by symbol / side", lambda t: "%s %s" % (t["sym"], t["side"]))
report("Time of entry", lambda t: bucket("", t["t"].hour + t["t"].minute / 60, [(10, 11, "10-11"), (11, 12, "11-12"), (12, 13, "12-13"), (13, 14, "13-14"), (14, 15, "14-14:45")]))
report("RSI stretch our way (RSI for calls, 100-RSI for puts)", lambda t: bucket("", t["rsi_stretch"], [(50, 60, "50-60"), (60, 65, "60-65"), (65, 70, "65-70"), (70, 101, "70+")]))
report("Index already moved our way today (%)", lambda t: bucket("", t["day_move"], [(-9, -0.3, "against >0.3%"), (-0.3, 0.3, "flat +-0.3%"), (0.3, 0.6, "0.3-0.6%"), (0.6, 9, ">0.6%")]))
report("ADX (14)", lambda t: bucket("", t["adx"], [(0, 20, "<20"), (20, 25, "20-25"), (25, 35, "25-35"), (35, 999, "35+")]))
report("Signal number of the day", lambda t: min(t["nth"], 3))
report("Supertrend 1.6 gap (% of index)", lambda t: bucket("", t["st_gap"], [(0, 0.08, "<0.08% (min stop)"), (0.08, 0.15, "0.08-0.15%"), (0.15, 0.25, "0.15-0.25%"), (0.25, 9, ">0.25%")]))
report("Index range in the last hour (%)", lambda t: bucket("", t["rng1h"], [(0, 0.25, "<0.25% (blocked now)"), (0.25, 0.4, "0.25-0.4%"), (0.4, 9, ">0.4%")]))
