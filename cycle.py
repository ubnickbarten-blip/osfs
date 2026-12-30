"""Intraday range cycling on 5-minute data (Dec 28). What hourly averages hide: Blood rune swings 288 -> 298 several
times a day inside the hour, while its hourly averages sit ~290/295 (below the 2% tax). The site's lines/flip tests run on
hourly averages, so such items never showed up.

The trader (one account) checks every CHECK slots (default 30 x 5 min = 2.5h): a buy offer at B collects what insta-sellers
sell at/below B (his share of that volume, at most the buy limit per 4h window); at the next check what he bought goes up
for sale at S and collects his share of what insta-buyers pay at/above S; once all is sold he bids again. Anything still
held at the end is valued at the last mid minus tax. Levels: candidates from the lows' / highs' quantiles of the window,
the pair that made the most is chosen; cycle_test() checks that choice on the following hours (out of sample)."""
import numpy as np

CHECK = 30          # slots between the trader's checks (2.5h)
SHARE = 0.3         # his share of the volume that trades at his price
QB = (20, 30, 40)       # extreme levels (5%/95%) chased one big swing and lost out of sample
QS = (60, 70, 80)
CHEAP = 10000           # only cheap, liquid items: out of sample the rule made money there (+3.4m/day over 99 items,
                        # 59% positive, real = ~19% of the in-sample figure) and lost on expensive items


def arrays(m5):
    if not m5:
        return None
    if isinstance(m5[0], list):   # eval dump format [ts, high, low, hv, lv]
        m5 = [{"timestamp": a[0], "avgHighPrice": a[1], "avgLowPrice": a[2], "highPriceVolume": a[3], "lowPriceVolume": a[4]} for a in m5]
    t0 = m5[0]["timestamp"]; n = (m5[-1]["timestamp"] - t0) // 300 + 1
    lo = np.full(n, np.nan); hi = np.full(n, np.nan); lv = np.zeros(n); hv = np.zeros(n)
    for x in m5:
        i = (x["timestamp"] - t0) // 300
        if x.get("avgLowPrice"): lo[i] = x["avgLowPrice"]; lv[i] = x.get("lowPriceVolume") or 0
        if x.get("avgHighPrice"): hi[i] = x["avgHighPrice"]; hv[i] = x.get("highPriceVolume") or 0
    return lo, hi, lv, hv


def tax(p, iid):
    return 0 if iid == 13190 or p < 50 else min(int(p * 0.02), 5_000_000)


def sim(A, B, S, limit, iid, a, b, share=SHARE, check=CHECK):
    lo, hi, lv, hv = A
    net = S - tax(S, iid) - B
    if net <= 0:
        return None
    phase, held, bought_w, w0, units, gp, cycles = "buy", 0.0, 0.0, a, 0.0, 0.0, 0
    pend = 0.0   # bought since the last check (goes up for sale at the next check)
    for t in range(a, b):
        if t - w0 >= 48:
            w0, bought_w = t, 0.0
        if (t - a) % check == 0 and t > a:   # a check: switch sides
            if phase == "buy" and pend > 0:
                phase, held, pend = "sell", held + pend, 0.0
            elif phase == "sell" and held <= 0.5:
                phase = "buy"; cycles += 1
        if phase == "buy" and not np.isnan(lo[t]) and lo[t] <= B and lv[t] > 0:
            q = min(share * lv[t], limit - bought_w)
            if q > 0: pend += q; bought_w += q
        elif phase == "sell" and held > 0 and not np.isnan(hi[t]) and hi[t] >= S and hv[t] > 0:
            q = min(share * hv[t], held); held -= q; units += q; gp += q * net
    left = held + pend
    if left > 0:
        m = np.nanmedian(np.r_[lo[max(a, b - 12):b], hi[max(a, b - 12):b]])
        if not np.isnan(m): gp += left * (m - tax(m, iid) - B)
    days = (b - a) / 288
    return {"gp": gp, "day": gp / days, "units_day": units / days, "cycles_day": cycles / days, "net": net, "left": left}


