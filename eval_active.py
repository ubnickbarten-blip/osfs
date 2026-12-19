"""Replay test of Active flips (quick live flips) on 5-minute data (~30h per item, the Wiki keeps 365 points).

At every 15 minutes it takes the price at that moment as the live price and applies the site's Active rule: bid
at the insta-sell price + 1, sell at the live insta-buy but never above the last hour's average insta-buy
(falling items minus ~2h of slide). The bid must fill within 30 minutes, the sell within 2 hours, else it counts
at the mid price after 2 hours (minus tax). Writes eval_active.csv and prints a summary."""
import csv, json, math, os, statistics, time, urllib.request
from concurrent.futures import ProcessPoolExecutor

import os as _os
_REPO = _os.environ.get("GITHUB_REPOSITORY", "")            # owner/name inside GitHub Actions
SITE = _os.environ.get("OSFS_SITE") or (f"https://{_REPO.split('/')[0].lower()}.github.io/{_REPO.split('/')[1]}" if "/" in _REPO else "http://localhost:8000")
UA = {"User-Agent": _os.environ.get("OSRS_USER_AGENT") or f"osfs ({'github.com/' + _REPO if _REPO else 'self-hosted'})"}
W = "https://prices.runescape.wiki/api/v1/osrs/"
BUY_B, SELL_B = 6, 24            # 30 minutes to fill the bid, then 2 hours to sell


def get(url):
    for a in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=40) as r:
                return json.load(r)
        except Exception:
            time.sleep(2 + a * 3)
    return None


def tax(p, iid):
    return 0 if iid == 13190 or p < 50 else min(5_000_000, math.floor(p * 0.02))


def run(args):
    iid, name, drift = args
    d = get(f"{W}timeseries?id={iid}&timestep=5m")
    if not d:
        return []
    m = d.get("data", [])
    out = []
    for t in range(12, len(m) - BUY_B - SELL_B, 3):
        x = m[t]
        lo, hi = x.get("avgLowPrice"), x.get("avgHighPrice")
        if not lo or not hi:
            continue
        hs = [y["avgHighPrice"] for y in m[t - 11:t + 1] if y.get("avgHighPrice")]
        h1 = statistics.fmean(hs) if hs else hi
        buy = lo + 1
        sell = round((min(hi, h1) - 1) * (1 + min(drift or 0, 0) / 100 * 2 / 24))
        net = sell - tax(sell, iid) - buy
        if net <= 0:
            continue
        f = None
        for u in range(t + 1, t + 1 + BUY_B):
            y = m[u]
            if y.get("avgLowPrice") and (y.get("lowPriceVolume") or 0) > 0 and y["avgLowPrice"] <= buy * 1.002:
                f = u
                break
        if f is None:
            out.append(dict(id=iid, item=name, t=x["timestamp"], buy=buy, sell=sell, pred=net / buy * 100, fill=0, sold=None, pnl=0.0,
                            v1=sum((y.get("lowPriceVolume") or 0) + (y.get("highPriceVolume") or 0) for y in m[t - 11:t + 1])))
            continue
        res = None
        for v in range(f + 1, f + 1 + SELL_B):
            y = m[v]
            if y.get("avgHighPrice") and (y.get("highPriceVolume") or 0) > 0 and y["avgHighPrice"] >= sell * 0.998:
                res = (1, net / buy * 100)
                break
        if res is None:
            e = m[min(f + SELL_B, len(m) - 1)]
            mid = statistics.fmean([p for p in (e.get("avgLowPrice"), e.get("avgHighPrice")) if p] or [buy])
            res = (0, (mid - tax(mid, iid) - buy) / buy * 100)
        out.append(dict(id=iid, item=name, t=x["timestamp"], buy=buy, sell=sell, pred=net / buy * 100, fill=1, sold=res[0], pnl=res[1],
                        v1=sum((y.get("lowPriceVolume") or 0) + (y.get("highPriceVolume") or 0) for y in m[t - 11:t + 1])))
    return out


def main():
    scan = get(SITE + "/data/scan.json")["results"]
    pool = sorted(((min(r.get("volHigh24") or 0, r.get("volLow24") or 0) * (r.get("low") or 0), r["id"], r["name"], r.get("drift"))
                   for r in scan if r["id"] != 13190 and (r.get("low") or 0) >= 10_000 and min(r.get("volHigh24") or 0, r.get("volLow24") or 0) >= 50),
                  reverse=True)[:int(os.environ.get("EVAL_ITEMS", "400"))]
    rows = []
    with ProcessPoolExecutor(max_workers=os.cpu_count() or 2) as ex:
        for rr in ex.map(run, [(i, n, d) for _, i, n, d in pool], chunksize=4):
            rows += rr
    with open("eval_active.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"active rows {len(rows)}")


if __name__ == "__main__":
    main()
