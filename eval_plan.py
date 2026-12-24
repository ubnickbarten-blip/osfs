"""Replay test of the Day suggestions (Flips fast / day / ladder and the Best plan) against what really happened.

At many past hours t it runs the scan's own analysis on the history up to t only, applies the same rules as the site
(bid at the low when the target is above it, falling -> under the low, fill chance within 12h, min fill 60%,
expected profit per offer), then checks the next hours: did the buy fill within 12h, did the sell fill within 24h
after that, and what was the result (stuck = sold at the insta-sell price after 24h).
Run by .github/workflows/eval-plan.yml; writes eval_rows.csv (one row per candidate) and prints a summary."""
import csv, json, math, os, statistics, sys, time, urllib.request
from concurrent.futures import ProcessPoolExecutor
import app

import os as _os
_REPO = _os.environ.get("GITHUB_REPOSITORY", "")            # owner/name inside GitHub Actions
SITE = _os.environ.get("OSFS_SITE") or (f"https://{_REPO.split('/')[0].lower()}.github.io/{_REPO.split('/')[1]}" if "/" in _REPO else "http://localhost:8000")
UA = {"User-Agent": _os.environ.get("OSRS_USER_AGENT") or f"osfs ({'github.com/' + _REPO if _REPO else 'self-hosted'})"}
W = "https://prices.runescape.wiki/api/v1/osrs/"
BUDGET, SHARE, WINDOWS = 4e8, 50, 4
BUY_H, SELL_H = 12, 24          # a buy must fill within 12h, then the sell gets 24h
STEP = int(os.environ.get("EVAL_STEP", "2"))
STARTS = int(os.environ.get("EVAL_STARTS", "120"))   # hours of start points (the most recent ones that still have a future)


def get(url):
    for a in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=40) as r:
                return json.load(r)
        except Exception:
            time.sleep(2 + a * 3)
    return None


def tax(p, iid):
    if iid == 13190 or p < 50:
        return 0
    return min(5_000_000, math.floor(p * 0.02))


def dropP(dd, gap):
    if not dd:
        return None
    if gap <= 0:
        return 1.0
    i = 0
    while i < len(dd) and dd[i] < gap:
        i += 1
    if i >= len(dd):
        return 0.03
    lo = dd[i - 1] if i else 0
    f = (i + ((gap - lo) / (dd[i] - lo) if dd[i] > lo else 1)) / 20
    return max(0.03, min(1, 1 - f))


def fill_now(r, lo, buy, H):
    if not lo or not buy:
        return None
    gap = (lo - buy) / lo * 100
    if gap <= 0:
        return 1.0
    up = r.get("d18") is not None and r["d18"] > 0.5
    d12 = r.get("dd12u") if up and r.get("dd12u") else r.get("dd12")
    d24 = r.get("dd24u") if up and r.get("dd24u") else r.get("dd24")
    if H <= 12:
        return dropP(d12, gap)
    p = dropP(d24, gap)
    return None if p is None else 1 - (1 - p) ** (H / 24)


def ffac(p, n, fill):
    return 1 if p is None or not n or not fill else min(1, p / (fill / n))


def flip(r, m, lo, mode):
    """the site's flipCalc (no price rule, no re-anchoring: the scan and the live price are the same moment here)"""
    if not m:
        return None
    raw, now = m["buy"], False
    if lo and raw >= lo:
        if r.get("falling"):
            raw = round(lo * min(1 + min(r.get("drift") or 0, 0) / 100 * (m.get("tb") or 0.5), 0.995))
        else:
            raw, now = lo + max(1, round(lo * 0.001)), True
    buy = min(raw, lo - 1) if (r.get("falling") and lo) else raw
    sell = max(m["sell"], lo) if lo else m["sell"]
    net = sell - tax(sell, r["id"]) - buy
    if net <= 0:
        return None
    lim = (r.get("limit") or 1e9) * WINDOWS
    rawF = min(lim, SHARE / 100 * min(m.get("vB") or 0, m.get("vS") or 0), BUDGET / buy)
    fills = max(1, round(rawF)) if rawF >= 0.5 else 0
    bt = m.get("bt")
    if not bt:
        return None
    base = min(bt["ev"] / 100 * buy, net * bt["win"] / bt["n"] if bt["n"] else 1e18)
    p12 = fill_now(r, lo, buy, 12)
    ev12 = base * ffac(p12, bt["n"], bt["fill"])
    oq = math.floor(min(r.get("limit") or 1e9, max(1, fills) if fills >= 0.5 else 0, BUDGET / buy))
    return dict(mode=mode, buy=buy, sell=sell, net=net, now=now, p12=p12, btfill=bt["fill"] / bt["n"] if bt["n"] else None,
                btev=bt["ev"], base=base, ev12=ev12, oq=oq)


