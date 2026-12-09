#!/usr/bin/env python3
"""Daily chart patterns on NSE F&O stocks, with each pick's stock option.

    python3 tools/pattern_scan.py .claude/skills/pk/pk.py --capital 120000

Patterns (bullish, judged on the latest daily bar; today's bar uses the live price):
  cup_handle      U-shaped cup 20-130 bars, 12-35% deep, rims within 5%; handle 3-20 bars in
                  the upper half, under the rim; price within -3%..+5% of the pivot
  high_52w        close above the prior 52-week high on 1.5x+ the 50-day volume
  flat_base       15-40 bars in a range no wider than 12%, close above it on 1.3x+ volume
  asc_triangle    3+ touches of a flat top (within 1.5%), rising swing lows, close above the top
  double_bottom   two lows within 3%, 10+ bars apart, a middle peak 8%+ higher; close above it
  bull_flag       a 12%+ rise in 10 bars or less, a 5-15 bar flag no deeper than 8%, close above it
Each pattern gives a stop (the base low, handle low, flag low or second bottom) and the
stock is sized so a stop costs at most the max loss (config max_loss_per_trade_usd).

For the picks it reads NSE's option chain for the nearest monthly expiry, takes the call
with delta closest to 0.55, and prints its premium, lot, cost, Black-Scholes greeks from
NSE's IV, spread, OI, and what one lot loses if the stock falls to the pattern's stop
(repriced a day later at the same IV). Reads prices only; never places an order.
"""
import argparse
import datetime as dt
import importlib.util
import json
import math
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

ap = argparse.ArgumentParser()
ap.add_argument("pk_py")
ap.add_argument("--capital", type=float, default=120000)
ap.add_argument("--picks", type=int, default=8)
ap.add_argument("--all", action="store_true", help="every liquid NSE stock (pk's universe), not just F&O; options only for F&O names")
a = ap.parse_args()
spec = importlib.util.spec_from_file_location("pk", a.pk_py)
pk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pk)
p, tm = pk.piyush, pk.trader_market
now, cfg = p.parse_now(None), p.read_config("trader/config.json")
MAX_LOSS = float(cfg["max_loss_per_trade_usd"])
POS_CAP = a.capital * 0.75
IST = dt.timedelta(hours=5, minutes=30)
INDEXES = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50"}
session = tm.NSESession()

lots = {}
for line in session.get(tm.NSE_ARCHIVES + "/content/fo/fo_mktlots.csv").decode("utf-8", "replace").splitlines()[1:]:
    c = [x.strip() for x in line.split(",")]
    if len(c) > 2 and c[1] and c[1] not in INDEXES and c[1] != "SYMBOL":
        lot = next((int(x) for x in c[2:] if x.isdigit()), None)
        if lot:
            lots[c[1]] = lot


def daily(sym):
    ys = urllib.parse.quote(tm.nse_yahoo(sym), safe=".^-")
    req = urllib.request.Request("https://query2.finance.yahoo.com/v8/finance/chart/%s?range=1y&interval=1d" % ys,
                                 headers={"User-Agent": p.UA})
    r = json.loads(urllib.request.urlopen(req, timeout=30).read())["chart"]["result"][0]
    q, meta, rows = r["indicators"]["quote"][0], r["meta"], []
    for i, t in enumerate(r["timestamp"]):
        o, h, l, c, v = (q[k][i] for k in ("open", "high", "low", "close", "volume"))
        d = (dt.datetime(1970, 1, 1) + dt.timedelta(seconds=t) + IST).date()
        if c is None and d == now.date() and meta.get("regularMarketPrice"):
            c = meta["regularMarketPrice"]
            h, l, o = max(h or c, meta.get("regularMarketDayHigh") or c), min(l or c, meta.get("regularMarketDayLow") or c), o or c
        if None not in (o, h, l, c):
            rows.append((d, o, h, l, c, v or 0))
    return rows


def vol_x(rows):
    v = [r[5] for r in rows]
    avg = sum(v[-51:-1]) / 50 if len(v) > 51 else 0
    return v[-1] / avg if avg else 0


def cup_handle(rows):
    n = len(rows)
    h, l, c = [r[2] for r in rows], [r[3] for r in rows], [r[4] for r in rows]
    best = None
    for hl in range(3, 21):
        hs = n - hl
        if hs < 25:
            break
        R = max(h[hs - 3:hs + 1])
        ri = hs - 3 + h[hs - 3:hs + 1].index(R)
        for clen in range(20, 131, 5):
            li = ri - clen
            if li < 0:
                break
            L = h[li]
            if abs(R / L - 1) > 0.05:
                continue
            seg = l[li:ri + 1]
            B = min(seg)
            bi = li + seg.index(B)
            depth = (min(L, R) - B) / min(L, R)
            if not (0.12 <= depth <= 0.35) or not (li + clen * 0.25 <= bi <= ri - clen * 0.25):
                continue
            if max(h[li + 1:ri]) > max(L, R) * 1.02:
                continue
            hlow = min(l[ri:n - 1]) if ri < n - 1 else l[ri]
            hhigh = max(h[ri + 1:n - 1]) if ri + 1 < n - 1 else R
            if hhigh > R * 1.02 or (R - hlow) / R > 0.12 or hlow < B + (min(L, R) - B) / 2:
                continue
            pivot = max(R, hhigh)
            if not (pivot * 0.97 <= c[-1] <= pivot * 1.05):
                continue
            cand = {"stop": hlow, "level": pivot, "note": "cup %s-%s %.0f%% deep, handle %d bars" % (rows[li][0], rows[ri][0], depth * 100, hl)}
            if best is None or depth < best[0]:
                best = (depth, cand)
    return best[1] if best else None


