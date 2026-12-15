"""
Windowless launcher for OSFS (used by the autostart task: pythonw.exe serve.py).
pythonw.exe has no console, so stdout/stderr are redirected to data/osfs.log *before*
uvicorn is imported (uvicorn calls sys.stdout.isatty() and would crash otherwise).
"""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
(HERE / "data").mkdir(exist_ok=True)
if sys.stdout is None or sys.stderr is None:
    _log = open(HERE / "data" / "osfs.log", "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stdout or _log
    sys.stderr = sys.stderr or _log

os.chdir(HERE)
sys.path.insert(0, str(HERE))

import app  # noqa: E402  (loads config.env into the environment)
import uvicorn  # noqa: E402

if __name__ == "__main__":
    uvicorn.run(app.app, host=os.getenv("HOST", "0.0.0.0"), port=int(os.getenv("PORT", "8080")),
                use_colors=False, log_level=os.getenv("LOG_LEVEL", "warning"))
