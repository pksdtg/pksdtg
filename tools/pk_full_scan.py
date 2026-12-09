#!/usr/bin/env python3
"""One pass of everything pk looks at, for a live brief.

    python3 tools/pk_full_scan.py .claude/skills/pk/pk.py            # NIFTY 200
    python3 tools/pk_full_scan.py .claude/skills/pk/pk.py --all      # every liquid NSE stock

Prints: NIFTY's 5-minute side; stocks passing all seven checkpoints (clean first),
stocks waiting only on NIFTY, stocks whose own chart is fully down (short side, info);
then NIFTY options for the nearest expiry and the one after: the open-interest picture
(put-call ratio, biggest call and put OI, where OI was added today, max pain) and the
Rs 100-150 options on both sides with pk's checkpoints.
"""
import argparse
import importlib.util
import sys
import time
from concurrent.futures import ThreadPoolExecutor

ap = argparse.ArgumentParser()
ap.add_argument("pk_py")
ap.add_argument("--all", action="store_true")
ap.add_argument("--premium", default="100-150")
a = ap.parse_args()
spec = importlib.util.spec_from_file_location("pk", a.pk_py)
pk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pk)
p, tm = pk.piyush, pk.trader_market
t0 = time.time()
now, cfg = p.parse_now(None), p.read_config("trader/config.json")
if a.all:
    syms, _ = pk.liquid_universe("trader/universe.txt", today=now.date())
else:
    st = pk.load_state(pk.STATE)
    syms = pk.nifty200(tm.NSESession(), st, now.date().isoformat())
    pk.save_state(pk.STATE, st)
m = p.evaluate("NIFTY 50", p.fetch_bars(p.INDEX), now)
print("NIFTY %.2f (5-min %s bar): Supertrends %s/%s, RSI %.1f, SMI %.1f vs signal %.1f -> side %s"
      % (m["close"], m["bar"].strftime("%H:%M"), "up" if m["st_fast"][1] else "down", "up" if m["st_slow"][1] else "down",
         m["rsi"], m["smi"], m["signal"], pk.nifty_direction(m)))


def one(s):
    try:
        return s, p.evaluate(s, p.fetch_bars(s), now)
    except Exception:
        return s, None


with ThreadPoolExecutor(8) as ex:
    evs = [x for x in ex.map(one, syms) if x[1]]
full, near, down = [], [], []
for s, ev in evs:
    cps, w = p.checkpoints(ev, m, cfg, now)
    item = (s, ev, w, p.confirm_score(ev), p.plan(ev, cfg) if ev["st_slow"][1] else None)
    if all(ok for _, ok, _ in cps):
        full.append(item)
    elif all(ok for n, ok, _ in cps if n != "NIFTY 50 agrees"):
        near.append(item)
    if ev["st_fast"][1] is False and ev["st_slow"][1] is False and ev["rsi"] < 50 and ev["smi"] < ev["signal"]:
        down.append((s, ev))
print("stocks checked %d of %d in %ds" % (len(evs), len(syms), time.time() - t0))


def show(tag, lst, n):
    lst = sorted([x for x in lst if x[4] and x[4]["qty"] > 0], key=lambda x: (len(x[2]) > 0, -x[3][0], x[4]["risk"] / x[4]["entry"]))
    for s, ev, w, sc, pl in lst[:n]:
        print("  %s %-11s Rs %9.2f stop %9.2f (%.2f%%) tgt %9.2f qty %5d = Rs %6.0f loss Rs %4.0f RSI %.1f SMI %.1f confirm %d/%d %s"
              % (tag, s, pl["entry"], pl["stop"], pl["risk"] / pl["entry"] * 100, pl["target"], pl["qty"], pl["cost"],
                 pl["max_loss"], ev["rsi"], ev["smi"], sc[0], sc[1], "; ".join(w)[:60]))


print("FULL PASS %d (clean %d)" % (len(full), sum(1 for x in full if not x[2])))
show("F", full, 10)
print("WAITING ON NIFTY %d (clean %d)" % (len(near), sum(1 for x in near if not x[2])))
show("N", near, 6)
sh = []
for s, ev in down:
    stop = ev["st_slow"][0]
    risk = stop - ev["close"]
    if risk > 0 and ev["rsi"] >= 25 and ev["smi"] > -60:
        sh.append((risk / ev["close"], s, ev, stop, risk))
print("OWN CHART FULLY DOWN %d (short side, info)" % len(down))
for r, s, ev, stop, risk in sorted(sh)[:6]:
    q = int(min(cfg["max_loss_per_trade_usd"] // risk, 75000 // ev["close"]))
    print("  S %-11s Rs %9.2f stop(above) %9.2f (%.2f%%) tgt %9.2f qty %4d loss Rs %4.0f RSI %.1f SMI %.1f"
          % (s, ev["close"], stop, r * 100, ev["close"] - 2 * risk, q, q * risk, ev["rsi"], ev["smi"]))

lo, hi = (float(x) for x in a.premium.split("-"))
session = tm.NSESession()
for skip in (0, 1):
    try:
        o = pk.option_scan(session, m, now, lo, hi, cfg, 65, "both", 12, skip)
    except Exception as e:
        print("options error:", e)
        continue
    rows = session.api("option-chain-v3?type=Indices&symbol=NIFTY&expiry=%s"
                       % __import__("datetime").datetime.strptime(o["expiry"], "%Y-%m-%d").strftime("%d-%b-%Y"))["records"]["data"]
    oi = lambda r, t: (r.get(t) or {}).get("openInterest") or 0
    chg = lambda r, t: (r.get(t) or {}).get("changeinOpenInterest") or 0
    top = lambda f, t: [int(r["strikePrice"]) for r in sorted(rows, key=lambda r: -f(r, t))[:3]]
    strikes = [r["strikePrice"] for r in rows]
    pain = min(strikes, key=lambda k: sum(oi(r, "CE") * max(0, k - r["strikePrice"]) + oi(r, "PE") * max(0, r["strikePrice"] - k) for r in rows))
    print("OPTIONS %s (spot %s): PCR %.2f | most call OI %s | most put OI %s | call OI added today %s | put OI added today %s | max pain %d"
          % (o["expiry"], o["spot"], o["pcr"] or 0, top(oi, "CE"), top(oi, "PE"), top(chg, "CE"), top(chg, "PE"), pain))
    for x in o["options"]:
        if x.get("checks"):
            r = x["close"] - x["stop"]
            print("  %s %s ltp %.2f close %.2f bars %d pass %s fails %s confirm %s IV %s OI %s (chg %s) stop %.2f tgt %.2f loss1lot %.0f"
                  % (x["strike"], x["type"], x["ltp"], x["close"], x["bars"], x.get("pass"), [n for n, ok in x["checks"] if not ok],
                     x["confirm"], x.get("iv"), x.get("oi"), x.get("oi_change"), x["stop"], x["close"] + 2 * r, r * 65))
        else:
            print("  %s %s ltp %.2f %s" % (x["strike"], x["type"], x["ltp"],
                  "error: %s" % x["error"] if x.get("error") else "bars %s" % x.get("bars")))
