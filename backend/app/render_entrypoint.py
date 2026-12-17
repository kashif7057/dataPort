"""Run the API and its job worker together on a single Render free instance."""
from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import FrameType

log = logging.getLogger("dataport.render")
STOPPING = False


def _request_shutdown(_signum: int, _frame: FrameType | None) -> None:
    global STOPPING
    STOPPING = True


def _stop(processes: list[subprocess.Popen[bytes]]) -> None:
    for process in processes:
        if process.poll() is None:
            process.terminate()
    for process in processes:
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    signal.signal(signal.SIGTERM, _request_shutdown)
    signal.signal(signal.SIGINT, _request_shutdown)
    backend_dir = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    port = env.get("PORT", "10000")
    processes: list[subprocess.Popen[bytes]] = []
    try:
        processes.append(subprocess.Popen([sys.executable, "-m", "app.worker"], cwd=backend_dir, env=env))
        processes.append(subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", port],
            cwd=backend_dir,
            env=env,
        ))
        while not STOPPING:
            for name, process in zip(("worker", "api"), processes):
                returncode = process.poll()
                if returncode is not None:
                    log.error("%s exited unexpectedly with status %s", name, returncode)
                    return returncode or 1
            time.sleep(1)
        return 0
    finally:
        _stop(processes)


if __name__ == "__main__":
    raise SystemExit(main())
