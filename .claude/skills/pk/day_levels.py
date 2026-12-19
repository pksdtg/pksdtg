"""Previous-day high / low / 50% sweeps on 15-minute bars (the "day candle sweep" rule, user-supplied reel, 19 Dec 2026).

A sweep is a completed 15-minute candle that trades through a level and CLOSES back on the other side:
  PDH sweep  : high > previous-day high, close < it            -> bearish (puts)
  PDL sweep  : low  < previous-day low,  close > it            -> bullish (calls)
  50% sweep  : opened above the previous day's midpoint, low < mid, close > mid -> bullish;
               opened below it, high > mid, close < mid        -> bearish
Used by pk as a checkpoint: an option is not bought within an hour after a sweep that points the other way.
"""
import datetime


def prev_day_levels(bars5, day):
    """(high, low, mid) of the last session before `day` from 5-minute bars [(t, o, h, l, c, ...)]; None if absent."""
    days = sorted({b[0].date() for b in bars5 if b[0].date() < day})
    if not days:
        return None
    pd = days[-1]
    hs = [b[2] for b in bars5 if b[0].date() == pd]
    ls = [b[3] for b in bars5 if b[0].date() == pd]
    h, l = max(hs), min(ls)
    return h, l, (h + l) / 2.0


def to15(bars5, day, now=None):
    """Completed 15-minute bars of `day` anchored at 09:15: [(t, o, h, l, c)]."""
    out = {}
    for b in bars5:
        if b[0].date() != day:
            continue
        m = (b[0].hour * 60 + b[0].minute - 555) // 15 * 15 + 555
        k = b[0].replace(hour=m // 60, minute=m % 60)
        o = out.get(k)
        out[k] = [k, b[1], b[2], b[3], b[4]] if o is None else [k, o[1], max(o[2], b[2]), min(o[3], b[3]), b[4]]
    rows = [tuple(v) for k, v in sorted(out.items())]
    if now is not None:
        rows = [r for r in rows if r[0] + datetime.timedelta(minutes=15) <= now]
    return rows


def sweeps(bars15, lv):
    """Sweep events in order: dicts with time, kind (PDH/PDL/50%), side ('CE' bullish / 'PE' bearish), extreme."""
    if not lv:
        return []
    h, l, mid = lv
    ev = []
    for t, o, hi, lo, c in bars15:
        if hi > h and c < h:
            ev.append({"time": t, "kind": "PDH", "side": "PE", "extreme": hi, "level": h, "close": c})
        elif lo < l and c > l:
            ev.append({"time": t, "kind": "PDL", "side": "CE", "extreme": lo, "level": l, "close": c})
        elif o > mid and lo < mid and c > mid:
            ev.append({"time": t, "kind": "50%", "side": "CE", "extreme": lo, "level": mid, "close": c})
        elif o < mid and hi > mid and c < mid:
            ev.append({"time": t, "kind": "50%", "side": "PE", "extreme": hi, "level": mid, "close": c})
    return ev


def sweep_check(bars5, now, typ, name="NIFTY", lookback_min=60):
    """(checkpoint name, ok, last event or None). Blocks only when a sweep in the last `lookback_min`
    minutes points against the trade; a same-side sweep is named as a confirmation."""
    lv = prev_day_levels(bars5, now.date())
    if not lv:
        return ("%s day-level sweep n/a (no previous day bars, not blocking)" % name, True, None)
    ev = sweeps(to15(bars5, now.date(), now), lv)
    recent = [e for e in ev if now - (e["time"] + datetime.timedelta(minutes=15)) <= datetime.timedelta(minutes=lookback_min)]
    lvtxt = "PDH %.1f / PDL %.1f / 50%% %.1f" % lv
    if not recent:
        return ("%s no day-level sweep against the trade in the last hour (%s)" % (name, lvtxt), True, None)
    e = recent[-1]
    tag = "%s %s sweep at %s (%s)" % (name, e["kind"], e["time"].strftime("%H:%M"), "bullish" if e["side"] == "CE" else "bearish")
    if e["side"] == typ:
        return ("%s confirms (%s)" % (tag, lvtxt), True, e)
    return ("%s is against a %s (%s)" % (tag, "call" if typ == "CE" else "put", lvtxt), False, e)
