#!/usr/bin/env python3
"""Backtest the previous-day high / low / 50% sweep rule on 15-minute bars built from Yahoo 5-minute data (~60 days).

    python3 -I tools/sweep_backtest.py .claude/skills/pk/pk.py [--symbols NIFTY,BANKNIFTY] [--kinds PDH,PDL,50%]

Each day, every sweep (see day_levels.py) is an entry at the sweep candle's close, stop just beyond the
sweep extreme, target 2R, flat at 15:10 IST. Only the first sweep of each kind per day is taken; entries after
14:45 are skipped. Results in R (risk units) on the index itself, before option costs.
"""
import argparse
import datetime
import importlib.util
import os
import sys

ap = argparse.ArgumentParser()
ap.add_argument("pk_py")
ap.add_argument("--symbols", default="NIFTY,BANKNIFTY")
ap.add_argument("--kinds", default="PDH,PDL,50%")
ap.add_argument("--rr", type=float, default=2.0)
a = ap.parse_args()

skills = os.path.dirname(os.path.dirname(os.path.abspath(a.pk_py)))
sys.path.insert(0, skills)
spec = importlib.util.spec_from_file_location("piyush", os.path.join(skills, "trader-piyush", "piyush.py"))
p = importlib.util.module_from_spec(spec); spec.loader.exec_module(p)
spec = importlib.util.spec_from_file_location("day_levels", os.path.join(skills, "pk", "day_levels.py"))
dl = importlib.util.module_from_spec(spec); spec.loader.exec_module(dl)
YSYM = {"NIFTY": "^NSEI", "BANKNIFTY": "^NSEBANK"}
kinds = set(a.kinds.split(","))
cut, flat = datetime.time(14, 45), datetime.time(15, 10)

for sym in a.symbols.split(","):
    bars5 = p.fetch_bars(YSYM.get(sym, sym), rng="60d")
    days = sorted({b[0].date() for b in bars5})
    stats = {}
    for d in days[1:]:
        lv = dl.prev_day_levels(bars5, d)
        b15 = dl.to15(bars5, d)
        seen = set()
        for e in dl.sweeps(b15, lv):
            key = (e["kind"], e["side"])
            if e["kind"] not in kinds or key in seen or e["time"].time() >= cut:
                continue
            seen.add(key)
            entry = e["close"]
            buf = entry * 0.0002
            stop = e["extreme"] + buf if e["side"] == "PE" else e["extreme"] - buf
            risk = abs(entry - stop)
            if risk <= 0:
                continue
            tgt = entry - a.rr * risk if e["side"] == "PE" else entry + a.rr * risk
            res = None
            after = [b for b in bars5 if b[0].date() == d and b[0] >= e["time"] + datetime.timedelta(minutes=15)]
            for b in after:
                if b[0].time() >= flat:
                    res = ((entry - b[1]) if e["side"] == "PE" else (b[1] - entry)) / risk
                    break
                hit_stop = b[2] >= stop if e["side"] == "PE" else b[3] <= stop
                hit_tgt = b[3] <= tgt if e["side"] == "PE" else b[2] >= tgt
                if hit_stop:
                    res = -1.0
                    break
                if hit_tgt:
                    res = a.rr
                    break
            if res is None:
                last = after[-1][4] if after else entry
                res = ((entry - last) if e["side"] == "PE" else (last - entry)) / risk
            stats.setdefault(key, []).append((d, e["time"].strftime("%H:%M"), res, risk / entry * 100))
    print("%s: %d sessions (%s to %s), stop beyond the sweep extreme, target %gR, flat 15:10" % (sym, len(days) - 1, days[1], days[-1], a.rr))
    allr = []
    for key in sorted(stats):
        rs = [x[2] for x in stats[key]]
        allr += rs
        wins = sum(r > 0 for r in rs)
        print("  %-4s %s: %2d trades, win %3.0f%%, avg %+.2fR, total %+.1fR, avg stop %.2f%% of index"
              % (key[0], "bullish (CE)" if key[1] == "CE" else "bearish (PE)", len(rs), wins / len(rs) * 100,
                 sum(rs) / len(rs), sum(rs), sum(x[3] for x in stats[key]) / len(rs)))
    if allr:
        print("  ALL: %d trades, win %.0f%%, avg %+.2fR, total %+.1fR" % (len(allr), sum(r > 0 for r in allr) / len(allr) * 100,
                                                                     sum(allr) / len(allr), sum(allr)))
