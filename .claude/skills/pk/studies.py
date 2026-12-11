"""Chart studies for pk: plain-Python indicators on OHLCV bars, each with a bullish/bearish vote.

    import studies
    res = studies.all_studies(o, h, l, c, v)        # list of dicts: name, value text, vote (+1/-1/0)
    bull, bear, neutral = studies.tally(res)

Every function takes plain lists (oldest first) and returns lists of the same length, with None
where there is not yet enough data. Votes are read on the last bar:
  trend       SMA/EMA 20-50-200, Supertrend (10, 3), Parabolic SAR, Ichimoku (9, 26, 52),
              Williams Alligator (13/8/5 SMMA of the median price, shifted 8/5/3), ADX/DI (14),
              Aroon (25) and Aroon oscillator, Vortex (14), MACD (12, 26, 9), TRIX (15)
  momentum    RSI (14), Stochastic (14, 3, 3), Stochastic RSI (14), CCI (20), Williams %R (14),
              ROC (12), Ultimate Oscillator (7, 14, 28), Elder ray bull/bear power (13),
              Balance of Power (14)
  volatility  Bollinger Bands (20, 2) with %B and squeeze, Keltner Channel (20, 2 ATR),
              ATR bands (close +/- 2 ATR around EMA 20), Donchian Channel (20), ATR (14) %
  volume      OBV trend, Chaikin Money Flow (20), Money Flow Index (14), volume vs 20-day average,
              VWAP (intraday bars only)
  levels      classic pivot points from the previous bar (P, R1, S1, R2, S2)
A vote is a reading, not a signal: overbought/oversold oscillators vote against the extreme
(RSI above 70 votes bearish), trend tools vote with the trend.
"""
import math


def _ok(*xs):
    return all(x is not None for x in xs)


def sma(x, n):
    out, s = [None] * len(x), 0.0
    for i, v in enumerate(x):
        s += v
        if i >= n:
            s -= x[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def ema(x, n):
    out, k, prev = [None] * len(x), 2 / (n + 1), None
    vals = [v for v in x]
    for i, v in enumerate(vals):
        if v is None:
            continue
        prev = v if prev is None else prev + k * (v - prev)
        out[i] = prev
    return out


def smma(x, n):
    """Wilder / smoothed moving average."""
    out, prev = [None] * len(x), None
    for i, v in enumerate(x):
        if i < n - 1:
            continue
        prev = sum(x[i - n + 1:i + 1]) / n if prev is None else (prev * (n - 1) + v) / n
        out[i] = prev
    return out


def stdev(x, n):
    out = [None] * len(x)
    for i in range(n - 1, len(x)):
        w = x[i - n + 1:i + 1]
        m = sum(w) / n
        out[i] = math.sqrt(sum((a - m) ** 2 for a in w) / n)
    return out


def true_range(h, l, c):
    return [h[0] - l[0]] + [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) for i in range(1, len(c))]


def atr(h, l, c, n=14):
    return smma(true_range(h, l, c), n)


def rsi(c, n=14):
    up = [0] + [max(c[i] - c[i - 1], 0) for i in range(1, len(c))]
    dn = [0] + [max(c[i - 1] - c[i], 0) for i in range(1, len(c))]
    au, ad = smma(up[1:], n), smma(dn[1:], n)
    out = [None]
    for a, b in zip(au, ad):
        out.append(None if a is None else 100.0 if b == 0 else 100 - 100 / (1 + a / b))
    return out


def stochastic(h, l, c, n=14, k=3, d=3):
    raw = [None] * len(c)
    for i in range(n - 1, len(c)):
        hh, ll = max(h[i - n + 1:i + 1]), min(l[i - n + 1:i + 1])
        raw[i] = 50.0 if hh == ll else (c[i] - ll) / (hh - ll) * 100
    kk = _sma_none(raw, k)
    return kk, _sma_none(kk, d)


