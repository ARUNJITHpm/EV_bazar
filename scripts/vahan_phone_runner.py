"""Nightly VAHAN runner for the Android phone (Termux). Standard library only.

    python -m scripts.vahan_phone_runner --until 06:00     # what cron runs
    python -m scripts.vahan_phone_runner --plan            # show the plan, run nothing

VAHAN refuses datacenter IPs and the owner forbids scraping on the laptop
(AGENTS.md), so the scrape runs on the owner's phone, 02:00-06:00, on its
mobile connection. A full pass takes longer than one night, so the work is
organised as a **campaign** - a fixed list of scrape jobs with one snapshot
date - that the runner advances a little each night until it is complete:

  * the first campaign is the **backfill**: month-wise by vehicle category
    and by maker, then the yearly table, for the last four calendar years;
  * after that, one campaign per month, started on the 1st: the year holding
    the month that just ended, month-wise (a whole year is one read per RTO,
    so the late corrections to earlier months come free); in January, April,
    July and October also the yearly table, all four years.

The database is never touched from here. A campaign is only "complete" when
every (state, RTO, year) of every job is covered - by data, or by a marker
that says the RTO was read and is genuinely empty - and the laptop ingests a
campaign only then (``scripts.vahan_from_phone``), once, so a half-finished
scrape never spends Neon's transfer allowance.

What can go wrong at night, and what happens:
  * no network: wait and re-check every 5 minutes, give up at 05:30 - the
    night is skipped and logged; the campaign just finishes a night later;
  * the scraper dies (network drop, Android kills Chrome, VAHAN hiccups):
    back off, re-check the network, restart it - resume continues from the
    journal (``scrape_vahan.JournaledCsv``), losing at most the RTO in flight;
  * 06:00: SIGTERM to the scraper; the RTO in flight is re-read next night;
  * VAHAN answers empty for 3 RTOs in a row: treated as a block - wait, retry
    once, then stop for the night without marking anything done;
  * two runners (cron fires at 02, 03, 04 and 05 in case 02:00 was missed):
    a lock file makes the later ones exit at once.

Each night ends with ``status.txt`` saying how far the campaign got. The same
progress goes to the console's VAHAN page (``StatusReporter``): at the start,
every 10 minutes, at the end, and on idle nights - so a night that never
starts shows up as silence there, without plugging the phone in.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import datetime as dt
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from app.domain.vahan.completeness import missing_pairs
from app.domain.vahan.monthly import ALL_RTOS, journal_rto

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "data" / "vahan" / "rto_reference.csv"
URL = "https://vahan.parivahan.gov.in/vahan4dashboard/vahan/view/reportview.xhtml"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    " (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
STATES = ("KL", "TN")
#: The scraper's exit status for "N empty reads in a row" (scrape_vahan).
EXIT_EMPTY_STREAK = 3
#: Months whose campaign also refreshes the yearly table.
YEARLY_MONTHS = (1, 4, 7, 10)

MODES = ("vehicle_category", "maker", "yearly")
#: ``URL=`` and ``TOKEN=`` lines for the console progress report. Lives in
#: Termux's private home, not on shared storage: the token is the phone's
#: upload-only key (it can append a progress row and nothing else).
STATUS_CONFIG = Path.home() / ".vahan-status"
#: Created by the phone's worker to ask for a clean stop (see Night.seconds_left).
STOP_FILE = Path.home() / ".vahan-stop"
#: How often a running night reports its progress.
PROGRESS_EVERY = 10 * 60


# ------------------------------------------------------------------ the plan


@dataclass
class Job:
    mode: str  # "vehicle_category" | "maker" | "yearly"
    years: list[str]
    out: str  # CSV file name inside the campaign directory

    @property
    def per_state(self) -> bool:
        return self.mode == "maker"


@dataclass
class Campaign:
    id: str
    kind: str  # "backfill" | "monthly"
    month: str  # "YYYY-MM" this campaign stands for
    snapshot_date: str  # the capture vintage stamped at ingest
    jobs: list[Job]
    states: list[str] = field(default_factory=lambda: list(STATES))
    status: str = "running"  # "running" | "complete"
    completed_at: str | None = None
    nights: list[dict[str, Any]] = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2)

    @classmethod
    def from_json(cls, text: str) -> Campaign:
        data = json.loads(text)
        data["jobs"] = [Job(**j) for j in data["jobs"]]
        return cls(**data)


def _jobs(years: list[str], *, yearly: bool, tag: str) -> list[Job]:
    jobs = [
        Job("vehicle_category", years, f"monthly_vehicle_category_{tag}.csv"),
        Job("maker", years, f"monthly_maker_{tag}.csv"),
    ]
    if yearly:
        jobs.append(Job("yearly", years, f"scrape_{tag}.csv"))
    return jobs


def previous_month(today: dt.date) -> dt.date:
    return (today.replace(day=1) - dt.timedelta(days=1)).replace(day=1)


def plan_campaign(today: dt.date, existing: list[Campaign]) -> Campaign | None:
    """The campaign to work on tonight, or None when there is nothing to do.

    A running campaign always comes first. Otherwise: the backfill if there has
    never been one, else this month's campaign if it does not exist yet. The
    backfill stands for the month it started in, so that month gets no second
    campaign.
    """
    for c in existing:
        if c.status == "running":
            return c
    stamp = today.isoformat()
    month = f"{today:%Y-%m}"
    if not any(c.kind == "backfill" for c in existing):
        years = [str(y) for y in range(today.year - 3, today.year + 1)]
        tag = f"{today:%Y%m}_backfill"
        return Campaign(
            id=f"{month}-backfill",
            kind="backfill",
            month=month,
            snapshot_date=stamp,
            jobs=_jobs(years, yearly=True, tag=tag),
        )
    if any(c.month == month for c in existing):
        return None
    # The month that just ended decides the year: on 1 January that is the
    # previous year (December), never the new one, which has no data yet -
    # an empty year would read as a VAHAN block.
    year = previous_month(today).year
    months_years = [str(year)]
    yearly = today.month in YEARLY_MONTHS
    jobs = _jobs(months_years, yearly=False, tag=f"{today:%Y%m}")
    if yearly:
        jobs.append(
            Job("yearly", [str(y) for y in range(year - 3, year + 1)], f"scrape_{today:%Y%m}.csv")
        )
    return Campaign(id=month, kind="monthly", month=month, snapshot_date=stamp, jobs=jobs)


def load_refs(seed: Path = SEED) -> list[tuple[str, str]]:
    with seed.open(newline="", encoding="utf-8") as fh:
        return [(r["state_code"], r["rto"]) for r in csv.DictReader(fh)]


def job_missing(
    job: Job, directory: Path, refs: list[tuple[str, str]], states: list[str]
) -> list[tuple[str, str, str]]:
    path = directory / job.out
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    # Rows only count once journaled: the scraper's resume drops the rest, and
    # so must this count, or a killed RTO would read as done in the morning.
    journal = directory / (job.out + ".done")
    if text and journal.exists():
        done = {
            tuple(line.split("\t", 1))
            for line in journal.read_text(encoding="utf-8").splitlines()
            if "\t" in line
        }
        lines = text.splitlines(keepends=True)
        kept = [lines[0]]
        for line in lines[1:]:
            # Both CSV shapes key on (rto, year): column 2 is the yearly
            # "period" or the monthly "YYYY-MM-01".
            cells = next(csv.reader([line]), [])
            if len(cells) <= 2:
                continue
            year = cells[2][:4]
            # A state-wide key carries its state (journal_rto); a bare "ALL"
            # is a journal from before that, read the way the scraper reads it.
            if (journal_rto(cells[0], cells[1]), year) in done or (
                cells[1] == ALL_RTOS and (ALL_RTOS, year) in done
            ):
                kept.append(line)
        text = "".join(kept)
    return missing_pairs(text, refs, states=states, years=job.years, per_state=job.per_state)


def progress(
    campaign: Campaign, directory: Path, refs: list[tuple[str, str]]
) -> tuple[int, int, dict[str, int]]:
    """(done, total, missing-per-job) across the campaign's jobs."""
    done = total = 0
    per_job: dict[str, int] = {}
    for job in campaign.jobs:
        missing = len(job_missing(job, directory, refs, campaign.states))
        if job.per_state:
            size = len(campaign.states) * len(job.years)
        else:
            size = sum(1 for s, _ in refs if s in campaign.states) * len(job.years)
        per_job[job.out] = missing
        total += size
        done += size - missing
    return done, total, per_job


