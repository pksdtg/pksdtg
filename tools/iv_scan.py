#!/usr/bin/env python3
"""Implied volatility and vega across NSE options (index + every F&O stock).

    python3 -I tools/iv_scan.py .claude/skills/pk/pk.py [--top 12]

For each underlying it reads NSE's option chain for the nearest monthly expiry
(the weekly for NIFTY), takes the at-the-money call and put, and prints:
  IV        average of the ATM call and put IV (NSE's own figure)
  HV20      20-day historical (realised) volatility from daily closes, annualised
  IV/HV     above ~1.3 = options rich (better to sell / spread), below ~0.9 = cheap (better to buy)
  vega/lot  rupees one lot gains or loses for a 1-point move in IV (Black-Scholes)
  skew      put IV minus call IV at the money
Reads prices only; never places an order.
"""
import argparse
import datetime as dt
import importlib.util
import json
import math
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

ap = argparse.ArgumentParser()
ap.add_argument("pk_py")
ap.add_argument("--top", type=int, default=12)
a = ap.parse_args()
spec = importlib.util.spec_from_file_location("pk", a.pk_py)
pk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pk)
p, tm = pk.piyush, pk.trader_market
now = p.parse_now(None)
session = tm.NSESession()
INDEXES = {"NIFTY": "^NSEI", "BANKNIFTY": "^NSEBANK"}
N = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))

lots = {}
for line in session.get(tm.NSE_ARCHIVES + "/content/fo/fo_mktlots.csv").decode("utf-8", "replace").splitlines()[1:]:
    c = [x.strip() for x in line.split(",")]
    if len(c) > 2 and c[1] and c[1] != "SYMBOL":
        lot = next((int(x) for x in c[2:] if x.isdigit()), None)
        if lot:
            lots[c[1]] = lot
lots = {k: v for k, v in lots.items() if k in INDEXES or k not in ("FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50")}


def vega(S, K, T, iv):
    s = iv / 100
    d1 = (math.log(S / K) + (0.065 + s * s / 2) * T) / (s * math.sqrt(T))
    return S * math.exp(-d1 * d1 / 2) / math.sqrt(2 * math.pi) * math.sqrt(T) / 100


def hv20(sym):
    y = INDEXES.get(sym) or tm.nse_yahoo(sym)
    req = urllib.request.Request("https://query2.finance.yahoo.com/v8/finance/chart/%s?range=3mo&interval=1d" % urllib.parse.quote(y, safe=".^-"),
                                 headers={"User-Agent": p.UA})
    c = [x for x in json.loads(urllib.request.urlopen(req, timeout=30).read())["chart"]["result"][0]["indicators"]["quote"][0]["close"] if x]
    r = [math.log(b / a) for a, b in zip(c[-21:-1], c[-20:])]
    m = sum(r) / len(r)
    return math.sqrt(sum((x - m) ** 2 for x in r) / (len(r) - 1)) * math.sqrt(252) * 100


def one(sym):
    kind = "Indices" if sym in INDEXES else "Equity"
    for attempt in range(2):
        try:
            exps = session.api("option-chain-contract-info?symbol=%s" % urllib.parse.quote(sym))["expiryDates"]
            if kind == "Equity" or sym == "BANKNIFTY":
                exp = exps[0]
            else:
                exp = exps[0]
            rec = session.api("option-chain-v3?type=%s&symbol=%s&expiry=%s" % (kind, urllib.parse.quote(sym), exp))["records"]
            S = rec["underlyingValue"]
            row = min((r for r in rec["data"] if (r.get("CE") or {}).get("impliedVolatility") and (r.get("PE") or {}).get("impliedVolatility")),
                      key=lambda r: abs(r["strikePrice"] - S))
            K, ce, pe = row["strikePrice"], row["CE"], row["PE"]
            T = max((dt.datetime.strptime(exp, "%d-%b-%Y").replace(hour=15, minute=30) - now).total_seconds(), 3600) / (365 * 86400)
            iv = (ce["impliedVolatility"] + pe["impliedVolatility"]) / 2
            hv = hv20(sym)
            return dict(sym=sym, exp=exp, S=S, K=K, iv=iv, civ=ce["impliedVolatility"], piv=pe["impliedVolatility"], hv=hv,
                        ratio=iv / hv if hv else 0, lot=lots[sym], vega_lot=vega(S, K, T, iv) * lots[sym],
                        ce=ce["lastPrice"], pe=pe["lastPrice"], oi=(ce.get("openInterest") or 0) + (pe.get("openInterest") or 0),
                        days=T * 365)
        except Exception as e:
            err = e
            time.sleep(1.5)
    return dict(sym=sym, error=str(err))


with ThreadPoolExecutor(4) as ex:
    res = list(ex.map(one, sorted(lots)))
ok = [r for r in res if "iv" in r and r["oi"] >= 200]
print("as of %s IST: %d underlyings read, %d with a liquid ATM pair (%d errors)"
      % (now.strftime("%Y-%m-%d %H:%M"), len(res), len(ok), sum(1 for r in res if "error" in r)))
row = lambda r: ("%-11s %-11s spot %9.2f ATM %-7g IV %5.1f (CE %5.1f PE %5.1f skew %+5.1f) HV20 %5.1f IV/HV %4.2f | vega Rs %6.0f/lot per IV pt | lot %5d CE %.2f PE %.2f | %2.0fd OI %d"
                 % (r["sym"], r["exp"], r["S"], r["K"], r["iv"], r["civ"], r["piv"], r["piv"] - r["civ"], r["hv"], r["ratio"],
                    r["vega_lot"], r["lot"], r["ce"], r["pe"], r["days"], r["oi"]))
print("\nINDEX")
for r in ok:
    if r["sym"] in INDEXES:
        print(" " + row(r))
st = [r for r in ok if r["sym"] not in INDEXES]
print("\nRICHEST (IV/HV high: selling or spreads favoured)")
for r in sorted(st, key=lambda r: -r["ratio"])[:a.top]:
    print(" " + row(r))
print("\nCHEAPEST (IV/HV low: buying favoured)")
for r in sorted(st, key=lambda r: r["ratio"])[:a.top]:
    print(" " + row(r))
print("\nHIGHEST IV")
for r in sorted(st, key=lambda r: -r["iv"])[:a.top]:
    print(" " + row(r))
print("\nBIGGEST VEGA PER LOT")
for r in sorted(st, key=lambda r: -r["vega_lot"])[:a.top]:
    print(" " + row(r))
ivs = sorted(r["iv"] for r in st)
if ivs:
    print("\nmedian stock ATM IV %.1f, median IV/HV %.2f" % (ivs[len(ivs) // 2], sorted(r["ratio"] for r in st)[len(st) // 2]))
