#!/usr/bin/env python3
"""Watch one index option (NIFTY by default) for pk's checkpoints and say when it passes all of them.

    python3 tools/watch_option.py .claude/skills/pk/pk.py --expiry 15-Dec-2026 --strike 25950 --type PE

Prints the option's checkpoints on its latest completed 5-minute bar. Prints PASS (once
a day per contract, kept in trader/state/watch_option.json) with entry, stop, target and
the 1-lot loss when every checkpoint passes. Exit code 0 on a new PASS, 1 otherwise.
Reads prices only; never places an order.
"""
import argparse
import datetime
import importlib.util
import json
import os

ap = argparse.ArgumentParser()
ap.add_argument("pk_py")
ap.add_argument("--expiry", required=True, help="e.g. 15-Dec-2026")
ap.add_argument("--strike", type=float, required=True)
ap.add_argument("--type", choices=["CE", "PE"], required=True)
ap.add_argument("--index", default="NIFTY", help="NIFTY, BANKNIFTY, FINNIFTY or MIDCPNIFTY")
ap.add_argument("--state", default="trader/state/watch_option.json")
a = ap.parse_args()
spec = importlib.util.spec_from_file_location("pk", a.pk_py)
pk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pk)
p = pk.piyush
now, cfg = p.parse_now(None), p.read_config("trader/config.json")
ysym, label = pk.INDEXES[a.index]
m = p.evaluate(label, p.fetch_bars(ysym), now)
session = pk.trader_market.NSESession()
side = pk.nifty_direction(m)
rec = session.api("option-chain-v3?type=Indices&symbol=%s&expiry=%s" % (a.index, a.expiry))["records"]
rows = rec.get("data") or []
wall = lambda t: max(rows, key=lambda r: (r.get(t) or {}).get("openInterest") or 0)["strikePrice"] if rows else None
walls = {"ce_wall": wall("CE"), "pe_wall": wall("PE")}
lot = pk.nifty_lot(session, {}, now.date().isoformat(), a.index) or 65
leg = next(((r.get(a.type) or {}) for r in rec["data"] if float(r["strikePrice"]) == a.strike), {})
x = None
if leg.get("identifier"):
    g = session.api("chart-databyindex?index=%s" % leg["identifier"])
    bars = pk.ticks_to_bars(g.get("grapthData") or [], now)
    if len(bars) >= 12:
        fast, slow = p.supertrend(bars, *p.ST_FAST), p.supertrend(bars, *p.ST_SLOW)
        r = p.rsi([b[4] for b in bars])
        smi, sig = p.smi(bars, *p.SMI_ARGS)
        x = {"ltp": leg["lastPrice"], "close": bars[-1][4], "bar": bars[-1][0].strftime("%H:%M"),
             "stop": int(slow[-1][0] * 20) / 20.0,
             "checks": [("Supertrend (7, 0.8) up", fast[-1][1] is True), ("Supertrend (7, 1.6) up", slow[-1][1] is True),
                        ("RSI (14) above 50", r[-1] is not None and r[-1] > 50),
                        ("SMI above signal", None not in (smi[-1], sig[-1]) and smi[-1] > sig[-1]),
                        ("%s agrees" % a.index, side == a.type), ("inside the entry window", pk.in_window(now, cfg))]
             + [(n, ok) for n, ok, _ in pk.guards("option", "long" if a.type == "CE" else "short", rec.get("underlyingValue"), walls, cfg)]
             + [pk.adx_check(m, cfg, a.index)]
             + pk.tf15_checks(a.index, a.type, pk.option_bar_cache(leg["identifier"], bars), cfg, now)[0]
             + [("open interest %d+" % cfg.get("pk_min_option_oi", 5000), (leg.get("openInterest") or 0) >= cfg.get("pk_min_option_oi", 5000))]}
print("%s %.2f (%s bar): side %s | call-OI wall %s, put-OI wall %s" % (a.index, m["close"], m["bar"].strftime("%H:%M"), side, walls["ce_wall"], walls["pe_wall"]))
if not x or not x.get("checks"):
    print("%s %g %s: no chart yet" % (a.expiry, a.strike, a.type))
    raise SystemExit(1)
fails = [n for n, ok in x["checks"] if not ok]
risk = x["close"] - x["stop"]
print("%s %g %s LTP %.2f, %s bar close %.2f: %d of %d checkpoints%s | stop %.2f, target %.2f, 1-lot loss Rs %.0f"
      % (a.expiry, a.strike, a.type, x["ltp"], x["bar"], x["close"], len(x["checks"]) - len(fails), len(x["checks"]),
         (" (failing: %s)" % ", ".join(fails)) if fails else "", x["stop"], x["close"] + 2 * risk, risk * lot))
print("KITE QTY: %d (= 1 lot of %d). Each extra lot adds Rs %.0f to the loss at the stop." % (lot, lot, risk * lot))
if fails:
    raise SystemExit(1)
try:
    with open(a.state, encoding="utf-8") as fh:
        st = json.load(fh)
except (OSError, ValueError):
    st = {}
key = "%s|%s|%s|%g|%s" % (now.date(), a.index, a.expiry, a.strike, a.type) if a.index != "NIFTY" else "%s|%s|%g|%s" % (now.date(), a.expiry, a.strike, a.type)
if st.get(key):
    raise SystemExit(1)
st[key] = x["bar"]
os.makedirs(os.path.dirname(a.state), exist_ok=True)
with open(a.state, "w", encoding="utf-8") as fh:
    json.dump(st, fh)
print("PASS %s %s %g %s all checkpoints at %s: buy ~%.2f, SL %.2f, target %.2f, KITE QTY %d (1 lot), risk Rs %.0f"
      % (a.index, a.expiry[:6], a.strike, a.type, x["bar"], x["ltp"], x["stop"], x["close"] + 2 * risk, lot, risk * lot))
raise SystemExit(0)