# ------------------------------------------------------------- the machinery


class Night:
    """One night's run: logging, deadline, network, scraper processes."""

    def __init__(self, shared: Path, deadline: dt.datetime) -> None:
        self.shared = shared
        self.deadline = deadline
        self.log_path = shared / "runner.log"
        shared.mkdir(parents=True, exist_ok=True)

    def log(self, message: str) -> None:
        line = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {message}"
        print(line, flush=True)
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    def seconds_left(self) -> float:
        # The phone's worker (scripts/phone/worker.sh) asks for a clean stop by
        # creating STOP_FILE - e.g. the owner has been using the phone for 10
        # minutes. Treating it as "deadline reached" reuses the same clean path:
        # SIGTERM the scraper, the RTO in flight is re-read next run.
        if STOP_FILE.exists():
            return 0.0
        return (self.deadline - dt.datetime.now()).total_seconds()

    def network_ok(self) -> bool:
        request = urllib.request.Request(URL, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
                return bool(response.status == 200)
        except Exception as exc:  # noqa: BLE001 - any failure means "not now"
            self.log(f"network check failed: {type(exc).__name__}: {exc}")
            return False

    def wait_for_network(self, give_up_before: float = 30 * 60) -> bool:
        while True:
            if self.network_ok():
                return True
            if self.seconds_left() - 300 < give_up_before:
                return False
            self.log("no network / VAHAN unreachable - retrying in 5 minutes")
            for _ in range(30):  # 5 minutes, but a stop request ends the wait
                if self.seconds_left() <= 0:
                    return False
                time.sleep(10)

    def run_scraper(self, job: Job, directory: Path, states: list[str]) -> int | None:
        """Run one scrape until it ends or the deadline. None = stopped at deadline."""
        command = [
            sys.executable,
            "-u",
            "-m",
            "scripts.scrape_vahan",
            "--state",
            ",".join(states),
            "--years",
            ",".join(job.years),
            "--out",
            str(directory / job.out),
        ]
        if job.mode != "yearly":
            command += ["--monthly", job.mode]
        prefix = os.environ.get("PREFIX", "/data/data/com.termux/files/usr")
        env = {
            "VAHAN_DRIVER": "selenium",
            "VAHAN_CHROME_BINARY": f"{prefix}/bin/chromium-browser",
            "VAHAN_CHROMEDRIVER": f"{prefix}/bin/chromedriver",
            "VAHAN_POLITE_DELAY": "2,5",
            **os.environ,
        }
        self.log(f"start: {job.mode} {','.join(job.years)} -> {job.out}")
        process = subprocess.Popen(  # noqa: S603 - fixed argv, our own module
            command,
            cwd=ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,  # its own group: Chrome dies with it
        )

        def pump() -> None:
            assert process.stdout is not None
            for line in process.stdout:
                self.log("  | " + line.rstrip())

        reader = threading.Thread(target=pump, daemon=True)
        reader.start()
        while process.poll() is None:
            if self.seconds_left() <= 0:
                self.log(f"{self.deadline:%H:%M} reached - stopping the scraper")
                self.stop(process)
                reader.join(timeout=10)
                return None
            time.sleep(5)
        reader.join(timeout=10)
        self.log(f"scraper exited {process.returncode}")
        return process.returncode

    def stop(self, process: subprocess.Popen[str]) -> None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGTERM)  # scraper quits Chrome on SIGTERM
        try:
            process.wait(timeout=60)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=30)
        kill_strays()


