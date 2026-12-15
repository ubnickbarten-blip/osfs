"""
Run ONE scan and write the results as static files (for GitHub Actions / GitHub Pages).

    python scan_once.py <output_dir>

Writes <output_dir>/data/scan.json and <output_dir>/data/status.json, which index.html reads in static mode.
Settings come from environment variables / config.env, exactly like the server version.
"""
import asyncio
import json
import sys
import time
from pathlib import Path

import app


async def main(out_dir: Path) -> int:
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
    status = {
        "scanned_at": s["scanned_at"], "next_scan": None, "duration": s["duration"], "running": False,
        "error": None, "pool": s["pool"], "analysed": s["analysed"], "eligible": s.get("eligible", 0),
        "pool_size_cfg": app.CFG["pool_size"], "min_volume": app.CFG["pool_min_volume"],
        "api_calls": app.api.calls, "mock": app.CFG["mock"], "tz": app.CFG["tz"],
        "spike_pct": app.CFG["spike_pct"], "interval_min": app.CFG["scan_interval_min"], "static": True,
        "generated_at": time.time(),
    }
    (data / "status.json").write_text(json.dumps(status))
    print(f"OK: {s['analysed']} items analysed ({s['pool']} scanned / {s.get('eligible', 0)} eligible) "
          f"in {s['duration']}s, {app.api.calls} API calls")
    return 0


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "site")
    sys.exit(asyncio.run(main(out)))
