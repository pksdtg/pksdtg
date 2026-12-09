#!/usr/bin/env python3
"""Watch stock holdings that carry GTT stop and target orders.

    python3 tools/watch_holdings.py                 # status of every holding
    python3 tools/watch_holdings.py --events        # plus EVENT lines, each once

Holdings live in trader/holdings.json:
    [{"symbol": "ETERNAL", "qty": 48, "entry": 402.20, "stop": 360.80, "target": 440.0}, ...]
"target" may be null (then 2R from the entry is shown as a reference).

Events, once each per holding (state in trader/state/watch_holdings.json): price within
1% of the stop, at or under the stop (the GTT should have fired: check Kite), within 1%
of the target, at or over the target, and P&L across a Rs 1,000 step for the whole book.
Reads prices only; never places or changes an order.
"""
import argparse
import datetime
import json
import os
import urllib.parse
import urllib.request

UA = "Mozilla/5.0 (compatible; day-trader-skill/2.0)"
IST = datetime.timedelta(hours=5, minutes=30)


def quote(sym):
    ys = urllib.parse.quote(sym.upper() + ".NS", safe=".^-")
    req = urllib.request.Request("https://query2.finance.yahoo.com/v8/finance/chart/%s?range=1d&interval=1m" % ys,
                                 headers={"User-Agent": UA})
    m = json.loads(urllib.request.urlopen(req, timeout=20).read())["chart"]["result"][0]["meta"]
    return m["regularMarketPrice"], m.get("chartPreviousClose"), m.get("regularMarketDayLow"), m.get("regularMarketDayHigh")


def rs(x):
    return "{:+,.0f}".format(x)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--file", default="trader/holdings.json")
    ap.add_argument("--state", default="trader/state/watch_holdings.json")
    ap.add_argument("--events", action="store_true")
    a = ap.parse_args()
    with open(a.file, encoding="utf-8") as fh:
        book = json.load(fh)
    now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) + IST
    try:
        with open(a.state, encoding="utf-8") as fh:
            st = json.load(fh)
    except (OSError, ValueError):
        st = {}
    events, total = [], 0.0
    print("holdings at %s IST" % now.strftime("%Y-%m-%d %H:%M"))
    for h in book:
        sym, qty, entry, stop = h["symbol"].upper(), h["qty"], h["entry"], h["stop"]
        target = h.get("target") or round(entry + 2 * (entry - stop), 2)
        try:
            ltp, prev, lo, hi = quote(sym)
        except Exception as e:
            print("  %-11s no quote (%s)" % (sym, e))
            continue
        pnl = (ltp - entry) * qty
        total += pnl
        print("  %-11s %5d @ %9.2f | LTP %9.2f (day %+.2f%%, %.2f-%.2f) | P&L Rs %s | SL %.2f (%.1f%% away) | target %.2f%s (%.1f%% away)"
              % (sym, qty, entry, ltp, (ltp / prev - 1) * 100 if prev else 0, lo or 0, hi or 0, rs(pnl), stop,
                 (ltp / stop - 1) * 100, target, "" if h.get("target") else " (2R ref)", (target / ltp - 1) * 100))
        key = "%s|%.2f|%d" % (sym, entry, qty)
        flags = set(st.get(key, []))
        for name, cond, text in [
            ("sl", ltp <= stop, "%s %.2f is at/under the SL %.2f: the GTT should have fired, check Kite" % (sym, ltp, stop)),
            ("near_sl", ltp <= stop * (1.002 if h.get("intraday") else 1.01), "%s %.2f is close to the SL %.2f" % (sym, ltp, stop)),
            ("tgt", ltp >= target, "%s %.2f reached the target %.2f: the GTT should have fired, check Kite" % (sym, ltp, target)),
            ("near_tgt", ltp >= target * (0.998 if h.get("intraday") else 0.99), "%s %.2f is close to the target %.2f" % (sym, ltp, target)),
            ("flat", bool(h.get("intraday")) and now.time() >= datetime.time(15, 10),
             "%s is an intraday (MIS) position and it is past 15:10: close it before the broker's auto square-off" % sym),
        ]:
            if cond and name not in flags:
                events.append(text)
                flags.add(name)
        st[key] = sorted(flags)
    band = int(total // 1000) if total >= 0 else -int(-total // 1000)
    if band != st.get("_band", 0):
        events.append("book P&L now Rs %s" % rs(total))
    st["_band"] = band
    print("book P&L Rs %s" % rs(total))
    if not a.events:
        return 0
    os.makedirs(os.path.dirname(a.state), exist_ok=True)
    with open(a.state, "w", encoding="utf-8") as fh:
        json.dump(st, fh, indent=1)
    for e in events:
        print("EVENT " + e)
    print("PUSH Holdings P&L Rs %s%s" % (rs(total), (" | " + events[0])[:150] if events else ""))
    return 0 if events else 1


if __name__ == "__main__":
    raise SystemExit(main())