def kill_strays() -> None:
    """Chrome/chromedriver left behind by a crash or a killed Termux."""
    if shutil.which("pkill"):
        for pattern in ("chromedriver", "chromium-browser", "chrome_crashpad"):
            subprocess.run(["pkill", "-f", pattern], check=False)  # noqa: S603,S607


def termux(*command: str) -> None:
    if shutil.which(command[0]):
        with contextlib.suppress(Exception):
            subprocess.run(list(command), check=False, timeout=30)  # noqa: S603


def notify(title: str, content: str) -> None:
    termux(
        "termux-notification",
        "--id",
        "vahan-runner",
        "--title",
        title,
        "--content",
        content,
    )


class StatusReporter:
    """Sends progress to the console (POST /api/internal/vahan/phone-report).

    No config file = a silent no-op. Never raises: a failed report must never
    cost a night of scraping.
    """

    def __init__(self, night: Night, config: Path = STATUS_CONFIG) -> None:
        self.night = night
        settings: dict[str, str] = {}
        if config.exists():
            for line in config.read_text(encoding="utf-8").splitlines():
                key, sep, value = line.partition("=")
                if sep:
                    settings[key.strip()] = value.strip()
        self.url = settings.get("URL")
        self.token = settings.get("TOKEN")

    def send(
        self,
        event: str,
        campaign: Campaign | None = None,
        done: int | None = None,
        total: int | None = None,
        per_job: dict[str, int] | None = None,
        **extra: Any,
    ) -> bool:
        if not (self.url and self.token):
            return False
        body: dict[str, Any] = {
            "event": event,
            "phone_time": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "done": done,
            "total": total,
            "missing": per_job,
            **{
                k: v.isoformat(timespec="seconds") if isinstance(v, dt.datetime) else v
                for k, v in extra.items()
            },
        }
        if campaign is not None:
            body |= {
                "campaign_id": campaign.id,
                "campaign_kind": campaign.kind,
                "campaign_status": campaign.status,
                # Lets the console see when this campaign's rows reach Neon.
                "campaign_snapshot": campaign.snapshot_date,
            }
        request = urllib.request.Request(  # noqa: S310 - our own https endpoint
            self.url,
            data=json.dumps(body).encode(),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "X-Vahan-Phone-Token": self.token,
                "User-Agent": "vahan-phone-runner",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
                return bool(200 <= response.status < 300)
        except Exception as exc:  # noqa: BLE001 - reporting is best-effort
            self.night.log(f"progress report failed: {type(exc).__name__}: {exc}")
            return False


#: What scripts/phone/worker.sh may report about the phone (migration 0028).
WORKER_EVENTS = ("paused", "resumed", "waiting")


def send_worker_event(
    reporter: StatusReporter, event: str, reason: str | None, battery: int | None
) -> bool:
    """One state change from the worker: why the run is paused/waiting, and the battery.

    Carries no campaign - the console keeps showing the newest runner report for
    that. A battery reading outside 0-100 (or an unreadable one) is dropped
    rather than sent, because the server would refuse the whole report.
    """
    if event not in WORKER_EVENTS:
        raise ValueError(f"not a worker event: {event}")
    if battery is not None and not 0 <= battery <= 100:
        battery = None
    return reporter.send(
        event, stopped_because=(reason or None) and reason[:160], battery_pct=battery
    )


def report_progress_until(
    stop: threading.Event,
    reporter: StatusReporter,
    campaign: Campaign,
    directory: Path,
    refs: list[tuple[str, str]],
    started: dt.datetime,
    every: float = PROGRESS_EVERY,
) -> None:
    """Every ``every`` seconds until ``stop``: send how far the night has got."""
    while not stop.wait(every):
        with contextlib.suppress(Exception):
            done, total, per_job = progress(campaign, directory, refs)
            reporter.send("progress", campaign, done, total, per_job, night_started_at=started)


def sync_bundle(shared: Path) -> None:
    """Pick up code pushed over adb into the shared folder (next scraper start)."""
    bundle = shared / "bundle"
    if bundle.is_dir():
        shutil.copytree(bundle, ROOT, dirs_exist_ok=True)


def load_campaigns(root: Path) -> list[Campaign]:
    out = []
    for path in sorted(root.glob("*/campaign.json")):
        with contextlib.suppress(Exception):
            out.append(Campaign.from_json(path.read_text(encoding="utf-8")))
    return out


def save(campaign: Campaign, root: Path) -> None:
    directory = root / campaign.id
    directory.mkdir(parents=True, exist_ok=True)
    tmp = directory / "campaign.json.tmp"
    tmp.write_text(campaign.to_json(), encoding="utf-8")
    os.replace(tmp, directory / "campaign.json")


@contextlib.contextmanager
def single_instance(lock_path: Path) -> Any:
    import fcntl  # noqa: PLC0415 - POSIX only; the runner lives on the phone

    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("w") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True


def advance(campaign: Campaign, directory: Path, night: Night, refs: list[tuple[str, str]]) -> str:
    """Work through the campaign's jobs until done or out of time. Returns why it stopped."""
    restarts = 0
    leftovers = False
    for job in campaign.jobs:
        clean_passes = 0
        while job_missing(job, directory, refs, campaign.states):
            if night.seconds_left() < 10 * 60:
                return "deadline"
            if restarts >= 8:
                return "too many failures"
            if clean_passes >= 3:
                # Finished cleanly three times and still short: RTOs the
                # dashboard will not serve tonight. Move on; tomorrow retries.
                night.log(f"{job.out}: still incomplete after 3 clean passes - next job")
                leftovers = True
                break
            code = night.run_scraper(job, directory, campaign.states)
            if code is None:
                return "deadline"
            if code == 0:
                clean_passes += 1  # SKIPped RTOs stay missing; another pass retries
                continue
            restarts += 1
            if code == EXIT_EMPTY_STREAK:
                night.log("VAHAN returned empty for several RTOs in a row - waiting 15 min")
                notify("VAHAN looks blocked", "Empty answers in a row; retrying once.")
                if restarts >= 2 or night.seconds_left() < 30 * 60:
                    return "VAHAN empty/blocked"
                time.sleep(15 * 60)
            else:
                time.sleep(120)
            if not night.wait_for_network():
                return "no network"
            kill_strays()
    return "some RTOs left for tomorrow" if leftovers else "complete"


def parse_until(value: str, now: dt.datetime) -> dt.datetime:
    """``HH:MM`` today (the old nightly window) or ``+Nh`` from now (the worker)."""
    if value.startswith("+") and value.endswith("h"):
        return now + dt.timedelta(hours=float(value[1:-1]))
    hour, minute = (int(x) for x in value.split(":"))
    return now.replace(hour=hour, minute=minute, second=0, microsecond=0)


def main() -> None:
    p = argparse.ArgumentParser(description="Nightly VAHAN runner (Termux)")
    p.add_argument(
        "--until", default="06:00", help="HH:MM local, or +Nh (N hours from now) - stop by then"
    )
    p.add_argument("--shared", default="/sdcard/Download/vahan", help="shared-storage folder")
    p.add_argument("--plan", action="store_true", help="print the plan and progress, run nothing")
    args = p.parse_args()

    shared = Path(args.shared)
    campaigns_root = shared / "campaigns"
    now = dt.datetime.now()
    deadline = parse_until(args.until, now)
    night = Night(shared, deadline)
    reporter = StatusReporter(night)
    refs = load_refs()

    existing = load_campaigns(campaigns_root)
    campaign = plan_campaign(now.date(), existing)
    if args.plan:
        if campaign is None:
            print("nothing to do: this month's campaign is complete.")
            return
        done, total, per_job = progress(campaign, campaigns_root / campaign.id, refs)
        print(f"campaign {campaign.id} ({campaign.kind}), snapshot {campaign.snapshot_date}")
        for job in campaign.jobs:
            print(f"  {job.mode:16} {','.join(job.years):20} missing {per_job[job.out]}")
        print(f"progress {done}/{total}")
        return

    with single_instance(Path.home() / ".vahan-runner.lock") as alone:
        if not alone:
            print("another runner is active - exiting.")
            return
        if night.seconds_left() < 15 * 60:
            night.log(f"outside the window (until {args.until}) - nothing started")
            return
        if campaign is None:
            night.log("nothing to do this month")
            reporter.send("idle")
            return
        directory = campaigns_root / campaign.id
        if not (directory / "campaign.json").exists():
            save(campaign, campaigns_root)
            night.log(f"new campaign {campaign.id} ({campaign.kind})")
        sync_bundle(shared)
        termux("termux-wake-lock")
        started = dt.datetime.now()
        before, total, _ = progress(campaign, directory, refs)
        night.log(f"campaign {campaign.id}: {before}/{total} done - starting")
        reporter.send("started", campaign, before, total, night_started_at=started)
        stop_reports = threading.Event()
        threading.Thread(
            target=report_progress_until,
            args=(stop_reports, reporter, campaign, directory, refs, started),
            daemon=True,
        ).start()
        reason = "no network"
        try:
            kill_strays()
            if night.wait_for_network():
                reason = advance(campaign, directory, night, refs)
        except Exception as exc:  # noqa: BLE001 - always record the night
            reason = f"error: {type(exc).__name__}: {exc}"
            night.log(reason)
        finally:
            stop_reports.set()
            kill_strays()
            after, total, per_job = progress(campaign, directory, refs)
            campaign.nights.append(
                {
                    "date": started.date().isoformat(),
                    "started": started.isoformat(timespec="seconds"),
                    "ended": dt.datetime.now().isoformat(timespec="seconds"),
                    "stopped_because": reason,
                    "done_before": before,
                    "done_after": after,
                    "total": total,
                }
            )
            if after == total:
                campaign.status = "complete"
                campaign.completed_at = dt.datetime.now().isoformat(timespec="seconds")
            save(campaign, campaigns_root)
            report(night, campaign, before, after, total, per_job, reason)
            reporter.send(
                "ended",
                campaign,
                after,
                total,
                per_job,
                done_before=before,
                stopped_because=reason[:160],
                night_started_at=started,
            )
            # No termux-wake-unlock: the lock taken at install is what keeps
            # Termux (and crond with it) from being killed as an empty process.


def report(
    night: Night,
    campaign: Campaign,
    before: int,
    after: int,
    total: int,
    per_job: dict[str, int],
    reason: str,
) -> None:
    rate = after - before
    left = total - after
    nights_left = "?" if rate <= 0 else str(-(-left // rate))
    if campaign.status == "complete":
        title = "VAHAN: campaign complete"
        content = f"{campaign.id}: all {total} reads done. Plug into the laptop to load Neon."
    elif reason == "no network":
        title = "VAHAN: night skipped - no network"
        content = f"{campaign.id}: {after}/{total}. Waiting for Wi-Fi - resumes when it is back."
    else:
        title = f"VAHAN: {after}/{total} done"
        content = f"{campaign.id}: +{rate} tonight, ~{nights_left} nights left ({reason})."
    night.log(f"{title} - {content}")
    lines = [
        f"updated {dt.datetime.now():%Y-%m-%d %H:%M}",
        f"campaign {campaign.id} ({campaign.kind}) - {campaign.status}",
        f"progress {after}/{total}  (+{rate} last night, stopped: {reason})",
        *(f"  missing {n:4}  {name}" for name, n in per_job.items()),
    ]
    (night.shared / "status.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    notify(title, content)


if __name__ == "__main__":
    main()
