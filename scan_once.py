"""
Run ONE scan and write the results as static files (for GitHub Actions / GitHub Pages).

    python scan_once.py <output_dir>

Writes <output_dir>/data/scan.json, status.json and events.json, which index.html reads in static mode.
Settings come from environment variables / config.env, exactly like the server version.

The long-term spike/dump log (events.json) has to survive between runs. Before scanning, the newest of
these is loaded:
  - PREV_EVENTS_URL   the events.json of the live site (set by the GitHub workflow)
  - history/events.json   the weekly backup committed to the repo
  - data/events.json      a local copy (server / laptop use)
If none exists the log starts empty; the last 15 days (hourly) and 90 days (6h backfill) are rebuilt from
the Wiki API anyway, so only history older than that depends on these copies.
"""
import asyncio
import json
import os
import sys
import time
from pathlib import Path

import httpx

import app


def load_previous_log():
    found = []
    url = os.getenv("PREV_EVENTS_URL", "").strip()
    if url:
        try:
            r = httpx.get(url, headers={"User-Agent": app.CFG["user_agent"]}, timeout=60,
                          follow_redirects=True, params={"t": int(time.time())})
            if r.status_code == 200:
                found.append(("live site", r.json()))
            else:
                print(f"previous log: {url} -> HTTP {r.status_code}")
        except Exception as e:
            print(f"previous log: {url} failed: {e!r}")
    for p in (app.ROOT / "history" / "events.json", app.EVENTS_FILE):
        if p.exists():
            try:
                found.append((str(p.relative_to(app.ROOT)), json.loads(p.read_text())))
            except Exception as e:
                print(f"previous log: {p} unreadable: {e!r}")
    found = [f for f in found if isinstance(f[1], dict) and isinstance(f[1].get("items"), dict)]
    if not found:
        print("previous log: none found, starting a new one")
        return
    src, obj = max(found, key=lambda f: f[1].get("updated") or 0)
    app.log_load(obj)
    print(f"previous log: {len(app.LOG['items'])} items from {src}")


async def main(out_dir: Path) -> int:
    load_previous_log()
    await app.api.start()
    try:
        await app.run_scan()
    finally:
        await app.api.stop()

    s = app.STATE
    if s["error"] or not s["results"]:
        print(f"Scan failed: {s['error'] or 'no results'}", file=sys.stderr)
        return 1

    data = out_dir / "data"
    data.mkdir(parents=True, exist_ok=True)
    (data / "scan.json").write_text(json.dumps({"scanned_at": s["scanned_at"], "results": s["results"]},
                                               separators=(",", ":")))
    (data / "events.json").write_text(app.log_dump())
    status = {
        "scanned_at": s["scanned_at"], "next_scan": None, "duration": s["duration"], "running": False,
        "error": None, "pool": s["pool"], "analysed": s["analysed"], "eligible": s.get("eligible", 0),
        "pool_size_cfg": app.CFG["pool_size"], "min_volume": app.CFG["pool_min_volume"],
        "api_calls": app.api.calls, "mock": app.CFG["mock"], "tz": app.CFG["tz"],
        "spike_pct": app.CFG["spike_pct"], "interval_min": app.CFG["scan_interval_min"], "static": True,
        "logged": s.get("logged", 0), "backfilled": s.get("backfilled", 0),
        "event_log_pct": app.CFG["event_log_pct"], "generated_at": time.time(),
    }
    (data / "status.json").write_text(json.dumps(status))
    print(f"OK: {s['analysed']} items analysed ({s['pool']} scanned / {s.get('eligible', 0)} eligible) "
          f"in {s['duration']}s, {app.api.calls} API calls; event log {s.get('logged', 0)} items, "
          f"{s.get('backfilled', 0)} backfilled this run")
    return 0


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "site")
    sys.exit(asyncio.run(main(out)))