def _sma_none(x, n):
    out = [None] * len(x)
    for i in range(len(x)):
        w = x[max(0, i - n + 1):i + 1]
        if len(w) == n and _ok(*w):
            out[i] = sum(w) / n
    return out


def stoch_rsi(c, n=14):
    r = rsi(c, n)
    out = [None] * len(c)
    for i in range(len(c)):
        w = r[max(0, i - n + 1):i + 1]
        if len(w) == n and _ok(*w):
            hi, lo = max(w), min(w)
            out[i] = 50.0 if hi == lo else (r[i] - lo) / (hi - lo) * 100
    return _sma_none(out, 3)


def macd(c, f=12, s=26, sig=9):
    ef, es = ema(c, f), ema(c, s)
    line = [a - b if _ok(a, b) else None for a, b in zip(ef, es)]
    start = next(i for i, v in enumerate(line) if v is not None)
    sg = [None] * start + ema(line[start:], sig)
    return line, sg


def adx(h, l, c, n=14):
    pdm = [0] + [max(h[i] - h[i - 1], 0) if h[i] - h[i - 1] > l[i - 1] - l[i] else 0 for i in range(1, len(c))]
    ndm = [0] + [max(l[i - 1] - l[i], 0) if l[i - 1] - l[i] > h[i] - h[i - 1] else 0 for i in range(1, len(c))]
    tr = true_range(h, l, c)
    st, sp, sn = smma(tr, n), smma(pdm, n), smma(ndm, n)
    pdi = [100 * p / t if _ok(p, t) and t else None for p, t in zip(sp, st)]
    ndi = [100 * q / t if _ok(q, t) and t else None for q, t in zip(sn, st)]
    dx = [100 * abs(a - b) / (a + b) if _ok(a, b) and a + b else None for a, b in zip(pdi, ndi)]
    start = next((i for i, v in enumerate(dx) if v is not None), len(dx))
    ax = [None] * start + smma(dx[start:], n) if start < len(dx) else [None] * len(dx)
    return ax, pdi, ndi


def aroon(h, l, n=25):
    up, dn = [None] * len(h), [None] * len(h)
    for i in range(n, len(h)):
        wh, wl = h[i - n:i + 1], l[i - n:i + 1]
        up[i] = 100 * (n - (len(wh) - 1 - _last_index(wh, max(wh)))) / n
        dn[i] = 100 * (n - (len(wl) - 1 - _last_index(wl, min(wl)))) / n
    return up, dn


def _last_index(w, v):
    return len(w) - 1 - w[::-1].index(v)


def alligator(h, l):
    med = [(a + b) / 2 for a, b in zip(h, l)]
    jaw, teeth, lips = smma(med, 13), smma(med, 8), smma(med, 5)
    shift = lambda x, k: [None] * k + x[:-k]
    return shift(jaw, 8), shift(teeth, 5), shift(lips, 3)


def bollinger(c, n=20, k=2):
    m, s = sma(c, n), stdev(c, n)
    up = [a + k * b if _ok(a, b) else None for a, b in zip(m, s)]
    lo = [a - k * b if _ok(a, b) else None for a, b in zip(m, s)]
    return m, up, lo


def keltner(h, l, c, n=20, k=2):
    m, a = ema(c, n), atr(h, l, c, 10)
    return m, [x + k * y if _ok(x, y) else None for x, y in zip(m, a)], [x - k * y if _ok(x, y) else None for x, y in zip(m, a)]


def donchian(h, l, n=20):
    up = [max(h[i - n:i]) if i >= n else None for i in range(len(h))]
    lo = [min(l[i - n:i]) if i >= n else None for i in range(len(l))]
    return up, lo


