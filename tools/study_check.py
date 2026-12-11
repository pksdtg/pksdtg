#!/usr/bin/env python3
"""Every chart study pk knows, read on one or more NSE symbols, with a bullish/bearish vote each.

    python3 -I tools/study_check.py .claude/skills/pk/pk.py SBIN DEVYANI [--interval 1d|5m]

Daily bars (1 year) by default; --interval 5m reads today's and recent 5-minute bars and adds
VWAP. Also prints the candlestick signals on the last bars. Reads prices only; never trades.
"""
import argparse
import datetime as dt
import importlib.util
import json
import os
import sys
import urllib.parse
import urllib.request

ap = argparse.ArgumentParser()
ap.add_argument("pk_py")
ap.add_argument("symbols", nargs="+")
ap.add_argument("--interval", choices=["1d", "5m"], default="1d")
a = ap.parse_args()
spec = importlib.util.spec_from_file_location("pk", a.pk_py)
pk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pk)
sys.path.insert(0, os.path.dirname(os.path.abspath(a.pk_py)))
import studies  # noqa: E402

sys.argv = [sys.argv[0], a.pk_py]
here = os.path.dirname(os.path.abspath(__file__))
spec2 = importlib.util.spec_from_file_location("patscan_candles", os.path.join(here, "pattern_scan.py"))
src = open(os.path.join(here, "pattern_scan.py")).read()
ns = {}
exec(src[src.index("def candles(rows):"):src.index("\n\n\nPATTERNS = [")], ns)  # reuse the candlestick reader only
candles = ns["candles"]

IST = dt.timedelta(hours=5, minutes=30)
for sym in a.symbols:
    yname = pk.INDEXES[sym.upper()][0] if sym.upper() in pk.INDEXES else pk.trader_market.nse_yahoo(sym.upper())
    ys = urllib.parse.quote(yname, safe=".^-")
    rng = "1y" if a.interval == "1d" else "5d"
    req = urllib.request.Request("https://query2.finance.yahoo.com/v8/finance/chart/%s?range=%s&interval=%s" % (ys, rng, a.interval),
                                 headers={"User-Agent": pk.piyush.UA})
    r = json.loads(urllib.request.urlopen(req, timeout=30).read())["chart"]["result"][0]
    q = r["indicators"]["quote"][0]
    rows = []
    for i, t in enumerate(r["timestamp"]):
        vals = [q[k][i] for k in ("open", "high", "low", "close", "volume")]
        if None not in vals[:4]:
            rows.append(((dt.datetime(1970, 1, 1) + dt.timedelta(seconds=t) + IST), *vals[:4], vals[4] or 0))
    o, h, l, c, v = ([x[k] for x in rows] for k in range(1, 6))
    days = [x[0].date() for x in rows] if a.interval == "5m" else None
    res = studies.all_studies(o, h, l, c, v, days)
    bull, bear, neu = studies.tally(res)
    print("\n%s %s bars, last %s close %.2f: %d bullish, %d bearish, %d neutral -> %s" % (
        sym.upper(), a.interval, rows[-1][0].strftime("%d %b %H:%M"), c[-1], bull, bear, neu,
        "BULLISH" if bull >= bear + 5 else "BEARISH" if bear >= bull + 5 else "MIXED"))
    group = None
    for x in res:
        if x["group"] != group:
            group = x["group"]
            print("  [%s]" % group)
        print("    %-28s %-62s %s" % (x["name"], x["text"], {1: "bullish", -1: "bearish", 0: "-"}[x["vote"]]))
    cs = candles([(x[0],) + tuple(x[1:]) for x in rows])
    print("  [candles] " + (", ".join("%s (%s)" % (n, "bullish" if k > 0 else "bearish" if k < 0 else "neutral") for n, k in cs) or "none on the last bars"))
