"""Hourly log of the Best plan's top 10 (Max profit, Balanced and Safe), so the predictions can be checked later against what
really happened (evaluate with eval_log.py).

Reads <site>/data/scan.json and prints ONE json line: the scan time plus, per mode, the top 10 the site would show
at that moment (same rules as the site's Best plan: replay setup, fill >= 60%, no rally chasing, not far above the
60-day price, qty <= one buy limit / half the units that trade at the bid in 12h / at the sell in 24h). The scan workflow appends the line to
plan_log.jsonl on the plan-log branch."""
import json, math, sys

SHARE, MIN_FILL, TOP = 50, 0.6, 30   # 30 per mode: the top 8 is what you see, the rest gives the checker a bigger, less cherry-picked sample


def tax(p, iid):
    return 0 if iid == 13190 or p < 50 else min(5_000_000, math.floor(p * 0.02))


def pick(results, mode):
    out = []
    for r in results:
        rp = r.get("replay") or {}
        cell = (rp if rp.get("edge") else None) if mode == "safe" else (rp.get("max") or rp.get("bal")) if mode == "max" else rp.get("bal")
        if not cell or r["id"] == 13190 or not r.get("low") or cell["fill"] < MIN_FILL:
            continue
        risk = r.get("risk") or []
        if (r.get("d1") or 0) > 1 or ("rally" in risk and "falling" in risk) or (r.get("vs60") or 0) > 25:
            continue                     # Dec 30: risen >1% in 24h lost money in every list (site rule PLAN_MAX_RISE)
        if (cell.get("m") or 0) <= 1.5:
            continue                     # Dec 30: margin after tax <= 1.5% lost money (site rule PLAN_MIN_SPREAD)
        buy = round(r["low"] * (1 - cell["g"] / 100)) if cell["g"] else r["low"] + 1
        sell = buy * (1 + cell["m"] / 100) / 0.98
        if sell * 0.02 > 5e6:
            sell = buy * (1 + cell["m"] / 100) + 5e6
        sell = round(sell)
        net = sell - tax(sell, r["id"]) - buy
        v = min(cell["qB"], cell["qS"]) if cell.get("qB") is not None else min(r.get("volHigh24") or 0, r.get("volLow24") or 0) / 2
        q = int(min(r.get("limit") or 8, cell.get("q") or max(1, SHARE / 100 * v)))
        if q < 1 or net <= 0:
            continue
        score = (cell["lcb"] if mode == "safe" else cell["mean"]) / 100 * buy * q
        out.append({"id": r["id"], "name": r["name"], "low": r["low"], "high": r.get("high"), "buy": buy, "sell": sell,
                    "q": q, "net": net, "g": cell["g"], "m": cell["m"], "fill": cell["fill"], "sold": cell["sold"],
                    "pstuck": cell.get("pstuck"), "qB": cell.get("qB"), "qS": cell.get("qS"), "exp": cell["mean"], "safe": cell["lcb"], "score": round(score),
                    "d1": r.get("d1"), "d18": r.get("d18"), "vs60": r.get("vs60"), "falling": bool(r.get("falling")),
                    "limitGuess": bool(r.get("limitGuess"))})
    out.sort(key=lambda x: -x["score"])
    return out[:TOP]


def pick_view(results, view):
    """Top of the other views, logged the same way so every view's buy/sell predictions get checked:
    flips_fast / flips_day = the scan's Fast / Day bands (ranked by today's margin x qty), standing = standing dip bids."""
    out = []
    for r in results:
        if r["id"] == 13190 or not r.get("low"):
            continue
        if view == "standing":
            d = r.get("dipbid") or {}
            if not d.get("edge") or not d.get("bid") or (r.get("d1") or 0) >= -1:
                continue                 # Dec 30: standing bids only after a >1% drop that day (site rule)
            buy, sell, q, score = d["bid"], d["list"], int(r.get("limit") or 8), d.get("day") or 0
            exp = (d.get("day") or 0) / (buy * q) * 100 if buy else 0
            fill, sold = d.get("fill") or 0, d.get("sold") or 0
        else:
            b = r.get("fast" if view == "flips_fast" else "typ") or {}
            if not b.get("buy") or not b.get("sell"):
                continue
            buy, sell = b["buy"], b["sell"]
            q = int(max(1, min(r.get("limit") or 8, SHARE / 100 * min(b.get("vB") or 0, b.get("vS") or 0))))
            bt = b.get("bt") or {}
            exp = bt.get("ev") or 0
            fill = (bt.get("fill") or 0) / bt["n"] if bt.get("n") else 0
            sold = (bt.get("win") or 0) / bt["fill"] if bt.get("fill") else 0
            score = (sell - tax(sell, r["id"]) - buy) * q
        net = sell - tax(sell, r["id"]) - buy
        if net <= 0:
            continue
        out.append({"id": r["id"], "name": r["name"], "low": r["low"], "high": r.get("high"), "buy": buy, "sell": sell, "q": q,
                    "net": net, "exp": round(exp, 3), "fill": round(fill, 3), "sold": round(sold, 3), "score": round(score), "d1": r.get("d1"), "d18": r.get("d18"), "vs60": r.get("vs60"),
                    "falling": bool(r.get("falling")), "level": r.get("level")})
    out.sort(key=lambda x: -x["score"])
    return out[:TOP]


def main(path):
    s = json.load(open(path))
    R = s["results"]
    d1s = sorted(r["d1"] for r in R if r.get("d1") is not None and min(r.get("volHigh24") or 0, r.get("volLow24") or 0) >= 50 and (r.get("low") or 0) >= 1e5)
    line = {"t": s["scanned_at"], "market_d1": d1s[len(d1s) // 2] if len(d1s) > 30 else None,
            "max": pick(R, "max"), "balanced": pick(R, "balanced"), "safe": pick(R, "safe"),
            "flips_fast": pick_view(R, "flips_fast"), "flips_day": pick_view(R, "flips_day"), "standing": pick_view(R, "standing")}
    print(json.dumps(line, separators=(",", ":")))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "site/data/scan.json")