def cci(h, l, c, n=20):
    tp = [(a + b + d) / 3 for a, b, d in zip(h, l, c)]
    m = sma(tp, n)
    out = [None] * len(c)
    for i in range(n - 1, len(c)):
        md = sum(abs(x - m[i]) for x in tp[i - n + 1:i + 1]) / n
        out[i] = 0 if md == 0 else (tp[i] - m[i]) / (0.015 * md)
    return out


def williams_r(h, l, c, n=14):
    out = [None] * len(c)
    for i in range(n - 1, len(c)):
        hh, ll = max(h[i - n + 1:i + 1]), min(l[i - n + 1:i + 1])
        out[i] = -50.0 if hh == ll else (hh - c[i]) / (hh - ll) * -100
    return out


def roc(c, n=12):
    return [None] * n + [(c[i] / c[i - n] - 1) * 100 for i in range(n, len(c))]


def ultimate(h, l, c):
    bp = [0] + [c[i] - min(l[i], c[i - 1]) for i in range(1, len(c))]
    tr = [h[0] - l[0]] + [max(h[i], c[i - 1]) - min(l[i], c[i - 1]) for i in range(1, len(c))]
    out = [None] * len(c)
    for i in range(28, len(c)):
        av = [sum(bp[i - n + 1:i + 1]) / (sum(tr[i - n + 1:i + 1]) or 1) for n in (7, 14, 28)]
        out[i] = 100 * (4 * av[0] + 2 * av[1] + av[2]) / 7
    return out


def elder_ray(h, l, c, n=13):
    e = ema(c, n)
    return [a - b if _ok(b) else None for a, b in zip(h, e)], [a - b if _ok(b) else None for a, b in zip(l, e)]


def balance_of_power(o, h, l, c, n=14):
    raw = [(cc - oo) / (hh - ll) if hh > ll else 0 for oo, hh, ll, cc in zip(o, h, l, c)]
    return sma(raw, n)


def obv(c, v):
    out = [0]
    for i in range(1, len(c)):
        out.append(out[-1] + (v[i] if c[i] > c[i - 1] else -v[i] if c[i] < c[i - 1] else 0))
    return out


def cmf(h, l, c, v, n=20):
    mfv = [((cc - ll) - (hh - cc)) / (hh - ll) * vv if hh > ll else 0 for hh, ll, cc, vv in zip(h, l, c, v)]
    out = [None] * len(c)
    for i in range(n - 1, len(c)):
        sv = sum(v[i - n + 1:i + 1])
        out[i] = sum(mfv[i - n + 1:i + 1]) / sv if sv else 0
    return out


def mfi(h, l, c, v, n=14):
    tp = [(a + b + d) / 3 for a, b, d in zip(h, l, c)]
    out = [None] * len(c)
    for i in range(n, len(c)):
        pos = sum(tp[j] * v[j] for j in range(i - n + 1, i + 1) if tp[j] > tp[j - 1])
        neg = sum(tp[j] * v[j] for j in range(i - n + 1, i + 1) if tp[j] < tp[j - 1])
        out[i] = 100.0 if neg == 0 else 100 - 100 / (1 + pos / neg)
    return out


def psar(h, l, step=0.02, mx=0.2):
    out = [None] * len(h)
    if len(h) < 3:
        return out
    up, af, ep, sar = h[1] >= h[0], step, (h[1] if h[1] >= h[0] else l[1]), (l[0] if h[1] >= h[0] else h[0])
    for i in range(2, len(h)):
        sar = sar + af * (ep - sar)
        if up:
            sar = min(sar, l[i - 1], l[i - 2])
            if l[i] < sar:
                up, sar, ep, af = False, ep, l[i], step
            elif h[i] > ep:
                ep, af = h[i], min(af + step, mx)
        else:
            sar = max(sar, h[i - 1], h[i - 2])
            if h[i] > sar:
                up, sar, ep, af = True, ep, h[i], step
            elif l[i] < ep:
                ep, af = l[i], min(af + step, mx)
        out[i] = (sar, up)
    return out


