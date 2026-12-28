"""Dump the 5-minute series (~30h) and the 1-hour series (~15 days) of the 400 most traded items (gp volume) to
eval_5m.json.gz, for offline tests of intraday rules (cycle.py)."""
import gzip, json, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
UA = {"User-Agent": "osfs-eval (github.com/ubnickbarten-blip/osfs)"}
get = lambda p: json.load(urllib.request.urlopen(urllib.request.Request("https://prices.runescape.wiki/api/v1/osrs/" + p, headers=UA), timeout=60))
M = {m["id"]: m for m in get("mapping")}; D = get("24h")["data"]
lim_extra = json.load(open("static/limits_extra.json"))
items = []
for k, d in D.items():
    iid = int(k); m = M.get(iid)
    if not m: continue
    v = min(d.get("highPriceVolume") or 0, d.get("lowPriceVolume") or 0); p = d.get("avgLowPrice") or 0
    if v >= 200 and p >= 20: items.append((v * p, iid))
items = [i for _, i in sorted(items, reverse=True)[:400]]
def one(i):
    f = lambda step: [[x["timestamp"], x.get("avgHighPrice"), x.get("avgLowPrice"), x.get("highPriceVolume"), x.get("lowPriceVolume")] for x in get(f"timeseries?id={i}&timestep={step}")["data"]]
    try: return {"id": i, "name": M[i]["name"], "limit": M[i].get("limit") or (lim_extra.get(str(i)) or [8])[0], "m5": f("5m"), "h1": f("1h")}
    except Exception: return None
with ThreadPoolExecutor(4) as ex:
    out = [x for x in ex.map(one, items) if x]
json.dump(out, gzip.open("eval_5m.json.gz", "wt"))
print(len(out))