def ladder(r, lo):
    L = r.get("ladder")
    if not L or not L.get("bt"):
        return None
    G = L["bt"]
    lim = (r.get("limit") or 1e9) * WINDOWS
    b = []
    for pc, p, v in L["b"]:
        raw = p
        if lo and raw >= lo:
            raw = round(lo * min(1 + min(r.get("drift") or 0, 0) / 100 * 0.5, 0.995)) if r.get("falling") else lo + max(1, round(lo * 0.001))
        price = min(raw, lo - 1) if (r.get("falling") and lo) else raw
        b.append((pc, price, math.floor(min(lim, SHARE / 100 * v, BUDGET / price)) if price else 0))
    s = [(pc, max(p, lo or 0), math.floor(SHARE / 100 * v)) for pc, p, v in L["s"]]
    ev = G["ev"]
    best = None
    for i, x in enumerate(b):
        for j, y in enumerate(s):
            net = y[1] - tax(y[1], r["id"]) - x[1]
            q = min(x[2], y[2])
            if net <= 0 or q <= 0 or G["fill"][i] < 3:
                continue
            vals = [ev[a][c] for a in range(i - 1, i + 2) for c in range(j - 1, j + 2)
                    if 0 <= a < len(ev) and 0 <= c < len(ev[a]) and ev[a][c] is not None]
            sm = sum(vals) / len(vals)
            cap = net / x[1] * 100 * G["win"][i][j] / G["n"] if G["n"] else None
            e = min(sm, cap)
            p24 = fill_now(r, lo, x[1], 24)
            xpd = q * e / 100 * x[1] * ffac(p24, G["n"], G["fill"][i])
            if best is None or xpd > best[0]:
                best = (xpd, i, j, x, y, net, e)
    if not best:
        return None
    _, i, j, x, y, net, e = best
    base = e / 100 * x[1]
    p12 = fill_now(r, lo, x[1], 12)
    ev12 = base * ffac(p12, G["n"], G["fill"][i])
    oq = math.floor(min(r.get("limit") or 1e9, max(1, x[2] / WINDOWS * 1) if x[2] else 0, BUDGET / x[1]))
    return dict(mode=f"ladder{x[0]}/{y[0]}", buy=x[1], sell=y[1], net=net, now=bool(lo and x[1] > lo), p12=p12,
                btfill=G["fill"][i] / G["n"] if G["n"] else None, btev=e, base=base, ev12=ev12, oq=max(1, oq))


def replay_cand(r, lo):
    """the new plan candidate: the scan's replay cell (only when its lower bound clears zero)"""
    rp = r.get("replay")
    if not rp or not rp.get("edge") or not lo:
        return None
    buy = round(lo * (1 - rp["g"] / 100))
    sell = buy * (1 + rp["m"] / 100) / 0.98
    if sell * 0.02 > 5e6:
        sell = buy * (1 + rp["m"] / 100) + 5e6
    sell = round(sell)
    net = sell - tax(sell, r["id"]) - buy
    v = min(rp["qB"], rp["qS"]) if rp.get("qB") is not None else min(r.get("volHigh24") or 0, r.get("volLow24") or 0) / 2
    oq = math.floor(min(r.get("limit") or 1e9, rp.get("q") or max(1, SHARE / 100 * v)))
    return dict(mode="replay", buy=buy, sell=sell, net=net, now=rp["g"] == 0, p12=rp["fill"], btfill=rp["fill"],
                btev=rp["mean"], base=rp["mean"] / 100 * buy, ev12=rp["lcb"] / 100 * buy, oq=max(1, oq))