def supertrend(h, l, c, n=10, k=3.0):
    a = atr(h, l, c, n)
    out, fu, fl, up = [None] * len(c), None, None, True
    for i in range(len(c)):
        if a[i] is None:
            continue
        mid = (h[i] + l[i]) / 2
        bu, bl = mid + k * a[i], mid - k * a[i]
        fu = bu if fu is None or bu < fu or c[i - 1] > fu else fu
        fl = bl if fl is None or bl > fl or c[i - 1] < fl else fl
        if up and c[i] < fl:
            up = False
        elif not up and c[i] > fu:
            up = True
        out[i] = (fl if up else fu, up)
    return out


def ichimoku(h, l):
    mid = lambda n, i: (max(h[i - n + 1:i + 1]) + min(l[i - n + 1:i + 1])) / 2 if i >= n - 1 else None
    i = len(h) - 1
    tenkan, kijun = mid(9, i), mid(26, i)
    j = i - 26  # the cloud that sits under today's bar was projected 26 bars ago
    span_a = (mid(9, j) + mid(26, j)) / 2 if j >= 25 else None
    span_b = mid(52, j) if j >= 51 else None
    return tenkan, kijun, span_a, span_b


def vortex(h, l, c, n=14):
    tr = true_range(h, l, c)
    vp = [0] + [abs(h[i] - l[i - 1]) for i in range(1, len(c))]
    vm = [0] + [abs(l[i] - h[i - 1]) for i in range(1, len(c))]
    i = len(c) - 1
    s = sum(tr[i - n + 1:i + 1]) or 1
    return sum(vp[i - n + 1:i + 1]) / s, sum(vm[i - n + 1:i + 1]) / s


def trix(c, n=15):
    e3 = ema(ema(ema(c, n), n), n)
    return [None] + [(e3[i] / e3[i - 1] - 1) * 100 if _ok(e3[i], e3[i - 1]) and e3[i - 1] else None for i in range(1, len(c))]


def vwap(h, l, c, v, days):
    out, pv, vv, prev = [], 0.0, 0.0, None
    for hh, ll, cc, vol, d in zip(h, l, c, v, days):
        if d != prev:
            pv, vv, prev = 0.0, 0.0, d
        pv += (hh + ll + cc) / 3 * vol
        vv += vol
        out.append(pv / vv if vv else cc)
    return out


def pivots(h, l, c):
    """Classic floor pivots from the previous bar."""
    H, L, C = h[-2], l[-2], c[-2]
    P = (H + L + C) / 3
    return {"P": P, "R1": 2 * P - L, "S1": 2 * P - H, "R2": P + (H - L), "S2": P - (H - L)}