def high_52w(rows):
    if len(rows) < 200 or vol_x(rows) < 1.5:
        return None
    prior = max(r[2] for r in rows[:-1])
    if rows[-1][4] > prior:
        return {"stop": min(r[3] for r in rows[-10:]), "level": prior, "note": "new 52-week high above %.2f" % prior}


def flat_base(rows):
    if vol_x(rows) < 1.3:
        return None
    for n in (40, 30, 20, 15):
        base = rows[-n - 1:-1]
        hi, lo = max(r[2] for r in base), min(r[3] for r in base)
        if (hi - lo) / hi <= 0.12 and rows[-1][4] > hi and rows[-2][4] <= hi:
            return {"stop": lo, "level": hi, "note": "%d-bar base %.2f-%.2f (%.0f%% wide)" % (n, lo, hi, (hi - lo) / hi * 100)}


def swings(rows, i0, kind):
    out = []
    for i in range(max(i0, 2), len(rows) - 3):
        v = rows[i][2] if kind == "high" else rows[i][3]
        nb = [rows[j][2] if kind == "high" else rows[j][3] for j in range(i - 2, i + 3) if j != i]
        if (kind == "high" and v >= max(nb)) or (kind == "low" and v <= min(nb)):
            out.append((i, v))
    return out


def asc_triangle(rows):
    i0 = len(rows) - 60
    hs = swings(rows[:-1], i0, "high")
    if len(hs) < 3:
        return None
    top = max(v for _, v in hs)
    touches = [x for x in hs if x[1] >= top * 0.985]
    lows = swings(rows[:-1], touches[0][0] if touches else i0, "low")
    if len(touches) < 3 or len(lows) < 2:
        return None
    rising = all(b[1] > a[1] for a, b in zip(lows, lows[1:]))
    if rising and rows[-1][4] > top and rows[-2][4] <= top:
        return {"stop": lows[-1][1], "level": top, "note": "%d touches of %.2f, lows rising" % (len(touches), top)}


def double_bottom(rows):
    n = len(rows)
    for span in range(15, 70):
        i1 = n - 1 - span
        if i1 < 0:
            break
        seg = rows[i1:n - 1]
        lows = sorted(range(len(seg)), key=lambda k: seg[k][3])[:2]
        a, b = sorted(lows)
        if b - a < 10:
            continue
        l1, l2 = seg[a][3], seg[b][3]
        if abs(l1 / l2 - 1) > 0.03:
            continue
        neck = max(r[2] for r in seg[a:b + 1])
        if neck < min(l1, l2) * 1.08:
            continue
        if rows[-1][4] > neck and max(r[4] for r in rows[i1 + b:n - 1]) <= neck:
            return {"stop": min(l1, l2), "level": neck, "note": "bottoms %.2f and %.2f, neckline %.2f" % (l1, l2, neck)}


def bull_flag(rows):
    n = len(rows)
    for fl in range(5, 16):
        flag = rows[n - 1 - fl:n - 1]
        pole = rows[n - 1 - fl - 10:n - fl]
        if len(pole) < 10:
            continue
        rise = flag[0][4] / min(r[3] for r in pole) - 1
        top, bot = max(r[2] for r in flag), min(r[3] for r in flag)
        if rise >= 0.12 and (top - bot) / top <= 0.08 and rows[-1][4] > top:
            return {"stop": bot, "level": top, "note": "+%.0f%% pole, %d-bar flag %.0f%% deep" % (rise * 100, fl, (top - bot) / top * 100)}


PATTERNS = [("cup_handle", cup_handle), ("high_52w", high_52w), ("flat_base", flat_base),
            ("asc_triangle", asc_triangle), ("double_bottom", double_bottom), ("bull_flag", bull_flag)]


def one(sym):
    try:
        rows = daily(sym)
    except Exception:
        return sym, None, []
    if len(rows) < 120:
        return sym, None, []
    found = []
    for name, fn in PATTERNS:
        try:
            r = fn(rows)
        except Exception:
            r = None
        if r:
            found.append((name, r))
    return sym, rows, found


with ThreadPoolExecutor(8) as ex:
    universe = sorted(set(pk.liquid_universe("trader/universe.txt")[0]) | set(lots)) if a.all else sorted(lots)
    res = list(ex.map(one, universe))