def outcome(h, t, c, kL, kH, iid):
    """buy fills within BUY_H hours (an hour counts if its average insta-sell x kL reached the bid), then the sell
    within SELL_H hours (average insta-buy x kH reached the target); stuck = insta-sold at the end"""
    B, S = c["buy"], c["sell"]
    lo_t = h[t].get("avgLowPrice")
    fill_h = None                      # no instant fills: someone has to sell into the bid in a later hour
    if True:
        for u in range(t + 1, t + 1 + BUY_H):
            x = h[u].get("avgLowPrice")
            if x and x * kL <= B:
                fill_h = u - t
                break
    if fill_h is None:
        return dict(fill=0, sold=None, pnl=0.0, held=None)
    f = t + fill_h
    for v in range(f + 1, f + 1 + SELL_H):
        x = h[v].get("avgHighPrice")
        if x and x * kH >= S:
            return dict(fill=1, sold=1, pnl=(S - tax(S, iid) - B) / B * 100, held=v - f)
    end = None
    for v in range(f + SELL_H, f, -1):
        if h[v].get("avgLowPrice"):
            end = h[v]["avgLowPrice"]
            break
    end = end or B
    return dict(fill=1, sold=0, pnl=(end - tax(end, iid) - B) / B * 100, held=SELL_H)


def outcome_w(h, t, B, S, buy_h, sell_h, iid, kL=0.996, kH=1.004):
    """generic: bid B must fill within buy_h hours (no instant fill), then S within sell_h hours, else the mid
    price after sell_h (minus tax)"""
    n = len(h)
    if t + buy_h + sell_h >= n:
        return None
    f = None
    for u in range(t + 1, t + 1 + buy_h):
        x = h[u].get("avgLowPrice")
        if x and x * kL <= B:
            f = u
            break
    if f is None:
        return dict(fill=0, sold=None, pnl=0.0, held=None)
    for v in range(f + 1, f + 1 + sell_h):
        x = h[v].get("avgHighPrice")
        if x and x * kH >= S:
            return dict(fill=1, sold=1, pnl=(S - tax(S, iid) - B) / B * 100, held=v - f)
    e = h[f + sell_h]
    end = app.mid_of(e) or B
    return dict(fill=1, sold=0, pnl=(end - tax(end, iid) - B) / B * 100, held=sell_h)


def reached(h, t, S, H, kH=1.004):
    """a sell target for something you already hold: reached within H hours?"""
    if t + H >= len(h):
        return None
    return int(any((h[v].get("avgHighPrice") or 0) * kH >= S for v in range(t + 1, t + 1 + H)))


def other_rows(r, h, t, x, meta):
    """Lowball offers, Spikes & dumps setups and the Positions sell targets, judged like the plan"""
    iid, out = meta["id"], []
    base = dict(item=meta["name"], id=iid, t=x["timestamp"], lo=x.get("avgLowPrice"), hi=x.get("avgHighPrice"),
                d1=r.get("d1"), d18=r.get("d18"), falling=int(bool(r.get("falling"))), vs60=r.get("vs60"),
                risk="|".join(r.get("risk") or []), limit=r.get("limit"),
                vol=min(r.get("volHigh24") or 0, r.get("volLow24") or 0))
    for o in r.get("lowball") or []:
        b = o.get("bt") or {}
        oc = outcome_w(h, t, o["buy"], o["sell"], 12, 48, iid)
        if oc:
            out.append(dict(base, kind=f"lowball{o['reach']}", buy=o["buy"], sell=o["sell"], net=o["net"],
                            pfill=(b.get("fill", 0) / b["n"]) if b.get("n") else None,
                            pev=b.get("ev"), pwin=(b.get("win", 0) / b["fill"]) if b.get("fill") else None, **oc))
    for k, bh, sh in (("dump", 48, 24), ("lowballEv", 48, 24), ("spike", 12, 72), ("highballEv", 12, 72)):
        e = r.get(k) or {}
        if not e.get("events") or e.get("days", 0) < 3 or not e.get("bid") or not e.get("list"):
            continue
        oc = outcome_w(h, t, e["bid"], e["list"], bh, sh, iid)
        if oc:
            out.append(dict(base, kind=k, buy=e["bid"], sell=e["list"], net=e["net"], pfill=None, pev=e.get("roi"),
                            pwin=None, events=e["events"], days=e["days"], **oc))
    for md, H, claim in (("fast", 24, 0.9), ("typ", 24, 0.7), ("wide", 72, 0.6)):
        m = r.get(md)
        if not m or not m.get("sell"):
            continue
        rc = reached(h, t, m["sell"], H)
        if rc is not None:
            out.append(dict(base, kind=f"sell_{md}", buy=None, sell=m["sell"], net=None, pfill=claim, pev=None, pwin=None,
                            fill=None, sold=rc, pnl=None, held=None, sellvs=(m["sell"] / x["avgLowPrice"] - 1) * 100 if x.get("avgLowPrice") else None))
    return out


OTHER = []


