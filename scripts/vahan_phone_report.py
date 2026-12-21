"""Send one state change from the moto's worker to the console, then exit.

    python -m scripts.vahan_phone_report paused --reason "phone in use" --battery 54

Called by scripts/phone/worker.sh when it pauses, resumes or holds back a
VAHAN run (events: paused | resumed | waiting). It reuses the runner's
reporter, so the URL and key come from the same ~/.vahan-status file.

This is a separate module, not a flag on scripts.vahan_phone_runner, on
purpose: the worker finds the VAHAN run by matching "scripts.vahan_phone_runner"
in process command lines (to freeze it, stop it, and adopt it after a
restart). A reporter under that name would be frozen, killed or adopted as if
it were the run.

Exit 0 = delivered; 1 = not delivered (no key installed, or offline). Never
raises on a network error - a report must never disturb the worker.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path

from scripts.vahan_phone_runner import WORKER_EVENTS, Night, StatusReporter, send_worker_event


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Report a worker state change to the console")
    p.add_argument("event", choices=WORKER_EVENTS)
    p.add_argument("--reason", help="why, e.g. 'phone in use'")
    p.add_argument("--battery", type=int, help="battery percent, if known")
    p.add_argument("--shared", default="/sdcard/Download/vahan", help="where runner.log lives")
    args = p.parse_args(argv)
    night = Night(Path(args.shared), dt.datetime.now())  # only used to log a failed send
    return (
        0 if send_worker_event(StatusReporter(night), args.event, args.reason, args.battery) else 1
    )


if __name__ == "__main__":
    sys.exit(main())
