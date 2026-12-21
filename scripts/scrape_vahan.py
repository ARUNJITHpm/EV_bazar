"""Fresh VAHAN scraper - PART 4.1. Drive the dashboard, write a long CSV.

    uv run python -m scripts.scrape_vahan --dry-run --limit 2
    uv run python -m scripts.scrape_vahan --state kerala --years 2023,2024,2025
    uv run python -m scripts.scrape_vahan            # KL+TN, 3 years + cumulative

The government dashboard (vahan.parivahan.gov.in) is a PrimeFaces/JSF app with
no API: every figure is behind a chain of AJAX dropdowns (Y-Axis, X-Axis, Year
Type, Year, State, RTO) and a Refresh. The dropdown-driving below is adapted
from a proven scraper; what is NEW here, and the reason for a fresh fetcher, is
what it KEEPS and WHEN:

  * every vehicle-category column, not a hand-picked five - so buses and heavy
    goods (the fleet/commercial share PLAN 4.1 asks for, and the biggest
    charging anchors) are no longer thrown away;
  * one pass PER CALENDAR YEAR, not a single "Till Today" cumulative - because
    the plan weights the growth rate above the absolute count, and a growth rate
    needs more than one year to exist.

``--monthly vehicle_category`` (per RTO) or ``--monthly maker`` (per state) reads
the dashboard's "Month Wise" X-axis instead: registrations IN each month, with
the EV fuels ticked in the side panel. It writes a different CSV
(``app.domain.vahan.monthly.CSV_FIELDS``) that ingests into its own table. The
side-panel steps were written from the dashboard's served markup (2026-10-03),
not yet from a live run - run ``--dry-run --limit 1`` once before a full pass.

Output is a LONG CSV (one row per state, RTO, period, fuel, vehicle class,
count) at ``data/vahan/scrape_<date>.csv`` - the exact shape ``scripts.ingest_
vahan`` reads back. The scrape and the database write are deliberately two
steps: the CSV is the vintaged artifact, and its sha256 becomes each row's
provenance.

Needs a browser. Install the extra once:  uv sync --extra scrape
The scrape is long (hundreds of RTO x year reads); it saves after every RTO and
``--resume`` skips pairs already in the output file, so a crash costs minutes.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import datetime as dt
import os
import random
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from app.domain.vahan.monthly import (
    ALL_RTOS,
    BREAKDOWNS,
    NO_ROWS,
    MonthlyCount,
    csv_row,
    journal_rto,
    month_number,
    parse_month_table,
)
from app.domain.vahan.monthly import (
    CSV_FIELDS as MONTHLY_CSV_FIELDS,
)
from app.domain.vahan.parse import EV_FUELS, RtoClassCount, normalise_class

URL = "https://vahan.parivahan.gov.in/vahan4dashboard/vahan/view/reportview.xhtml"

DATA_DIR = Path(__file__).resolve().parents[1] / "data" / "vahan"
SEED = DATA_DIR / "rto_reference.csv"

STATE_NAMES = {"KL": "Kerala", "TN": "Tamil Nadu"}

#: Consecutive empty RTOs after which the dashboard is presumed blocked or down.
EMPTY_STREAK_LIMIT = 3
#: Exit status when that happens, so the phone runner can tell it from a crash.
EXIT_EMPTY_STREAK = 3


# --------------------------------------------------------------------------- IO


def load_refs(states: list[str]) -> list[dict[str, str]]:
    """The RTO seed rows for the requested two-letter state codes."""
    if not SEED.exists():
        raise SystemExit(f"missing {SEED} - build it first (see FINDINGS.md PART 4.1).")
    with SEED.open(newline="", encoding="utf-8") as fh:
        rows = [r for r in csv.DictReader(fh) if r["state_code"] in states]
    if not rows:
        raise SystemExit(f"no RTOs in the seed for states {states}.")
    return rows


#: (rto, year) - the unit of resume and of commit.
Key = tuple[str, str]


def yearly_key(row: dict[str, str]) -> Key:
    return (row["rto"], row["period"])


def monthly_key(row: dict[str, str]) -> Key:
    return (journal_rto(row["state_code"], row["rto"]), row["month"][:4])


class JournaledCsv:
    """An append-only scrape CSV whose unit of commit is one (rto, year) block.

    The phone runner can be stopped at any instant - the 06:00 cut-off, the
    owner closing Termux, Android reclaiming memory, the battery. A plain
    append could then leave half an RTO's rows in the file, and resume (which
    skips any (rto, year) it sees) would treat that half as done forever.

    So each block is written and fsync'd, and only THEN is its key appended to
    a ``<csv>.done`` journal (also fsync'd). The journal, not the CSV, is what
    counts as done. On reopen, rows whose key is not journaled - the block that
    was being written when the process died - are dropped, and the CSV is
    rewritten atomically. A CSV from before the journal existed is trusted
    except its last block, which is the only one a kill could have cut short.
    """

    def __init__(self, path: Path, header: tuple[str, ...], key_of: Any, *, resume: bool) -> None:
        self.path = path
        self.journal = path.with_name(path.name + ".done")
        self.header = header
        self.key_of = key_of
        path.parent.mkdir(parents=True, exist_ok=True)
        if not resume or not path.exists():
            self.done: set[Key] = set()
            self._rewrite([])
            self._write_journal(set())
        else:
            self.done = self._recover()
        self.fh = path.open("a", newline="", encoding="utf-8")
        self.journal_fh = self.journal.open("a", encoding="utf-8")

    # ------------------------------------------------------------- recovery

    def _read_rows(self) -> list[dict[str, str]]:
        text = self.path.read_text(encoding="utf-8")
        if not text.endswith("\n"):  # a kill mid-line: the tail is garbage
            text = text[: text.rfind("\n") + 1]
        return list(csv.DictReader(text.splitlines()))

    def _read_journal(self) -> set[Key] | None:
        if not self.journal.exists():
            return None
        text = self.journal.read_text(encoding="utf-8")
        if not text.endswith("\n"):
            text = text[: text.rfind("\n") + 1]
        out: set[Key] = set()
        for line in text.splitlines():
            rto, sep, year = line.partition("\t")
            if sep:
                out.add((rto, year))
        return out

    def _recover(self) -> set[Key]:
        rows = self._read_rows()
        journaled = self._read_journal()
        if journaled is None:  # pre-journal file: distrust only the last block
            keys = [self.key_of(r) for r in rows]
            journaled = set(keys) - ({keys[-1]} if keys else set())
        # A journal written before journal_rto() keyed every state-wide read
        # as a bare "ALL": it stands for whichever states have rows that year.
        # A state with no rows (Tamil Nadu, 2026-12) is then left to scrape.
        legacy = {year for rto, year in journaled if rto == ALL_RTOS}
        if legacy:
            journaled = {k for k in journaled if k[0] != ALL_RTOS} | {
                self.key_of(r)
                for r in rows
                if r.get("rto") == ALL_RTOS and self.key_of(r)[1] in legacy
            }
        kept = [r for r in rows if self.key_of(r) in journaled]
        if len(kept) != len(rows):
            print(f"resume: dropped {len(rows) - len(kept)} rows of an interrupted RTO")
        self._rewrite(kept)
        done = {self.key_of(r) for r in kept}  # every block has >= 1 row (markers too)
        self._write_journal(done)
        return done

    def _rewrite(self, rows: list[dict[str, str]]) -> None:
        tmp = self.path.with_name(self.path.name + ".tmp")
        with tmp.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(self.header)
            for r in rows:
                writer.writerow([r[c] for c in self.header])
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.path)

    def _write_journal(self, keys: set[Key]) -> None:
        tmp = self.journal.with_name(self.journal.name + ".tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            for rto, year in sorted(keys):
                fh.write(f"{rto}\t{year}\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.journal)

    # --------------------------------------------------------------- commit

    def commit(self, blocks: list[tuple[Key, list[tuple[Any, ...]]]]) -> None:
        """Write whole blocks, make them durable, then journal their keys."""
        writer = csv.writer(self.fh)
        for _key, rows in blocks:
            for row in rows:
                writer.writerow(row)
        self.fh.flush()
        os.fsync(self.fh.fileno())
        for key, _rows in blocks:
            self.journal_fh.write(f"{key[0]}\t{key[1]}\n")
            self.done.add(key)
        self.journal_fh.flush()
        os.fsync(self.journal_fh.fileno())

    def close(self) -> None:
        for fh in (self.fh, self.journal_fh):
            with contextlib.suppress(Exception):
                fh.close()


YEARLY_CSV_FIELDS = ("state_code", "rto", "period", "fuel", "vehicle_class", "count")


def already_done(out_path: Path) -> set[tuple[str, str]]:
    """(rto, period) pairs already in a partial output file, for --resume."""
    done: set[tuple[str, str]] = set()
    if out_path.exists():
        with out_path.open(newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                done.add((r["rto"], r["period"]))
    return done


# --------------------------------------------------- selenium / primefaces glue


def _chrome_major_version() -> int | None:
    """Installed Chrome's major version (Windows registry), or None.

    undetected-chromedriver downloads the newest driver by default; when the
    installed Chrome is one release behind, the session refuses to start
    ("only supports Chrome version N"). Pinning version_main to the browser
    actually present keeps the two in step. None falls back to uc's default.
    """
    if sys.platform != "win32":
        return None
    import winreg  # noqa: PLC0415 - windows only

    try:
        key_path = r"Software\Google\Chrome\BLBeacon"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            version, _ = winreg.QueryValueEx(key, "version")
        return int(str(version).split(".")[0])
    except OSError:
        return None


def _start_plain_driver() -> tuple[Any, Any]:
    """Stock selenium + a system chromedriver (Termux on Android: tur-repo chromium).

    undetected-chromedriver patches a downloaded driver binary and has no
    Android/arm64 build, so the phone runner uses the chromedriver that ships
    with Termux's chromium package instead. Always headless.
    """
    from selenium import webdriver  # noqa: PLC0415
    from selenium.webdriver.chrome.service import Service  # noqa: PLC0415
    from selenium.webdriver.support.ui import WebDriverWait  # noqa: PLC0415

    socket.setdefaulttimeout(180)
    options = webdriver.ChromeOptions()
    options.page_load_strategy = "eager"
    for arg in (
        "--headless=new",
        "--no-sandbox",
        "--disable-dev-shm-usage",
        "--disable-gpu",
        "--window-size=1440,1000",
        "--disable-blink-features=AutomationControlled",
        # Fixed desktop UA: the dashboard refuses "HeadlessChrome" (2026-10-03)
        # and serves a different layout to an Android UA.
        "--user-agent="
        + os.getenv(
            "VAHAN_USER_AGENT",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
            " (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        ),
    ):
        options.add_argument(arg)
    # selenium >= 4.52 rejects a bare name as executable_path (it no longer
    # resolves via PATH), so resolve both binaries to absolute paths. Termux's
    # chromium ships as "chromium-browser"/"chromedriver" on PATH.
    binary = (
        os.getenv("VAHAN_CHROME_BINARY")
        or shutil.which("chromium-browser")
        or shutil.which("chromium")
        or shutil.which("chrome")
    )
    if binary:
        options.binary_location = binary
    driver_path = os.getenv("VAHAN_CHROMEDRIVER") or shutil.which("chromedriver") or "chromedriver"
    service = Service(executable_path=driver_path)
    driver = webdriver.Chrome(options=options, service=service)
    wait = WebDriverWait(driver, 30)
    driver.set_page_load_timeout(90)
    # A phone on mobile data drops the odd first load ("Timed out receiving
    # message from renderer", 2026-11-11); retry before failing the run.
    for attempt in range(1, 4):
        try:
            driver.get(URL)
            break
        except Exception:
            if attempt == 3:
                driver.quit()
                raise
            print(f"page load failed (attempt {attempt}/3); retrying", flush=True)
            time.sleep(10)
    print("browser started (plain selenium)", flush=True)
    return driver, wait


def start_driver() -> tuple[Any, Any]:
    if os.getenv("VAHAN_DRIVER", "").lower() == "selenium":
        return _start_plain_driver()
    try:
        import undetected_chromedriver as uc  # noqa: PLC0415 - optional, lazy on purpose
        from selenium.webdriver.support.ui import WebDriverWait  # noqa: PLC0415
    except ImportError as exc:  # pragma: no cover - environment guard
        raise SystemExit(
            "browser deps missing. Install them with:  uv sync --extra scrape"
        ) from exc

    # If Chrome dies mid-run, selenium's HTTP calls to the dead driver would
    # otherwise block forever - the run hangs instead of failing. A socket
    # default turns that into an exception the retry logic can act on.
    socket.setdefaulttimeout(180)

    options = uc.ChromeOptions()
    # Third-party dashboard assets may never finish loading on a server.
    options.page_load_strategy = "eager"
    headless = os.getenv("VAHAN_HEADLESS", "false").lower() == "true"
    if headless:
        options.add_argument("--headless=new")
        options.add_argument("--window-size=1440,1000")
        options.add_argument("--disable-dev-shm-usage")
    else:
        options.add_argument("--start-maximized")
    options.add_argument("--disable-blink-features=AutomationControlled")
    binary = os.getenv("VAHAN_CHROME_BINARY")
    major = _chrome_major_version()
    if headless and sys.platform != "win32" and not binary:
        # Reuse the report renderer's pinned Playwright Chromium installation.
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            binary = playwright.chromium.executable_path
    if binary:
        version = subprocess.run(
            [binary, "--version"], capture_output=True, text=True, timeout=15, check=True
        ).stdout
        match = re.search(r"(\d+)\.", version)
        if not match:
            raise RuntimeError("could not identify installed Chromium version")
        major = int(match.group(1))
    driver = uc.Chrome(options=options, version_main=major, browser_executable_path=binary)
    wait = WebDriverWait(driver, 30)
    driver.set_page_load_timeout(60)
    try:
        if headless:
            # The dashboard answers "Access Forbidden" to a user agent that says
            # HeadlessChrome (seen 2026-10-03; plain curl gets the page). Present
            # the same browser without the word, before the first request.
            agent = driver.execute_script("return navigator.userAgent")
            driver.execute_cdp_cmd(
                "Network.setUserAgentOverride",
                {"userAgent": agent.replace("HeadlessChrome", "Chrome")},
            )
        driver.get(URL)
    except Exception:
        # Startup happens before scrape() enters its cleanup block.
        driver.quit()
        raise
    print("browser started", flush=True)
    return driver, wait


def wait_pf_ajax_idle(driver: Any, timeout: int = 60) -> None:
    from selenium.webdriver.support.ui import WebDriverWait  # noqa: PLC0415

    # A timeout here just means "carry on and check the table anyway".
    with contextlib.suppress(Exception):
        WebDriverWait(driver, timeout).until(
            lambda d: d.execute_script(
                "return (window.PrimeFaces && PrimeFaces.ajax && PrimeFaces.ajax.Queue)"
                " ? PrimeFaces.ajax.Queue.isEmpty() : true;"
            )
        )


def label_id(driver: Any, field: str) -> str | None:
    from selenium.webdriver.common.by import By  # noqa: PLC0415

    fallbacks = {
        "Y-Axis": "yaxisVar_label",
        "X-Axis": "xaxisVar_label",
        "Year Type": "selectedYearType_label",
        "Year": "selectedYear_label",
        "State": "j_idt37_label",
        "RTO": "selectedRto_label",
    }
    if field in fallbacks:
        try:
            driver.find_element(By.ID, fallbacks[field])
            return fallbacks[field]
        except Exception:  # noqa: BLE001 - fall through to the generic search
            pass
    try:
        xpath = f"//label[normalize-space(text())='{field}:']/following::select[1]"
        el = driver.find_element(By.XPATH, xpath)
        return str(el.get_attribute("id")).replace("_input", "_label")
    except Exception:  # noqa: BLE001
        return fallbacks.get(field)


def pick(driver: Any, wait: Any, lid: str | None, option: str) -> None:
    """Open a PrimeFaces dropdown and click an option by its label."""
    from selenium.common.exceptions import TimeoutException  # noqa: PLC0415
    from selenium.webdriver.common.by import By  # noqa: PLC0415
    from selenium.webdriver.support import expected_conditions as ec  # noqa: PLC0415

    if not lid:
        raise ValueError(f"no label id (selecting {option!r})")
    panel = lid.replace("_label", "_panel")
    dropdown = wait.until(ec.element_to_be_clickable((By.ID, lid)))
    driver.execute_script("arguments[0].click();", dropdown)
    try:
        wait.until(ec.visibility_of_element_located((By.ID, panel)))
    except TimeoutException:
        # A lingering open panel or in-flight AJAX swallows the first click
        # now and then; close whatever is open and try once more.
        from selenium.webdriver.common.keys import Keys  # noqa: PLC0415

        driver.find_element(By.TAG_NAME, "body").send_keys(Keys.ESCAPE)
        time.sleep(0.6)
        driver.execute_script("arguments[0].click();", dropdown)
        wait.until(ec.visibility_of_element_located((By.ID, panel)))
    time.sleep(random.uniform(0.4, 0.9))
    try:
        xp = f"//div[@id='{panel}']//li[@data-label=\"{option}\"]"
        el = wait.until(ec.element_to_be_clickable((By.XPATH, xp)))
    except Exception:  # noqa: BLE001 - fall back to a contains() match
        xp = f"//div[@id='{panel}']//li[contains(normalize-space(.), \"{option}\")]"
        el = wait.until(ec.element_to_be_clickable((By.XPATH, xp)))
    driver.execute_script("arguments[0].click();", el)
    wait_pf_ajax_idle(driver)
    time.sleep(random.uniform(0.4, 1.0))


#: Reads that fail every attempt, in a row, before the run gives up: one RTO
#: the dashboard won't serve is skipped, but a run of them means it is down.
FAIL_STREAK_LIMIT = 3

_RTO_LABELS_JS = """
return Array.from(document.querySelectorAll('#' + arguments[0] + ' li'))
  .map(li => li.getAttribute('data-label') || li.textContent.trim());
"""


def resolve_rto_label(driver: Any, lid: str | None, rto: str) -> str | None:
    """The dashboard's own label for a seed RTO: by name, else by its code.

    VAHAN can spell an office differently from the seed (seen 2026-12-19: seed
    ``LALKUDI UO - TN631``, dashboard ``LALGUDI UO - TN631( 28-JUN-2018 )``).
    Matching by name then timed out on every run and stalled the whole
    campaign behind that one office. The code after " - " is stable, so it
    decides. Returns None when the office is genuinely not in the list, and
    the seed name unchanged when the list can't be read (old behaviour).
    """
    if not lid:
        return rto
    try:
        labels = driver.execute_script(_RTO_LABELS_JS, lid.replace("_label", "_panel")) or []
    except Exception:  # noqa: BLE001 - fall back to the name match in pick()
        return rto
    labels = [str(x).strip() for x in labels if str(x).strip()]
    if not labels:
        return rto
    for label in labels:
        if label.startswith(rto):
            return label
    code = rto.rsplit(" - ", 1)[-1].strip()
    if code and code != rto:
        pattern = re.compile(rf"-\s*{re.escape(code)}\s*(\(|$)")
        hits = [label for label in labels if pattern.search(label)]
        if len(hits) == 1:
            print(f"  note: VAHAN lists {rto!r} as {hits[0]!r}", flush=True)
            return hits[0]
    return None


def rto_shown_ok(shown: str, label: str) -> bool:
    """Does the RTO dropdown now show the option we picked?

    Whitespace is compared collapsed: the seed and the option's data-label can
    hold a double space ("ODDANCHATRAM  UO - TN595") that the rendered dropdown
    text shows as one. Comparing raw stalled the campaign 2026-12-19..21.
    """

    def norm(text: str) -> str:
        return " ".join(text.split())

    return not shown or norm(shown).startswith(norm(label.split("(")[0]))


def apply_base_filters(driver: Any, wait: Any, year: str) -> None:
    """Set the four global filters: Fuel x Vehicle Category, one calendar year."""
    pick(driver, wait, label_id(driver, "Y-Axis"), "Fuel")
    pick(driver, wait, label_id(driver, "X-Axis"), "Vehicle Category")
    pick(driver, wait, label_id(driver, "Year Type"), "Calendar Year")
    pick(driver, wait, label_id(driver, "Year"), year)


#: Pull every PrimeFaces datatable off the page as (class header row, body
#: rows), via textContent. Selenium's ``.text`` is empty for anything scrolled
#: out of view, and the scrollable table renders its real header in a cloned
#: sibling <table> - so per-cell ``.text`` against ``//thead/tr/th`` reads a
#: soup of clones and blanks. The wrapper div owns both clones; textContent
#: does not care about visibility; and the class row is the only header row
#: with every cell non-empty and none of the fixed labels.
_TABLES_JS = """
const out = [];
const FIXED = new Set(['S NO', 'FUEL', 'VEHICLE CATEGORY', 'TOTAL']);
for (const tb of document.querySelectorAll("tbody[id*='_data']")) {
  const wrapper = tb.closest('div.ui-datatable');
  if (!wrapper) continue;
  const headRows = Array.from(wrapper.querySelectorAll('thead tr'))
    .map(tr => Array.from(tr.children).map(th => th.textContent.trim()));
  const hasFuel = headRows.some(r => r.some(c => c.toUpperCase() === 'FUEL'));
  const classes = headRows.find(r =>
    r.length > 1 && r.every(c => c) &&
    !r.some(c => FIXED.has(c.toUpperCase())));
  if (!hasFuel || !classes) continue;
  const rows = Array.from(tb.querySelectorAll(':scope > tr')).map(tr =>
    Array.from(tr.children).map(td => td.textContent.trim()));
  if (rows.length) out.push({classes: classes, rows: rows});
}
return out;
"""


def _wait_table_changed(driver: Any, before: Any, timeout: float, js: str = "") -> bool:
    """Poll until a table is rendered and differs from ``before``; False on timeout.

    ``js`` reads the tables (default ``_TABLES_JS``, the yearly fuel table).
    """
    js = js or _TABLES_JS
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with contextlib.suppress(Exception):
            now = driver.execute_script(js)
            if now and now != before:
                time.sleep(0.5)  # let the rest of the DOM swap settle
                return True
        time.sleep(0.5)
    return False


def extract_long_rows(driver: Any, state_code: str, rto: str, period: str) -> list[RtoClassCount]:
    """The rendered table -> long rows: every EV fuel x every class column.

    Body rows come as [S No, Fuel, <one count per class column>, TOTAL]; the
    class names arrive positionally from the table's own header, so the TOTAL
    at the end is kept under its own name and never mistaken for a class.
    """
    from selenium.webdriver.common.by import By  # noqa: PLC0415
    from selenium.webdriver.support.ui import WebDriverWait  # noqa: PLC0415

    # Wait for the AJAX block-overlay to clear; if it never appeared, move on.
    with contextlib.suppress(Exception):
        WebDriverWait(driver, 5).until(
            lambda d: (
                not d.find_elements(By.CLASS_NAME, "ui-blockui")
                or not d.find_element(By.CLASS_NAME, "ui-blockui").is_displayed()
            )
        )

    out: list[RtoClassCount] = []
    for table in driver.execute_script(_TABLES_JS):
        classes = [normalise_class(c) for c in table["classes"]]
        for cells in table["rows"]:
            if len(cells) < len(classes) + 2:
                continue
            fuel = cells[1].strip()
            if fuel not in EV_FUELS:
                continue
            named = list(zip(classes, cells[2 : 2 + len(classes)], strict=True))
            if len(cells) > len(classes) + 2:  # trailing row-total column
                named.append(("TOTAL", cells[-1]))
            for vclass, raw in named:
                raw = raw.replace(",", "").strip()
                if not raw.lstrip("-").isdigit():
                    continue
                out.append(RtoClassCount(state_code, rto, period, fuel, vclass, int(raw)))
        if out:  # first table with EV rows is the fuel table; stop there
            break
    return out


# ------------------------------------------------------------------ month-wise


def apply_monthly_filters(driver: Any, wait: Any, year: str, breakdown: str) -> None:
    """Y-Axis = the breakdown, X-Axis = Month Wise, one calendar year."""
    pick(driver, wait, label_id(driver, "Y-Axis"), BREAKDOWNS[breakdown])
    pick(driver, wait, label_id(driver, "X-Axis"), "Month Wise")
    # Month Wise fixes Year Type to Calendar Year and disables the dropdown
    # (seen 2026-10-03); only pick it if the page left it on something else.
    year_type = driver.execute_script(
        "const s = document.getElementById('selectedYearType_input');"
        "return s ? s.options[s.selectedIndex].text.trim() : '';"
    )
    if year_type != "Calendar Year":
        pick(driver, wait, label_id(driver, "Year Type"), "Calendar Year")
    pick(driver, wait, label_id(driver, "Year"), year)


#: Tick exactly the EV fuels in the side panel and clear every other side-panel
#: filter. PrimeFaces submits the hidden inputs, so setting ``checked`` is what
#: the server reads; the box classes are only kept in step for a watching eye.
#: Returns the fuel labels left ticked, which the caller checks.
_SET_FUELS_JS = """
const want = new Set(arguments[0]);
const ticked = [];
for (const panel of ['fuel', 'VhCatg', 'norms', 'VhClass']) {
  const table = document.getElementById(panel);
  if (!table) continue;
  for (const input of table.querySelectorAll('input[type=checkbox]')) {
    const label = document.querySelector(`label[for='${CSS.escape(input.id)}']`);
    const name = label ? label.textContent.trim() : '';
    const on = panel === 'fuel' && want.has(name);
    input.checked = on;
    const box = input.closest('.ui-chkbox')?.querySelector('.ui-chkbox-box');
    if (box) {
      box.classList.toggle('ui-state-active', on);
      const icon = box.querySelector('.ui-chkbox-icon');
      icon?.classList.toggle('ui-icon-check', on);
      icon?.classList.toggle('ui-icon-blank', !on);
    }
    if (on) ticked.push(name);
  }
}
return ticked;
"""

#: Every datatable as (header rows, body rows), via textContent - see
#: ``_TABLES_JS`` for why not Selenium's ``.text``.
_ALL_TABLES_JS = """
const out = [];
for (const tb of document.querySelectorAll("tbody[id*='_data']")) {
  const wrapper = tb.closest('div.ui-datatable');
  if (!wrapper) continue;
  // Lay the (first) header out as a grid honouring rowspan/colspan, so each
  // grid row is full width: a TOTAL spanning two header rows must sit in the
  // last column of the month row too, or every month shifts by one.
  const thead = wrapper.querySelector('thead');
  const grid = [];
  if (thead) {
    Array.from(thead.querySelectorAll(':scope > tr')).forEach((tr, r) => {
      grid[r] = grid[r] || [];
      let c = 0;
      for (const th of tr.children) {
        while (grid[r][c] !== undefined) c++;
        const text = th.textContent.trim();
        for (let i = 0; i < (th.rowSpan || 1); i++) {
          grid[r + i] = grid[r + i] || [];
          for (let j = 0; j < (th.colSpan || 1); j++) grid[r + i][c + j] = text;
        }
        c += th.colSpan || 1;
      }
    });
  }
  const heads = grid.map(row => Array.from(row, cell => cell === undefined ? '' : cell));
  const rows = Array.from(tb.querySelectorAll(':scope > tr')).map(tr =>
    Array.from(tr.children).map(td => td.textContent.trim()));
  const next = wrapper.querySelector('.ui-paginator-next');
  const more = !!next && !next.classList.contains('ui-state-disabled');
  out.push({heads: heads, rows: rows, id: wrapper.id, more: more});
}
return out;
"""

#: Click the "next page" control of one datatable, by the wrapper's id.
_NEXT_PAGE_JS = """
const wrapper = document.getElementById(arguments[0]);
const next = wrapper && wrapper.querySelector('.ui-paginator-next');
if (!next || next.classList.contains('ui-state-disabled')) return false;
next.click();
return true;
"""

#: Upper bound on pages read from one table: a runaway paginator fails loudly.
MAX_PAGES = 60


def refresh_with_ev_fuels(driver: Any, wait: Any) -> None:
    """Main Refresh (re-renders the side panel), tick the EV fuels, side Refresh."""
    from selenium.webdriver.common.by import By  # noqa: PLC0415
    from selenium.webdriver.support import expected_conditions as ec  # noqa: PLC0415

    main = wait.until(ec.element_to_be_clickable((By.XPATH, "//button[contains(.,'Refresh')]")))
    driver.execute_script("arguments[0].click();", main)
    wait_pf_ajax_idle(driver)
    time.sleep(1.0)
    ticked = driver.execute_script(_SET_FUELS_JS, sorted(EV_FUELS))
    if set(ticked) != EV_FUELS:
        raise RuntimeError(f"EV fuel filter not applied: ticked {ticked!r}")
    side = driver.find_elements(
        By.XPATH, "//div[contains(@class,'ui-layout-unit-footer')]//button[contains(.,'Refresh')]"
    )
    if not side:
        raise RuntimeError("side-panel Refresh button not found")
    driver.execute_script("arguments[0].click();", side[0])
    wait_pf_ajax_idle(driver)
    time.sleep(1.2)


def extract_monthly(
    driver: Any, state_code: str, rto: str, year: str, breakdown: str
) -> list[MonthlyCount]:
    """The first rendered table with month columns -> counts, every page of it.

    The maker table is paginated 25 rows a page with no page-size choice (seen
    2026-10-03: Kerala 2025 had four pages), so reading only what is rendered
    would silently drop most makers. Pages are walked with the table's own
    "next" control until it is disabled.
    """

    def month_table() -> tuple[dict[str, Any], list[str]] | None:
        for table in driver.execute_script(_ALL_TABLES_JS):
            for head in table["heads"]:
                if any(month_number(cell) for cell in head):
                    return table, head
        return None

    found = month_table()
    if found is None:
        return []
    table, head = found
    rows: list[list[str]] = list(table["rows"])
    pages = 1
    while table.get("more"):
        if pages >= MAX_PAGES:
            raise RuntimeError(f"more than {MAX_PAGES} pages in the month table")
        previous = table["rows"]
        if not driver.execute_script(_NEXT_PAGE_JS, table["id"]):
            break
        wait_pf_ajax_idle(driver)
        time.sleep(0.8)
        found = month_table()
        if found is None or found[0]["rows"] == previous:
            raise RuntimeError(f"page {pages + 1} of the month table did not load")
        table = found[0]
        rows.extend(table["rows"])
        pages += 1
    return parse_month_table(
        head, rows, state_code=state_code, rto=rto, year=int(year), breakdown=breakdown
    )


def already_done_monthly(out_path: Path) -> set[tuple[str, str]]:
    """(rto, year) pairs already in a partial monthly output file."""
    done: set[tuple[str, str]] = set()
    if out_path.exists():
        with out_path.open(newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                done.add((r["rto"], r["month"][:4]))
    return done


def scrape_monthly(
    refs: list[dict[str, str]],
    years: list[str],
    *,
    breakdown: str,
    out_path: Path,
    dry_run: bool,
    resume: bool,
) -> int:
    """Month-wise counts: per RTO for categories, per state for makers."""
    from selenium.webdriver.common.by import By  # noqa: PLC0415

    if breakdown == "maker":
        # State-wide: one read per state and year, no RTO dropdown.
        targets = [
            {"state_code": code, "rto": ALL_RTOS}
            for code in dict.fromkeys(r["state_code"] for r in refs)
        ]
    else:
        targets = refs
    out = (
        None if dry_run else JournaledCsv(out_path, MONTHLY_CSV_FIELDS, monthly_key, resume=resume)
    )
    done = out.done if out is not None else set()

    driver, wait = start_driver()
    time.sleep(2)
    written = 0

    pending: list[MonthlyCount] = []
    # The four dropdowns are re-applied only when the year or state changes, or
    # after a failure - not before every RTO, which would double the run.
    ready: tuple[str, str] | None = None
    fail_streak = 0
    # An office that failed 3 attempts once this run will fail again for the
    # next year: skip it, and don't count it towards the "site is down" streak.
    # Otherwise, once every other office is done, the same two failing offices
    # sit back to back and trip the streak on every run (2026-12-19..21).
    failed_rtos: set[str] = set()

    try:
        for year in years:
            if not year.isdigit():
                raise SystemExit(f"monthly mode reads calendar years only, not {year!r}")
            print(f"\n===== YEAR {year} ({breakdown}, month-wise) =====")
            for t in targets:
                state_code, rto = t["state_code"], t["rto"]
                state_name = STATE_NAMES.get(state_code, state_code)
                key_rto = journal_rto(state_code, rto)
                if (key_rto, year) in done:
                    continue
                if key_rto in failed_rtos:
                    print(f"  SKIP {rto} [{year}]: failed earlier this run - left for next run")
                    continue
                if pause := os.getenv("VAHAN_POLITE_DELAY"):  # e.g. "2,5" seconds
                    lo, hi = (float(x) for x in pause.split(","))
                    time.sleep(random.uniform(lo, hi))
                rows: list[MonthlyCount] = []
                stale = False
                failed = False
                absent = False
                for attempt in range(1, 4):
                    try:
                        if ready != (year, state_name):
                            apply_monthly_filters(driver, wait, year, breakdown)
                            pick(driver, wait, label_id(driver, "State"), state_name)
                            ready = (year, state_name)
                        if rto != ALL_RTOS:
                            rto_lid = label_id(driver, "RTO")
                            label = resolve_rto_label(driver, rto_lid, rto)
                            if label is None:
                                print(f"  {rto} [{year}]: not in the dashboard's RTO list")
                                absent = True
                                break
                            pick(driver, wait, rto_lid, label)
                            shown = driver.find_element(By.ID, str(rto_lid)).text.strip()
                            if not rto_shown_ok(shown, label):
                                raise RuntimeError(f"RTO dropdown shows {shown!r}, not {label!r}")
                        before = driver.execute_script(_ALL_TABLES_JS)
                        refresh_with_ev_fuels(driver, wait)
                        # Same slow-device race as the yearly loop: never read
                        # the previous RTO's table under this RTO's name.
                        if not _wait_table_changed(driver, before, 30, _ALL_TABLES_JS):
                            if attempt < 3:
                                raise RuntimeError("table did not update after Refresh")
                            stale = True
                            break
                        rows = extract_monthly(driver, state_code, rto, year, breakdown)
                        break
                    except Exception as exc:  # noqa: BLE001 - retry, then restart
                        first = str(exc).splitlines()[0] if str(exc).strip() else ""
                        print(
                            f"  {rto} [{year}] attempt {attempt}/3: {type(exc).__name__}: {first}"
                        )
                        ready = None
                        if attempt == 3:
                            # One office the dashboard won't serve must not
                            # stall the campaign (it did, 2026-11-24..12-18);
                            # several in a row means the site itself is down.
                            fail_streak += 1
                            if fail_streak >= FAIL_STREAK_LIMIT:
                                raise
                            failed = True
                            break
                        time.sleep(2)
                        if attempt >= 2:
                            print("  restarting browser")
                            with contextlib.suppress(Exception):
                                driver.quit()
                            driver, wait = start_driver()
                            time.sleep(2)
                if failed:
                    failed_rtos.add(key_rto)
                    print(f"  SKIP {rto} [{year}]: failed 3 attempts - left for next run")
                    continue
                fail_streak = 0
                if stale:
                    print(f"  SKIP {rto} [{year}]: table never updated - left for next run")
                    continue
                if absent:
                    rows = []
                total = sum(x.count for x in rows)
                print(f"  {state_code} {rto} [{year}]: {len(rows)} rows, {total} EV registrations")
                if dry_run:
                    for x in rows[:6]:
                        print(f"      {x.month:%Y-%m} {x.label}={x.count}")
                elif out is not None:
                    if not rows:
                        # Held back like the yearly loop's markers: a blocked
                        # dashboard also reads as empty.
                        pending.append(
                            MonthlyCount(
                                state_code, rto, dt.date(int(year), 1, 1), breakdown, NO_ROWS, 0
                            )
                        )
                        if len(pending) >= EMPTY_STREAK_LIMIT:
                            print(
                                f"{EMPTY_STREAK_LIMIT} reads in a row came back empty - the"
                                " dashboard is probably blocking or down. Stopping without"
                                " marking them done; the next run retries them.",
                                flush=True,
                            )
                            raise SystemExit(EXIT_EMPTY_STREAK)
                        continue
                    blocks = [(monthly_count_key(m), [csv_row(m)]) for m in pending]
                    blocks.append(((key_rto, year), [csv_row(x) for x in rows]))
                    out.commit(blocks)
                    pending.clear()
                written += len(rows)
        if out is not None and pending:  # a clean finish: the empties were genuine
            out.commit([(monthly_count_key(m), [csv_row(m)]) for m in pending])
    finally:
        if out is not None:
            out.close()
        with contextlib.suppress(Exception):
            driver.quit()
    return written


def year_of(count: MonthlyCount) -> str:
    return str(count.month.year)


def monthly_count_key(count: MonthlyCount) -> Key:
    """The journal key of a count's block: same as ``monthly_key`` of its row."""
    return (journal_rto(count.state_code, count.rto), year_of(count))


# ------------------------------------------------------------------------ drive


def scrape(
    refs: list[dict[str, str]],
    years: list[str],
    *,
    out_path: Path,
    dry_run: bool,
    resume: bool,
) -> int:
    from selenium.webdriver.common.by import By  # noqa: PLC0415
    from selenium.webdriver.common.keys import Keys  # noqa: PLC0415
    from selenium.webdriver.support import expected_conditions as ec  # noqa: PLC0415

    out = None if dry_run else JournaledCsv(out_path, YEARLY_CSV_FIELDS, yearly_key, resume=resume)
    done = out.done if out is not None else set()

    driver, wait = start_driver()
    time.sleep(2)
    written = 0
    pending_markers: list[tuple[str, str, str, str, str, int]] = []

    try:
        by_state: dict[str, list[dict[str, str]]] = {}
        for r in refs:
            by_state.setdefault(r["state_code"], []).append(r)

        for year in years:
            print(f"\n===== YEAR {year} =====")
            # One flaky dropdown must not cost the whole run: reload the
            # dashboard and re-apply from scratch before giving up.
            for attempt in range(1, 4):
                try:
                    apply_base_filters(driver, wait, year)
                    break
                except Exception:  # noqa: BLE001 - selenium raises many shapes
                    if attempt == 3:
                        raise
                    print(f"  base filters failed (attempt {attempt}); reloading")
                    driver.get(URL)
                    time.sleep(3)
                    wait_pf_ajax_idle(driver)
            for state_code, state_refs in by_state.items():
                state_name = STATE_NAMES.get(state_code, state_code)
                print(f"--- {state_name} ({state_code}) ---")
                pick(driver, wait, label_id(driver, "State"), state_name)
                for r in state_refs:
                    rto = r["rto"]
                    if (rto, year) in done:
                        continue
                    if pause := os.getenv("VAHAN_POLITE_DELAY"):  # e.g. "2,5" seconds
                        lo, hi = (float(x) for x in pause.split(","))
                        time.sleep(random.uniform(lo, hi))
                    rows: list[RtoClassCount] = []
                    stale = False
                    for attempt in range(1, 4):
                        try:
                            rto_lid = label_id(driver, "RTO")
                            label = resolve_rto_label(driver, rto_lid, rto)
                            if label is None:
                                # Genuinely absent: falls through to the
                                # zero-row resume marker below.
                                print(f"  {rto} [{year}]: not in the dashboard's RTO list")
                                break
                            pick(driver, wait, rto_lid, label)
                            driver.find_element(By.TAG_NAME, "body").send_keys(Keys.ESCAPE)
                            shown = driver.find_element(By.ID, str(rto_lid)).text.strip()
                            # Label reads "ADOOR SRTO - KL26( 27-MAR-2019 )".
                            if not rto_shown_ok(shown, label):
                                raise RuntimeError(f"RTO dropdown shows {shown!r}, not {label!r}")
                            before = driver.execute_script(_TABLES_JS)
                            btn = wait.until(
                                ec.element_to_be_clickable(
                                    (By.XPATH, "//button[contains(.,'Refresh')]")
                                )
                            )
                            driver.execute_script("arguments[0].click();", btn)
                            wait_pf_ajax_idle(driver)
                            time.sleep(1.2)
                            # On a slow device the AJAX queue reads idle before the
                            # response lands, and the previous RTO's table gets read
                            # under this RTO's name (seen on the phone, 2026-11-11:
                            # Alappuzha == Adoor). Wait for the table to change.
                            # The first RTO has no "before", and a slow answer
                            # then reads as an empty table - so require the
                            # table to be present AND different.
                            if not _wait_table_changed(driver, before, 30):
                                if attempt < 3:
                                    raise RuntimeError("table did not update after Refresh")
                                stale = True
                                break
                            rows = extract_long_rows(driver, state_code, rto, year)
                            break
                        except Exception as exc:  # noqa: BLE001 - retry, then skip
                            first = str(exc).splitlines()[0] if str(exc).strip() else ""
                            print(
                                f"  {rto} [{year}] attempt {attempt}/3: "
                                f"{type(exc).__name__}: {first}"
                            )
                            time.sleep(2)
                            if attempt >= 2:
                                # Two failures in a row usually means the
                                # session itself is gone - only a fresh
                                # browser can still save this RTO. If even
                                # that fails, die loudly; --resume makes the
                                # restart cheap.
                                print("  restarting browser")
                                with contextlib.suppress(Exception):
                                    driver.quit()
                                driver, wait = start_driver()
                                time.sleep(2)
                                apply_base_filters(driver, wait, year)
                                pick(driver, wait, label_id(driver, "State"), state_name)
                    if not rows and (dbg := os.getenv("VAHAN_DEBUG_DIR")):
                        # What did the browser actually see? (screenshot + DOM)
                        stem = Path(dbg) / re.sub(r"\W+", "_", f"{rto}_{year}")
                        with contextlib.suppress(Exception):
                            driver.save_screenshot(f"{stem}.png")
                            Path(f"{stem}.html").write_text(driver.page_source, "utf-8")
                            print(f"  debug saved: {stem}.png/.html")
                    if stale:
                        # Never write another RTO's numbers under this name,
                        # and leave no resume marker: the next run retries it.
                        print(f"  SKIP {rto} [{year}]: table never updated - left for next run")
                        continue
                    ev_total = sum(x.count for x in rows if x.vehicle_class == "TOTAL")
                    print(f"  {rto} [{year}]: {len(rows)} rows, {ev_total} EV total")
                    if dry_run:
                        for x in rows[:4]:
                            print(f"      {x.fuel} {x.vehicle_class}={x.count}")
                    elif out is not None:
                        if not rows:
                            # Resume marker. Zero-row RTOs (head offices,
                            # unit offices absent from the dashboard's list)
                            # would otherwise be re-fought - three timeouts
                            # and two browser restarts each - on every
                            # relaunch. Fuel NONE is filtered out at ingest
                            # (parse_vahan_csv ev_only), so it marks the
                            # (rto, period) pair done without counting.
                            # Held back until a later RTO returns real data:
                            # a blocked or broken dashboard reads as "empty"
                            # too, and must not mark the whole run done.
                            pending_markers.append((state_code, rto, year, "NONE", "TOTAL", 0))
                            if len(pending_markers) >= EMPTY_STREAK_LIMIT:
                                print(
                                    f"{EMPTY_STREAK_LIMIT} RTOs in a row came back empty - the"
                                    " dashboard is probably blocking or down. Stopping without"
                                    " marking them done; the next run retries them.",
                                    flush=True,
                                )
                                raise SystemExit(EXIT_EMPTY_STREAK)
                            continue
                        blocks = [((m[1], m[2]), [m]) for m in pending_markers]
                        blocks.append(
                            (
                                (rto, year),
                                [
                                    (
                                        x.state_code,
                                        x.rto,
                                        x.period,
                                        x.fuel,
                                        x.vehicle_class,
                                        x.count,
                                    )
                                    for x in rows
                                ],
                            )
                        )
                        out.commit(blocks)
                        pending_markers.clear()
                    written += len(rows)
        if out is not None and pending_markers:  # a clean finish: the empties were genuine
            out.commit([((m[1], m[2]), [m]) for m in pending_markers])
    finally:
        if out is not None:
            out.close()
        with contextlib.suppress(Exception):
            driver.quit()

    return written


def default_years() -> list[str]:
    """The last three complete calendar years plus the current one."""
    this_year = dt.date.today().year
    return [str(y) for y in range(this_year - 3, this_year + 1)]


def _stop_on_sigterm(_signum: int, _frame: Any) -> None:
    # The phone runner's 06:00 cut-off sends SIGTERM. Raising here unwinds
    # through the scrape's ``finally`` - journal closed, Chrome quit - instead
    # of leaving an orphaned browser holding memory until the next night.
    raise SystemExit(143)


def main() -> None:
    signal.signal(signal.SIGTERM, _stop_on_sigterm)
    # Line-buffer stdout so a redirected log shows progress live rather than
    # in 4KB lumps half an hour late.
    with contextlib.suppress(Exception):
        sys.stdout.reconfigure(line_buffering=True)

    p = argparse.ArgumentParser(description="Scrape VAHAN EV registrations (PLAN 4.1)")
    p.add_argument("--state", default="kerala,tamilnadu", help="comma list: kerala,tamilnadu")
    p.add_argument("--years", default="", help="comma list, e.g. 2023,2024,2025 (default: last 4)")
    p.add_argument("--cumulative", action="store_true", help="also scrape the 'Till Today' total")
    p.add_argument("--limit", type=int, default=0, help="only the first N RTOs (smoke test)")
    p.add_argument("--dry-run", action="store_true", help="print, do not write the CSV")
    p.add_argument(
        "--monthly",
        choices=sorted(BREAKDOWNS),
        default="",
        help="read month-wise: vehicle_category per RTO, or maker per state (EV fuels only)",
    )
    p.add_argument("--no-resume", action="store_true", help="ignore any partial output file")
    p.add_argument(
        "--out",
        default="",
        help="output CSV path (default: data/vahan/scrape_<today>.csv; pin this when a"
        " supervised run may cross midnight, or resume restarts from an empty file)",
    )
    args = p.parse_args()

    code_of = {"kerala": "KL", "tamilnadu": "TN", "tamil_nadu": "TN", "tn": "TN", "kl": "KL"}
    states = [code_of.get(s.strip().lower(), s.strip().upper()) for s in args.state.split(",")]

    refs = load_refs(states)
    if args.limit:
        refs = refs[: args.limit]

    if args.monthly:
        # Recent months keep being revised by late uploads: re-read last year too.
        this_year = dt.date.today().year
        years = [y.strip() for y in args.years.split(",") if y.strip()] or [
            str(this_year - 1),
            str(this_year),
        ]
        if args.cumulative:
            raise SystemExit("--cumulative has no month-wise form")
    else:
        years = [y.strip() for y in args.years.split(",") if y.strip()] or default_years()
        if args.cumulative:
            years = [*years, "Till Today"]

    stem = f"monthly_{args.monthly}" if args.monthly else "scrape"
    out_path = Path(args.out) if args.out else DATA_DIR / f"{stem}_{dt.date.today():%Y%m%d}.csv"
    print(f"{len(refs)} RTOs x {len(years)} periods {years}")
    print(f"output: {out_path}" if not args.dry_run else "dry run - nothing written")

    if args.monthly:
        written = scrape_monthly(
            refs,
            years,
            breakdown=args.monthly,
            out_path=out_path,
            dry_run=args.dry_run,
            resume=not args.no_resume,
        )
    else:
        written = scrape(
            refs, years, out_path=out_path, dry_run=args.dry_run, resume=not args.no_resume
        )
    print(f"\ndone: {written} rows")
    if not args.dry_run:
        print(f"ingest with:  uv run python -m scripts.ingest_vahan --csv {out_path} --write")


if __name__ == "__main__":
    main()