def run_item(args):
    meta, = args
    iid = meta["id"]
    d = get(f"{W}timeseries?id={iid}&timestep=1h")
    if not d or len(d.get("data", [])) < 250:
        return ([], []), None
    h = d["data"]
    n = len(h)
    rows, others = [], []
    d6 = get(f"{W}timeseries?id={iid}&timestep=6h")
    s6 = (d6 or {}).get("data", [])
    last = n - 1 - BUY_H - SELL_H
    for t in range(max(180, last - STARTS), last + 1, STEP):
        x = h[t]
        lo, hi = x.get("avgLowPrice"), x.get("avgHighPrice")
        if not lo or not hi:
            continue
        live = {"high": hi, "low": lo, "highTime": x["timestamp"], "lowTime": x["timestamp"]}
        d24 = {"highPriceVolume": sum(y.get("highPriceVolume") or 0 for y in h[t - 23:t + 1]),
               "lowPriceVolume": sum(y.get("lowPriceVolume") or 0 for y in h[t - 23:t + 1])}
        lt = ltv = None                       # 60-day median and normal deviation as the scan has them at time t
        m60 = [v for v in (app.mid_of(y) for y in [y for y in s6 if y["timestamp"] <= x["timestamp"]][-240:]) if v]
        if len(m60) >= 40:
            lt = app.med(m60)
            ltv = round(app.med([abs(v / lt - 1) for v in m60]) * 100, 2)
        try:
            r = app.analyse(meta, live, d24, h[:t + 1], lt, ltv)
        except Exception as e:
            continue
        if not r:
            continue
        kL, kH = 0.996, 1.004
        others += other_rows(r, h, t, x, meta)
        cands = [flip(r, r.get("fast"), lo, "fast"), flip(r, r.get("typ"), lo, "day"), ladder(r, lo), replay_cand(r, lo)]
        for c in cands:
            if not c:
                continue
            o = outcome(h, t, c, kL, kH, iid)
            rows.append(dict(item=meta["name"], id=iid, t=x["timestamp"], lo=lo, hi=hi, **c, **o,
                             d1=r.get("d1"), d3=r.get("d3"), d7=r.get("d7"), d18=r.get("d18"), drift=r.get("drift"),
                             falling=int(bool(r.get("falling"))), rb=int(bool(r.get("rangeBound"))), vs60=r.get("vs60"),
                             risk="|".join(r.get("risk") or []), stab=r.get("stability"), ltv=r.get("ltv"),
                             limit=r.get("limit"), level=r.get("level"),
                             vol=min(d24["highPriceVolume"], d24["lowPriceVolume"])))
    return (rows, others), {"id": iid, "name": meta["name"], "limit": meta.get("limit"),
                  "h": [[x["timestamp"], x.get("avgHighPrice"), x.get("avgLowPrice"), x.get("highPriceVolume"), x.get("lowPriceVolume")] for x in h]}


SERIES = {}


def main():
    mapping = {m["id"]: m for m in get(W + "mapping")}
    scan = get(SITE + "/data/scan.json")["results"]
    pool = []
    for r in scan:
        if r["id"] == 13190 or not r.get("low") or r["low"] < 100_000:
            continue
        v = min(r.get("volHigh24") or 0, r.get("volLow24") or 0)
        if v < 10 or r["id"] not in mapping:
            continue
        pool.append((v * r["low"], r["id"]))
    pool.sort(reverse=True)
    n_items = int(os.environ.get("EVAL_ITEMS", "250"))
    metas = [(mapping[i],) for _, i in pool[:n_items]]
    print(f"items {len(metas)}, starts every {STEP}h over the last {STARTS}h that have a future", flush=True)
    rows = []
    t0 = time.time()
    with ProcessPoolExecutor(max_workers=os.cpu_count() or 2) as ex:
        series = []
        others = []
        for k, ((rr, oo), ser) in enumerate(ex.map(run_item, metas, chunksize=2)):
            rows += rr
            others += oo
            if ser:
                series.append(ser)
            if k % 25 == 0:
                print(f"  {k}/{len(metas)} items, {len(rows)} rows, {time.time()-t0:.0f}s", flush=True)
    with open("eval_rows.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    keys = sorted({k for o in others for k in o})
    with open("eval_other.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(others)
    print(f"other rows {len(others)}")
    import gzip
    with gzip.open("eval_series.json.gz", "wt") as f:
        json.dump(series, f)
    print(f"rows {len(rows)} in {time.time()-t0:.0f}s")


if __name__ == "__main__":
    main()
