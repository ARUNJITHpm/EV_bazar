"""Pull finished VAHAN campaigns off the phone and load them into the database.

    uv run python -m scripts.vahan_from_phone            # pull + check, write nothing
    uv run python -m scripts.vahan_from_phone --write    # ingest complete campaigns

The phone (``scripts.vahan_phone_runner``) scrapes; this laptop only reads the
CSVs it produced - it never opens the VAHAN website (AGENTS.md). A campaign is
ingested only when the phone has marked it complete AND the completeness gate
in ``scripts.ingest_vahan`` agrees, and only once: a local ``INGESTED`` file
records it. Partial campaigns are never written, so Neon's transfer allowance
is spent once per finished campaign, not every night.

Without ``--write`` nothing touches the database - not even a dry-run ingest,
which would still read from Neon.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

from scripts.vahan_phone_runner import Campaign, job_missing, load_refs

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / "data" / "vahan" / "phone"
PHONE = "/sdcard/Download/vahan/campaigns"
ADB_CANDIDATES = (
    r"C:\Users\arunj\OneDrive\Desktop\root_mobile\platform-tools\adb.exe",
    r"D:\Android\Sdk\platform-tools\adb.exe",
)


def find_adb() -> str:
    for candidate in (os.getenv("VAHAN_ADB"), shutil.which("adb"), *ADB_CANDIDATES):
        if candidate and Path(candidate).exists():
            return candidate
        if candidate and shutil.which(candidate):
            return candidate
    raise SystemExit("adb not found - set VAHAN_ADB to adb.exe")


def pull(adb: str) -> None:
    LOCAL.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(  # noqa: S603 - fixed argv
        [adb, "pull", PHONE, str(LOCAL.parent)],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise SystemExit(f"adb pull failed - is the phone connected?\n{result.stderr.strip()}")
    pulled = LOCAL.parent / "campaigns"
    if pulled.is_dir():  # adb names the folder after its source
        shutil.copytree(pulled, LOCAL, dirs_exist_ok=True)
        shutil.rmtree(pulled)


#: An office's total for months already read may grow a little as late papers
#: arrive. More than this is a bad read: on 2026-12-21 one office came back
#: with about 25 times its earlier count, most likely every fuel and not EVs.
MAX_CHANGE = 2.0
#: Below this many EVs, a small office can double honestly.
MIN_CHANGE = 200

OfficeMonths = dict[tuple[str, str], dict[tuple[str, str], int]]


def read_offices(path: Path) -> OfficeMonths:
    """(state, office) -> {(month, label): EVs} for a month-wise CSV; {} for others."""
    out: OfficeMonths = {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if "month" not in (reader.fieldnames or []):
            return {}
        for r in reader:
            office = out.setdefault((r["state_code"], r["rto"]), {})
            office[(r["month"], r["label"])] = int(r["count"])
    return out


def doubtful_offices(new: OfficeMonths, old: OfficeMonths, before: str) -> list[str]:
    """Offices whose count for the same finished months moved too far to be real."""
    found = []
    for key, counts in sorted(new.items()):
        earlier = old.get(key)
        if earlier is None:
            continue
        shared = {m for m, _ in counts} & {m for m, _ in earlier}
        shared = {m for m in shared if m < before}
        now = sum(n for (m, _), n in counts.items() if m in shared)
        then = sum(n for (m, _), n in earlier.items() if m in shared)
        low, high = sorted((now, then))
        if high - low >= MIN_CHANGE and high > MAX_CHANGE * low:
            found.append(f"{key[0]} {key[1]}: {then:,} before, {now:,} now")
    return found


def twin_offices(offices: OfficeMonths) -> list[str]:
    """Offices with the very same table, which would be counted twice."""
    seen: dict[tuple[object, ...], str] = {}
    found = []
    for (state, office), counts in sorted(offices.items()):
        if sum(counts.values()) < MIN_CHANGE:
            continue
        table = (state, *sorted(counts.items()))
        if table in seen:
            found.append(f"{state} {seen[table]} = {office}")
        seen[table] = office
    return found


def check_against_earlier(campaign: Campaign, directory: Path) -> list[str]:
    """Compare each month-wise file with the campaigns read before it."""
    problems = []
    for job in campaign.jobs:
        new = read_offices(directory / job.out)
        for twin in twin_offices(new):
            print(f"  WARNING, same numbers under two offices: {twin}")
        for path in sorted(LOCAL.glob("*/campaign.json")):
            other = Campaign.from_json(path.read_text(encoding="utf-8"))
            if other.status != "complete" or other.snapshot_date >= campaign.snapshot_date:
                continue
            before = min(other.snapshot_date, campaign.snapshot_date)[:7]
            for earlier in other.jobs:
                if earlier.mode == job.mode:
                    old = read_offices(path.parent / earlier.out)
                    problems += doubtful_offices(new, old, before)
    return problems


def ingest(
    campaign: Campaign, directory: Path, *, write: bool, accept_changes: bool = False
) -> bool:
    refs = load_refs()
    for job in campaign.jobs:
        missing = job_missing(job, directory, refs, campaign.states)
        if missing:
            print(f"  {job.out}: INCOMPLETE ({len(missing)} missing) - not ingesting")
            return False
    problems = check_against_earlier(campaign, directory)
    if problems:
        print("  these offices changed too much to be real:")
        for problem in problems:
            print(f"    {problem}")
        if not accept_changes:
            print("  not ingesting. Read them again, or pass --accept-changes if they are right.")
            return False
    if not write:
        print("  complete - would ingest (run with --write)")
        return False
    for job in campaign.jobs:
        command = [
            sys.executable,
            "-m",
            "scripts.ingest_vahan",
            "--csv",
            str(directory / job.out),
            "--snapshot-date",
            campaign.snapshot_date,
            "--expect-states",
            ",".join(campaign.states),
            "--expect-years",
            ",".join(job.years),
            "--write",
        ]
        print(f"  ingesting {job.out}")
        if subprocess.run(command, cwd=ROOT, check=False).returncode != 0:  # noqa: S603
            print(f"  {job.out}: ingest FAILED - campaign left un-ingested; safe to rerun")
            return False
    return True


def main() -> None:
    p = argparse.ArgumentParser(description="Load finished phone VAHAN campaigns into the DB")
    p.add_argument("--write", action="store_true", help="ingest complete campaigns")
    p.add_argument("--no-pull", action="store_true", help="use what is already in data/vahan/phone")
    p.add_argument(
        "--accept-changes",
        action="store_true",
        help="load even though an office's past months changed a lot",
    )
    args = p.parse_args()

    if not args.no_pull:
        pull(find_adb())
    found = sorted(LOCAL.glob("*/campaign.json"))
    if not found:
        print("no campaigns found.")
        return
    for path in found:
        campaign = Campaign.from_json(path.read_text(encoding="utf-8"))
        directory = path.parent
        marker = directory / "INGESTED"
        nights = len(campaign.nights)
        print(f"{campaign.id} ({campaign.kind}) - {campaign.status}, {nights} night(s)")
        if marker.exists():
            print(f"  already ingested: {marker.read_text(encoding='utf-8').splitlines()[0]}")
            continue
        if campaign.status != "complete":
            print("  still running on the phone - not ingesting")
            continue
        if ingest(campaign, directory, write=args.write, accept_changes=args.accept_changes):
            shas = [
                f"{job.out} {hashlib.sha256((directory / job.out).read_bytes()).hexdigest()}"
                for job in campaign.jobs
            ]
            stamp = dt.datetime.now().isoformat(timespec="seconds")
            marker.write_text(f"ingested {stamp}\n" + "\n".join(shas) + "\n", encoding="utf-8")
            print("  ingested.")


if __name__ == "__main__":
    main()