def all_studies(o, h, l, c, v, days=None):
    """Read every study on the last bar. Returns a list of dicts {group, name, text, vote}."""
    out, x = [], c[-1]

    def add(group, name, text, vote):
        out.append({"group": group, "name": name, "text": text, "vote": vote})

    def last(series):
        return series[-1] if series and series[-1] is not None else None

    for n in (20, 50, 200):
        m = last(sma(c, n))
        if m is not None:
            add("trend", "SMA %d" % n, "%.2f" % m, 1 if x > m else -1)
    for n in (9, 21):
        m = last(ema(c, n))
        if m is not None:
            add("trend", "EMA %d" % n, "%.2f" % m, 1 if x > m else -1)
    st = last(supertrend(h, l, c))
    if st:
        add("trend", "Supertrend (10, 3)", "%s %.2f" % ("up" if st[1] else "down", st[0]), 1 if st[1] else -1)
    ps = last(psar(h, l))
    if ps:
        add("trend", "Parabolic SAR", "%.2f (%s)" % (ps[0], "below price" if ps[1] else "above price"), 1 if ps[1] else -1)
    tk, kj, sa, sb = ichimoku(h, l)
    if _ok(tk, kj, sa, sb):
        top, bot = max(sa, sb), min(sa, sb)
        vote = 1 if x > top and tk > kj else -1 if x < bot and tk < kj else 0
        add("trend", "Ichimoku (9, 26, 52)", "tenkan %.2f kijun %.2f cloud %.2f-%.2f, price %s" % (tk, kj, bot, top,
            "above cloud" if x > top else "below cloud" if x < bot else "in cloud"), vote)
    jw, th, lp = (last(s) for s in alligator(h, l))
    if _ok(jw, th, lp):
        vote = 1 if lp > th > jw and x > lp else -1 if lp < th < jw and x < lp else 0
        add("trend", "Alligator (13/8/5)", "jaw %.2f teeth %.2f lips %.2f, %s" % (jw, th, lp,
            "eating up" if vote > 0 else "eating down" if vote < 0 else "sleeping / tangled"), vote)
    ax, pdi, ndi = (last(s) for s in adx(h, l, c))
    if _ok(ax, pdi, ndi):
        add("trend", "ADX / DI (14)", "ADX %.1f, +DI %.1f, -DI %.1f%s" % (ax, pdi, ndi, "" if ax >= 20 else " (weak trend)"),
            (1 if pdi > ndi else -1) if ax >= 20 else 0)
    au, ad = (last(s) for s in aroon(h, l))
    if _ok(au, ad):
        add("trend", "Aroon (25)", "up %.0f, down %.0f, oscillator %+.0f" % (au, ad, au - ad),
            1 if au > 70 and au > ad else -1 if ad > 70 and ad > au else 0)
    vp, vm = vortex(h, l, c)
    add("trend", "Vortex (14)", "VI+ %.2f, VI- %.2f" % (vp, vm), 1 if vp > vm else -1)
    ml, sg = macd(c)
    if _ok(ml[-1], sg[-1]):
        add("trend", "MACD (12, 26, 9)", "%.2f vs signal %.2f" % (ml[-1], sg[-1]), 1 if ml[-1] > sg[-1] else -1)
    tx = last(trix(c))
    if tx is not None:
        add("trend", "TRIX (15)", "%+.3f%%" % tx, 1 if tx > 0 else -1)

    r = last(rsi(c))
    if r is not None:
        add("momentum", "RSI (14)", "%.1f" % r, -1 if r > 70 else 1 if r < 30 else (1 if r > 50 else -1))
    k, d = (last(s) for s in stochastic(h, l, c))
    if _ok(k, d):
        add("momentum", "Stochastic (14, 3, 3)", "%%K %.1f %%D %.1f" % (k, d), -1 if k > 80 and k < d else 1 if k < 20 and k > d else (1 if k > d else -1))
    sr = last(stoch_rsi(c))
    if sr is not None:
        add("momentum", "Stochastic RSI (14)", "%.1f" % sr, -1 if sr > 80 else 1 if sr < 20 else 0)
    cc = last(cci(h, l, c))
    if cc is not None:
        add("momentum", "CCI (20)", "%.0f" % cc, -1 if cc > 200 else 1 if cc < -200 else (1 if cc > 0 else -1))
    wr = last(williams_r(h, l, c))
    if wr is not None:
        add("momentum", "Williams %R (14)", "%.1f" % wr, -1 if wr > -20 else 1 if wr < -80 else 0)
    rc = last(roc(c))
    if rc is not None:
        add("momentum", "ROC (12)", "%+.2f%%" % rc, 1 if rc > 0 else -1)
    uo = last(ultimate(h, l, c))
    if uo is not None:
        add("momentum", "Ultimate Oscillator", "%.1f" % uo, -1 if uo > 70 else 1 if uo < 30 else (1 if uo > 50 else -1))
    bpw, bnw = (last(s) for s in elder_ray(h, l, c))
    if _ok(bpw, bnw):
        add("momentum", "Elder ray (13)", "bull power %+.2f, bear power %+.2f" % (bpw, bnw), 1 if bnw > 0 else -1 if bpw < 0 else (1 if bpw + bnw > 0 else -1))
    bp = last(balance_of_power(o, h, l, c))
    if bp is not None:
        add("momentum", "Balance of Power (14)", "%+.2f" % bp, 1 if bp > 0.05 else -1 if bp < -0.05 else 0)

    bm, bus, bls = bollinger(c)
    m, bu, bl = last(bm), last(bus), last(bls)
    if _ok(m, bu, bl):
        pb = (x - bl) / (bu - bl) if bu > bl else 0.5
        widths = [(a - b) / mm for a, b, mm in zip(bus, bls, bm) if _ok(a, b, mm) and mm]
        squeeze = len(widths) > 120 and widths[-1] <= sorted(widths[-120:])[12]
        add("volatility", "Bollinger (20, 2)", "%.2f-%.2f, %%B %.2f%s" % (bl, bu, pb, ", squeeze" if squeeze else ""),
            -1 if pb > 1 else 1 if pb < 0 else (1 if x > m else -1))
    km, ku, kl = (last(s) for s in keltner(h, l, c))
    if _ok(km, ku, kl):
        add("volatility", "Keltner (20, 2 ATR)", "%.2f-%.2f" % (kl, ku), 1 if x > ku else -1 if x < kl else (1 if x > km else -1))
    a14 = last(atr(h, l, c))
    e20 = last(ema(c, 20))
    if _ok(a14, e20):
        add("volatility", "ATR bands (EMA 20 +/- 2 ATR)", "%.2f-%.2f, ATR %.2f (%.1f%%)" % (e20 - 2 * a14, e20 + 2 * a14, a14, a14 / x * 100),
            1 if x > e20 + 2 * a14 else -1 if x < e20 - 2 * a14 else 0)
        add("volatility", "ATR stop levels", "long stop %.2f, short stop %.2f (1.5 ATR)" % (x - 1.5 * a14, x + 1.5 * a14), 0)
    du, dl = (last(s) for s in donchian(h, l))
    if _ok(du, dl):
        add("volatility", "Donchian (20)", "%.2f-%.2f" % (dl, du), 1 if x > du else -1 if x < dl else 0)

    ob = obv(c, v)
    if len(ob) > 20:
        e = ema(ob, 20)[-1]
        add("volume", "OBV", "%s its 20-bar EMA" % ("above" if ob[-1] > e else "below"), 1 if ob[-1] > e else -1)
    cm = last(cmf(h, l, c, v))
    if cm is not None:
        add("volume", "Chaikin Money Flow (20)", "%+.2f" % cm, 1 if cm > 0.05 else -1 if cm < -0.05 else 0)
    mf = last(mfi(h, l, c, v))
    if mf is not None:
        add("volume", "Money Flow Index (14)", "%.1f" % mf, -1 if mf > 80 else 1 if mf < 20 else (1 if mf > 50 else -1))
    av = sum(v[-21:-1]) / 20 if len(v) > 21 else 0
    if av:
        add("volume", "Volume vs 20-bar avg", "%.1fx" % (v[-1] / av), 0)
    if days is not None and sum(v[-20:]) > 0:  # indices carry no volume, so no VWAP for them
        vw = vwap(h, l, c, v, days)[-1]
        add("volume", "VWAP (today)", "%.2f" % vw, 1 if x > vw else -1)

    pv = pivots(h, l, c)
    add("levels", "Pivots (classic)", "S2 %.2f S1 %.2f P %.2f R1 %.2f R2 %.2f" % (pv["S2"], pv["S1"], pv["P"], pv["R1"], pv["R2"]),
        1 if x > pv["P"] else -1)
    return out


def tally(res):
    bull = sum(1 for r in res if r["vote"] > 0)
    bear = sum(1 for r in res if r["vote"] < 0)
    return bull, bear, len(res) - bull - bear