hits = [(s, rows, f) for s, rows, f in res if f]
print("as of %s IST: %d stocks read, %d with a bullish pattern" % (now.strftime("%Y-%m-%d %H:%M"), sum(1 for r in res if r[1]), len(hits)))
from collections import Counter
print("by pattern:", dict(Counter(name for _, _, f in hits for name, _ in f)))
picks = []
for s, rows, f in hits:
    last = rows[-1][4]
    closes = [r[4] for r in rows]
    trend = last > p.ema(closes, 50)[-1]
    stop = max(x["stop"] for _, x in f)  # the tightest valid stop
    risk = last - stop
    if risk <= 0 or risk / last > 0.12:
        continue
    qty = int(min(MAX_LOSS // risk, POS_CAP // last))
    gaps = sorted((rows[i][1] / rows[i - 1][4] - 1) * 100 for i in range(len(rows) - 120, len(rows)))
    picks.append(dict(sym=s, last=last, pats=f, stop=stop, risk_pct=risk / last * 100, qty=qty, vol=vol_x(rows),
                      trend=trend, gap5=gaps[len(gaps) // 20], score=len(f) * 2 + min(vol_x(rows), 4) + (1 if trend else 0) - risk / last * 20))
picks.sort(key=lambda x: -x["score"])
print("PICKS (stock sized to Rs %.0f max loss and a Rs %.0f position cap):" % (MAX_LOSS, POS_CAP))
N = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs(S, K, T, iv):
    s = iv / 100
    d1 = (math.log(S / K) + (0.065 + s * s / 2) * T) / (s * math.sqrt(T))
    d2 = d1 - s * math.sqrt(T)
    price = S * N(d1) - K * math.exp(-0.065 * T) * N(d2)
    pdf = math.exp(-d1 * d1 / 2) / math.sqrt(2 * math.pi)
    theta = (-S * pdf * s / (2 * math.sqrt(T)) - 0.065 * K * math.exp(-0.065 * T) * N(d2)) / 365
    return price, N(d1), theta, S * pdf * math.sqrt(T) / 100


for x in picks[:a.picks]:
    print("\n%-11s Rs %.2f | %s | volume %.1fx | %s 50-day EMA | stop %.2f (%.1f%%) -> %d shares = Rs %.0f, loss at stop Rs %.0f | 5%%-worst gap %.1f%%"
          % (x["sym"], x["last"], ", ".join(n for n, _ in x["pats"]), x["vol"], "above" if x["trend"] else "below", x["stop"],
             x["risk_pct"], x["qty"], x["qty"] * x["last"], x["qty"] * (x["last"] - x["stop"]), x["gap5"]))
    for n, d in x["pats"]:
        print("    %s: %s, level %.2f, stop %.2f" % (n, d["note"], d["level"], d["stop"]))
    if x["sym"] not in lots:
        print("    option: none (not in F&O)")
        continue
    try:
        exp = session.api("option-chain-contract-info?symbol=%s" % urllib.parse.quote(x["sym"]))["expiryDates"][0]
        rec = session.api("option-chain-v3?type=Equity&symbol=%s&expiry=%s" % (urllib.parse.quote(x["sym"]), exp))["records"]
        S = rec["underlyingValue"]
        T = max((dt.datetime.strptime(exp, "%d-%b-%Y").replace(hour=15, minute=30) - now).total_seconds(), 3600) / (365 * 86400)
        best = None
        for r in rec["data"]:
            o = r.get("CE") or {}
            if not o.get("impliedVolatility") or not o.get("lastPrice"):
                continue
            pr, de, th, ve = bs(S, r["strikePrice"], T, o["impliedVolatility"])
            if best is None or abs(de - 0.55) < abs(best[1] - 0.55):
                best = (r["strikePrice"], de, th, ve, o)
        K, de, th, ve, o = best
        lot = lots[x["sym"]]
        bid, ask = o.get("buyPrice1") or o["lastPrice"], o.get("sellPrice1") or o["lastPrice"]
        mid = (bid + ask) / 2
        at_stop = bs(x["stop"], K, max(T - 1 / 365, 1e-4), o["impliedVolatility"])[0]
        print("    option %s %g CE: ltp %.2f (bid %.2f / ask %.2f, spread %.1f%%) x lot %d = Rs %.0f | delta %.2f (Rs %.0f per Rs 1 move) theta Rs %.0f/day vega %.2f IV %.1f | OI %s vol %s | if the stock hits the stop: about Rs %.0f per lot"
              % (exp, K, o["lastPrice"], bid, ask, (ask - bid) / mid * 100 if mid else 0, lot, o["lastPrice"] * lot, de, de * lot,
                 th * lot, ve, o["impliedVolatility"], o.get("openInterest"), o.get("totalTradedVolume"), (at_stop - mid) * lot))
    except Exception as e:
        print("    option: not read (%s)" % e)
