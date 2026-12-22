"""Dump the 6-hour price series (~90 days) of the eval item pool (ids from eval_series.json.gz on the eval-data
branch) to eval_6h.json.gz, for offline replay tests of multi-day rules (30-day range / swing)."""
import gzip, json, sys, time
from concurrent.futures import ThreadPoolExecutor
from eval_plan import get, W

ids = json.load(open(sys.argv[1]))
def one(i):
    d = get(f"{W}timeseries?id={i}&timestep=6h")
    return {"id": i, "h": [[x["timestamp"], x.get("avgHighPrice"), x.get("avgLowPrice"), x.get("highPriceVolume"), x.get("lowPriceVolume")] for x in (d or {}).get("data", [])]}
with ThreadPoolExecutor(4) as ex:
    out = list(ex.map(one, ids))
json.dump(out, gzip.open("eval_6h.json.gz", "wt"))
print(len(out), sum(len(x["h"]) for x in out))
