#!/usr/bin/env python3
"""Daily chart patterns and candlestick signals on NSE stocks, with each pick's stock option.

    python3 tools/pattern_scan.py .claude/skills/pk/pk.py --capital 80000 [--all] [--side long|short|both]

Chart patterns, judged on the latest daily bar (today's bar uses the live price). Each gives an
entry level, a stop and a measured-move target, the same way the usual cheat-sheet draws them.

  Bullish (buy / call side)
    cup_handle        U-shaped cup 20-130 bars, 12-35% deep, rims within 5%; handle 3-20 bars
    high_52w          close above the prior 52-week high on 1.5x+ the 50-day volume
    flat_base         15-40 bars in a range no wider than 12%, close above it on 1.3x+ volume
    asc_triangle      3+ touches of a flat top, rising swing lows, close above the top
    double_bottom     two lows within 3%, 10+ bars apart, neckline 8%+ higher; close above it
    inv_head_shoulders three swing lows, the middle 3%+ lower, close above the neckline
    falling_wedge     both trend lines falling and converging, close above the upper line
    bull_rectangle    after an 8%+ rise, a 15-40 bar box (2+ touches each side), close above it
    bull_flag         a 12%+ pole in 10 bars or less, a 5-15 bar flag, close above the flag
    bull_pennant      a 10%+ pole, then a converging 5-15 bar pennant, close above it
    sym_triangle_up   falling highs and rising lows converging, close above the upper line
  Bearish (sell / put side)
    double_top        two highs within 3%, a trough 8%+ lower, close below the trough
    head_shoulders    three swing highs, the middle 3%+ higher, close below the neckline
    rising_wedge      both trend lines rising and converging, close below the lower line
    bear_rectangle    after an 8%+ fall, a 15-40 bar box, close below it
    bear_flag         a 12%+ fall in 10 bars or less, a 5-15 bar flag, close below it
    bear_pennant      a 10%+ fall, then a converging pennant, close below it
    desc_triangle     a flat bottom with falling highs, close below the bottom
    sym_triangle_down falling highs and rising lows converging, close below the lower line

Candlestick signals on the last bars (shown as confirmation, scored when they agree):
  bullish  hammer, inverted hammer, bullish engulfing, piercing line, morning star,
           three white soldiers, bullish marubozu
  bearish  shooting star, hanging man, bearish engulfing, dark cloud cover, evening star,
           three black crows, bearish marubozu
  neutral  doji (indecision)
Today's candle is still forming during market hours, so read it again after 15:30.

Each pick is sized so a stop costs at most the max loss (config max_loss_per_trade_usd).
Shorting a stock overnight is not possible in the cash market, so for a bearish pick the
1-2 day route is the put option (or an intraday MIS short).

For the picks it reads NSE's option chain for the nearest monthly expiry, takes the call
(bullish) or put (bearish) with delta closest to +/-0.55, and prints its premium, lot, cost,
Black-Scholes greeks from NSE's IV, spread, OI, and what one lot loses if the stock reaches the
pattern's stop (repriced a day later at the same IV). Reads prices only; never places an order.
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
ap.add_argument("--side", choices=["long", "short", "both"], default="both")
a = ap.parse_args()
spec = importlib.util.spec_from_file_location("pk", a.pk_py)
pk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pk)
p, tm = pk.piyush, pk.trader_market
import os  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.abspath(a.pk_py)))
import studies  # noqa: E402
now, cfg = p.parse_now(None), p.read_config("trader/config.json")
MAX_LOSS = float(cfg["max_loss_per_trade_usd"])
POS_CAP = a.capital * 0.9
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


def swings(rows, i0, kind, k=2):
    out = []
    for i in range(max(i0, k), len(rows) - k - 1):
        v = rows[i][2] if kind == "high" else rows[i][3]
        nb = [rows[j][2] if kind == "high" else rows[j][3] for j in range(i - k, i + k + 1) if j != i]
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


def fit(pts):
    xs, ys = [x for x, _ in pts], [y for _, y in pts]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    den = sum((x - mx) ** 2 for x in xs) or 1
    sl = sum((x - mx) * (y - my) for x, y in pts) / den
    return sl, my - sl * mx


def double_top(rows):
    n = len(rows)
    for span in range(15, 70):
        i1 = n - 1 - span
        if i1 < 0:
            break
        seg = rows[i1:n - 1]
        tops = sorted(range(len(seg)), key=lambda k: -seg[k][2])[:2]
        a, b = sorted(tops)
        if b - a < 10:
            continue
        h1, h2 = seg[a][2], seg[b][2]
        if abs(h1 / h2 - 1) > 0.03:
            continue
        trough = min(r[3] for r in seg[a:b + 1])
        if trough > max(h1, h2) * 0.92:
            continue
        if rows[-1][4] < trough and min(r[4] for r in rows[i1 + b:n - 1]) >= trough:
            top = max(h1, h2)
            return {"side": "short", "stop": top, "level": trough, "target": trough - (top - trough),
                    "note": "tops %.2f and %.2f, neckline %.2f" % (h1, h2, trough)}


def head_shoulders(rows, inverse=False):
    n = len(rows)
    key, other = ("low", 3) if inverse else ("high", 2)
    pts = swings(rows[:-1], n - 120, key, 4)
    if len(pts) < 3:
        return None
    (ia, va), (ib, vb), (ic, vc) = pts[-3:]
    if n - 1 - ic > 25 or ib - ia < 5 or ic - ib < 5 or abs(va / vc - 1) > 0.05:
        return None
    if inverse and not (vb < va * 0.97 and vb < vc * 0.97):
        return None
    if not inverse and not (vb > va * 1.03 and vb > vc * 1.03):
        return None
    pick = max if inverse else min
    t1 = pick(range(ia, ib + 1), key=lambda i: rows[i][2 if inverse else 3] * (1 if inverse else 1))
    t2 = pick(range(ib, ic + 1), key=lambda i: rows[i][2 if inverse else 3])
    k = 2 if inverse else 3
    sl, b0 = fit([(t1, rows[t1][k]), (t2, rows[t2][k])])
    neck, neck_prev, neck_head = sl * (n - 1) + b0, sl * (n - 2) + b0, sl * ib + b0
    c, cp = rows[-1][4], rows[-2][4]
    if inverse and c > neck and cp <= neck_prev:
        return {"side": "long", "stop": vc, "level": neck, "target": neck + (neck_head - vb),
                "note": "shoulders %.2f / %.2f, head %.2f, neckline %.2f" % (va, vc, vb, neck)}
    if not inverse and c < neck and cp >= neck_prev:
        return {"side": "short", "stop": vc, "level": neck, "target": neck - (vb - neck_head),
                "note": "shoulders %.2f / %.2f, head %.2f, neckline %.2f" % (va, vc, vb, neck)}


def inv_head_shoulders(rows):
    return head_shoulders(rows, inverse=True)


def wedge_triangle(rows):
    """Rising/falling wedges and descending/symmetrical triangles from fitted swing lines."""
    n, c, cp = len(rows), rows[-1][4], rows[-2][4]
    for lb in (20, 30, 45, 60):
        i0 = n - 1 - lb
        if i0 < 5:
            continue
        hs, ls = swings(rows[:-1], i0, "high", 3), swings(rows[:-1], i0, "low", 3)
        if len(hs) < 2 or len(ls) < 2 or hs[-1][0] - hs[0][0] < lb * 0.4 or ls[-1][0] - ls[0][0] < lb * 0.4:
            continue
        sh, bh = fit(hs)
        sl, bl = fit(ls)
        up, lo = sh * (n - 1) + bh, sl * (n - 1) + bl
        upp, lop = sh * (n - 2) + bh, sl * (n - 2) + bl
        w0, w1 = (sh * i0 + bh) - (sl * i0 + bl), up - lo
        if w0 <= 0 or w1 <= 0 or w1 >= w0 * 0.85:
            continue
        ph, pl, flat = sh / c * 100, sl / c * 100, 0.03
        top, bot = max(v for _, v in hs), min(v for _, v in ls)
        info = "%d bars, upper %.2f, lower %.2f" % (lb, up, lo)
        if ph < 0 and pl < 0 and ph < pl and c > up and cp <= upp:
            return {"name": "falling_wedge", "side": "long", "stop": ls[-1][1], "level": up, "target": top, "note": info}
        if ph > 0 and pl > 0 and pl > ph and c < lo and cp >= lop:
            return {"name": "rising_wedge", "side": "short", "stop": hs[-1][1], "level": lo, "target": bot, "note": info}
        if abs(pl) <= flat and ph < -flat and c < lo and cp >= lop:
            return {"name": "desc_triangle", "side": "short", "stop": hs[-1][1], "level": lo, "target": lo - w0, "note": info}
        if ph < -flat and pl > flat and c > up and cp <= upp:
            return {"name": "sym_triangle_up", "side": "long", "stop": ls[-1][1], "level": up, "target": up + w0, "note": info}
        if ph < -flat and pl > flat and c < lo and cp >= lop:
            return {"name": "sym_triangle_down", "side": "short", "stop": hs[-1][1], "level": lo, "target": lo - w0, "note": info}


def rectangle(rows, bull):
    n = len(rows)
    for m in (40, 30, 20, 15):
        if n < m + 25:
            continue
        base = rows[-m - 1:-1]
        hi, lo = max(r[2] for r in base), min(r[3] for r in base)
        if (hi - lo) / hi > 0.10:
            continue
        if sum(1 for r in base if r[2] >= hi * 0.99) < 2 or sum(1 for r in base if r[3] <= lo * 1.01) < 2:
            continue
        before = rows[-m - 21][4]
        trend = base[0][4] / before - 1
        c, cp = rows[-1][4], rows[-2][4]
        mid = (hi + lo) / 2
        if bull and trend >= 0.08 and c > hi and cp <= hi:
            return {"side": "long", "stop": mid, "level": hi, "target": hi + (hi - lo), "note": "%d-bar box %.2f-%.2f after +%.0f%%" % (m, lo, hi, trend * 100)}
        if not bull and trend <= -0.08 and c < lo and cp >= lo:
            return {"side": "short", "stop": mid, "level": lo, "target": lo - (hi - lo), "note": "%d-bar box %.2f-%.2f after %.0f%%" % (m, lo, hi, trend * 100)}


def bull_rectangle(rows):
    return rectangle(rows, True)


def bear_rectangle(rows):
    return rectangle(rows, False)


def flag_pennant(rows, bull, pennant):
    n = len(rows)
    for fl in range(5, 16):
        flag = rows[n - 1 - fl:n - 1]
        pole = rows[n - 1 - fl - 10:n - fl]
        if len(pole) < 10:
            continue
        top, bot = max(r[2] for r in flag), min(r[3] for r in flag)
        if (top - bot) / top > (0.10 if pennant else 0.08):
            continue
        h1, h2 = flag[:fl // 2], flag[fl // 2:]
        conv = max(r[2] for r in h1) > max(r[2] for r in h2) and min(r[3] for r in h1) < min(r[3] for r in h2)
        if pennant and not conv:
            continue
        c = rows[-1][4]
        if bull:
            move = flag[0][4] / min(r[3] for r in pole) - 1
            if move >= (0.10 if pennant else 0.12) and c > top:
                return {"side": "long", "stop": bot, "level": top, "target": c + (flag[0][4] - min(r[3] for r in pole)),
                        "note": "+%.0f%% pole, %d-bar %s" % (move * 100, fl, "pennant" if pennant else "flag")}
        else:
            move = 1 - flag[0][4] / max(r[2] for r in pole)
            if move >= (0.10 if pennant else 0.12) and c < bot:
                return {"side": "short", "stop": top, "level": bot, "target": c - (max(r[2] for r in pole) - flag[0][4]),
                        "note": "-%.0f%% pole, %d-bar %s" % (move * 100, fl, "pennant" if pennant else "flag")}


def bull_pennant(rows):
    return flag_pennant(rows, True, True)


def bear_flag(rows):
    return flag_pennant(rows, False, False)


def bear_pennant(rows):
    return flag_pennant(rows, False, True)


def candles(rows):
    """Candlestick signals on the last three daily bars: list of (name, +1 bullish / -1 bearish / 0)."""
    out = []
    (o2, h2, l2, c2), (o1, h1, l1, c1), (o, h, l, c) = [r[1:5] for r in rows[-3:]]
    rng = h - l or 1e-9
    body, up, dn = abs(c - o), h - max(o, c), min(o, c) - l
    body1 = abs(c1 - o1)
    down_before = c1 < rows[-6][4]
    up_before = c1 > rows[-6][4]
    if body <= 0.1 * rng:
        out.append(("doji", 0))
    if dn >= 2 * body and up <= max(body, 0.1 * rng) and body > 0.05 * rng:
        out.append(("hammer", 1) if down_before else ("hanging man", -1) if up_before else None)
    if up >= 2 * body and dn <= max(body, 0.1 * rng) and body > 0.05 * rng:
        out.append(("inverted hammer", 1) if down_before else ("shooting star", -1) if up_before else None)
    if c1 < o1 and c > o and o <= c1 and c >= o1 and body > body1:
        out.append(("bullish engulfing", 1))
    if c1 > o1 and c < o and o >= c1 and c <= o1 and body > body1:
        out.append(("bearish engulfing", -1))
    if c1 < o1 and c > o and o < c1 and (o1 + c1) / 2 < c < o1:
        out.append(("piercing line", 1))
    if c1 > o1 and c < o and o > c1 and o1 < c < (o1 + c1) / 2:
        out.append(("dark cloud cover", -1))
    b2, rng1 = abs(c2 - o2), (h1 - l1) or 1e-9
    if c2 < o2 and b2 > 0.6 * ((h2 - l2) or 1e-9) and body1 <= 0.3 * rng1 and c > o and c > (o2 + c2) / 2:
        out.append(("morning star", 1))
    if c2 > o2 and b2 > 0.6 * ((h2 - l2) or 1e-9) and body1 <= 0.3 * rng1 and c < o and c < (o2 + c2) / 2:
        out.append(("evening star", -1))
    if c2 > o2 and c1 > o1 and c > o and c > c1 > c2 and o2 < o1 < c2 and o1 < o < c1:
        out.append(("three white soldiers", 1))
    if c2 < o2 and c1 < o1 and c < o and c < c1 < c2 and c2 < o1 < o2 and c1 < o < o1:
        out.append(("three black crows", -1))
    if body >= 0.9 * rng and rng / c > 0.015:
        out.append(("bullish marubozu", 1) if c > o else ("bearish marubozu", -1))
    return [x for x in out if x]


PATTERNS = [("cup_handle", cup_handle), ("high_52w", high_52w), ("flat_base", flat_base),
            ("asc_triangle", asc_triangle), ("double_bottom", double_bottom), ("bull_flag", bull_flag),
            ("inv_head_shoulders", inv_head_shoulders), ("bull_rectangle", bull_rectangle), ("bull_pennant", bull_pennant),
            ("double_top", double_top), ("head_shoulders", head_shoulders), ("bear_rectangle", bear_rectangle),
            ("bear_flag", bear_flag), ("bear_pennant", bear_pennant), ("wedge_triangle", wedge_triangle)]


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
            r.setdefault("side", "long")
            found.append((r.get("name", name), r))
    return sym, rows, found


with ThreadPoolExecutor(8) as ex:
    universe = sorted(set(pk.liquid_universe("trader/universe.txt")[0]) | set(lots)) if a.all else sorted(lots)
    res = list(ex.map(one, universe))
hits = [(s, rows, f) for s, rows, f in res if f]
print("as of %s IST: %d stocks read, %d with a chart pattern" % (now.strftime("%Y-%m-%d %H:%M"), sum(1 for r in res if r[1]), len(hits)))
from collections import Counter
print("by pattern:", dict(Counter(name for _, _, f in hits for name, _ in f)))
picks = []
for s_, rows, f in hits:
    last = rows[-1][4]
    closes = [r[4] for r in rows]
    ema50 = p.ema(closes, 50)[-1]
    cs = candles(rows)
    for side in ("long", "short"):
        pats = [(n, d) for n, d in f if d["side"] == side]
        if not pats or a.side not in (side, "both"):
            continue
        sign = 1 if side == "long" else -1
        stop = max(d["stop"] for _, d in pats) if side == "long" else min(d["stop"] for _, d in pats)
        risk = (last - stop) * sign
        if risk <= 0 or risk / last > 0.12:
            continue
        targets = [d.get("target") for _, d in pats if d.get("target")]
        target = (min(targets) if side == "long" else max(targets)) if targets else last + sign * 2 * risk
        trend = (last > ema50) if side == "long" else (last < ema50)
        agree = sum(1 for _, k in cs if k == sign)
        try:
            st = studies.all_studies(*([r[k] for r in rows] for k in range(1, 6)))
            sb, sr, _ = studies.tally(st)
        except Exception:
            st, sb, sr = [], 0, 0
        votes = (sb - sr) * sign
        against = sum(1 for _, k in cs if k == -sign)
        qty = int(min(MAX_LOSS // risk, POS_CAP // last))
        gaps = sorted((rows[i][1] / rows[i - 1][4] - 1) * 100 for i in range(len(rows) - 120, len(rows)))
        picks.append(dict(sym=s_, side=side, last=last, pats=pats, stop=stop, target=target, risk_pct=risk / last * 100, qty=qty,
                          vol=vol_x(rows), trend=trend, candles=cs, votes=(sb, sr), gap5=gaps[len(gaps) // 20] if side == "long" else gaps[-len(gaps) // 20],
                          score=len(pats) * 2 + min(vol_x(rows), 4) + (1 if trend else 0) + agree - against + votes / 6 - risk / last * 20))
picks.sort(key=lambda x: -x["score"])
print("Candlestick signals today (all stocks read):", dict(Counter(n for _, rows, _ in res if rows for n, _ in candles(rows))))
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
    sign = 1 if x["side"] == "long" else -1
    print("\n%-11s %s Rs %.2f | %s | volume %.1fx | %s 50-day EMA | stop %.2f (%.1f%%) target %.2f (%+.1f%%) -> %d shares = Rs %.0f, loss at stop Rs %.0f | 5%%-worst gap %.1f%%"
          % (x["sym"], "BUY " if sign > 0 else "SELL", x["last"], ", ".join(n for n, _ in x["pats"]), x["vol"],
             "above" if x["last"] > 0 and x["trend"] == (sign > 0) else "below", x["stop"], x["risk_pct"], x["target"],
             (x["target"] / x["last"] - 1) * 100, x["qty"], x["qty"] * x["last"], x["qty"] * x["risk_pct"] * x["last"] / 100, x["gap5"]))
    for n, d in x["pats"]:
        print("    %s: %s, level %.2f, stop %.2f%s" % (n, d["note"], d["level"], d["stop"], ", target %.2f" % d["target"] if d.get("target") else ""))
    print("    studies (33 daily indicators): %d bullish, %d bearish" % x["votes"])
    print("    candles: %s" % (", ".join("%s (%s)" % (n, "bullish" if k > 0 else "bearish" if k < 0 else "neutral") for n, k in x["candles"]) or "none"))
    if sign < 0:
        print("    note: a stock short is intraday only (MIS); to hold 1-2 days use the put below")
    if x["sym"] not in lots:
        print("    option: none (not in F&O)")
        continue
    try:
        exp = session.api("option-chain-contract-info?symbol=%s" % urllib.parse.quote(x["sym"]))["expiryDates"][0]
        rec = session.api("option-chain-v3?type=Equity&symbol=%s&expiry=%s" % (urllib.parse.quote(x["sym"]), exp))["records"]
        S = rec["underlyingValue"]
        T = max((dt.datetime.strptime(exp, "%d-%b-%Y").replace(hour=15, minute=30) - now).total_seconds(), 3600) / (365 * 86400)
        typ = "CE" if sign > 0 else "PE"

        def price(S_, K_, T_, iv_):
            pr, de, th, ve = bs(S_, K_, T_, iv_)
            if typ == "PE":
                disc = K_ * math.exp(-0.065 * T_)
                pr, de, th = pr - S_ + disc, de - 1, th + 0.065 * disc / 365
            return pr, de, th, ve

        best = None
        for r in rec["data"]:
            o = r.get(typ) or {}
            if not o.get("impliedVolatility") or not o.get("lastPrice"):
                continue
            pr, de, th, ve = price(S, r["strikePrice"], T, o["impliedVolatility"])
            if best is None or abs(abs(de) - 0.55) < abs(abs(best[1]) - 0.55):
                best = (r["strikePrice"], de, th, ve, o)
        K, de, th, ve, o = best
        lot = lots[x["sym"]]
        bid, ask = o.get("buyPrice1") or o["lastPrice"], o.get("sellPrice1") or o["lastPrice"]
        mid = (bid + ask) / 2
        at_stop = price(x["stop"], K, max(T - 1 / 365, 1e-4), o["impliedVolatility"])[0]
        print("    option %s %g %s: ltp %.2f (bid %.2f / ask %.2f, spread %.1f%%) x lot %d = Rs %.0f | delta %.2f (Rs %.0f per Rs 1 move) theta Rs %.0f/day vega %.2f IV %.1f | OI %s vol %s | if the stock hits the stop: about Rs %.0f per lot"
              % (exp, K, typ, o["lastPrice"], bid, ask, (ask - bid) / mid * 100 if mid else 0, lot, o["lastPrice"] * lot, de, de * lot,
                 th * lot, ve, o["impliedVolatility"], o.get("openInterest"), o.get("totalTradedVolume"), (at_stop - mid) * lot))
    except Exception as e:
        print("    option: not read (%s)" % e)