def choose(A, limit, iid, a, b):
    """The band that made money in BOTH halves of the window, ranked by the weaker half (a band that only worked
    once was an accident)."""
    lo, hi = A[0][a:b], A[1][a:b]
    if np.isnan(lo).mean() > 0.4 or np.isnan(hi).mean() > 0.4:
        return None
    m, best = (a + b) // 2, None
    for qb in QB:
        B = round(float(np.nanpercentile(lo, qb)))
        for qs in QS:
            S = round(float(np.nanpercentile(hi, qs)))
            r1, r2 = sim(A, B, S, limit, iid, a, m), sim(A, B, S, limit, iid, m, b)
            if not r1 or not r2 or r1["gp"] <= 0 or r2["gp"] <= 0:
                continue
            w = min(r1, r2, key=lambda r: r["day"])
            if best is None or w["day"] > best[2]["day"]:
                best = (B, S, {**w, "cycles_day": (r1["cycles_day"] + r2["cycles_day"]) / 2, "units_day": (r1["units_day"] + r2["units_day"]) / 2})
    return best


def cycle_now(m5, limit, iid):
    """The band of the last 24h (or what there is) and what it made per day over that window."""
    A = arrays(m5)
    if A is None or len(A[0]) < 150:
        return None
    n = len(A[0]); a = max(0, n - 288)
    c = choose(A, limit, iid, a, n)
    if not c:
        return None
    B, S, r = c
    if np.nanmedian(A[0][a:n]) >= CHEAP:
        return None
    return {"bid": B, "list": S, "net": r["net"], "day": round(r["day"]), "units_day": round(r["units_day"]),
            "cycles_day": round(r["cycles_day"], 2), "hours": round((n - a) / 12, 1)}


def cycle_test(m5, limit, iid):
    """Choose on the first half of the 5-minute data, run the same levels on the second half: (predicted/day, real/day)."""
    A = arrays(m5)
    if A is None or len(A[0]) < 240:
        return None
    n = len(A[0]); mid = n // 2
    c = choose(A, limit, iid, 0, mid)
    if not c:
        return None
    B, S, r = c
    t = sim(A, B, S, limit, iid, mid, n)
    return r["day"], (t["day"] if t else 0.0), B, S


def _touch_starts(v, x, low):
    hit = np.where(np.isnan(v), False, (v <= x) if low else (v >= x))
    return np.where(hit & ~np.r_[False, hit[:-1]])[0]


def _level(v, k, low):
    c = np.unique(v[~np.isnan(v)])
    for x in (c if low else c[::-1]):
        if len(_touch_starts(v, x, low)) >= k:
            return float(x)
    return None


def bounce_now(m5, limit, iid, k=4):
    """Pattern screener (Dec 30), any price: the floor the 5-minute insta-sell price touched at least k separate times in
    the data (~30h) and the ceiling the insta-buy price touched at least k times (Raw salmon 30 <-> 36). Round trips =
    floor touch followed by a ceiling touch. Descriptive: a forward test (pick on 15h, trade the next 15h) only came out
    ahead on ~30% of 1m+ items, so the site shows it as a pattern, not as a tested setup."""
    A = arrays(m5)
    if A is None or len(A[0]) < 150:
        return None
    lo, hi = A[0], A[1]
    if np.isnan(lo).mean() > 0.5 or np.isnan(hi).mean() > 0.5:
        return None
    F, C = _level(lo, k, True), _level(hi, k, False)
    if F is None or C is None:
        return None
    F, C = round(F), round(C)
    net = C - tax(C, iid) - F
    if net <= 0:
        return None
    tf, tc = _touch_starts(lo, F, True), _touch_starts(hi, C, False)
    ev = sorted([(t, "F") for t in tf] + [(t, "C") for t in tc])
    trips, state = 0, None
    for _, e in ev:
        if e == "F": state = "F"
        elif state == "F": trips += 1; state = None
    n = len(lo); hours = n / 12
    return {"floor": F, "ceil": C, "net": int(net), "pct": round(net / F * 100, 2), "touchF": int(len(tf)), "touchC": int(len(tc)),
            "trips": trips, "hours": round(hours, 1), "lastF": round(float(n - 1 - tf[-1]) / 12, 1), "lastC": round(float(n - 1 - tc[-1]) / 12, 1)}
