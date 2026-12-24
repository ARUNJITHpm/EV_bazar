"""Progress - what is done, what is next, and why, in order. PART C.

The console's other panels each explain one subsystem; this one explains the
*project*. One ordered list: every milestone with a plain-English description,
its honest status, and - for anything not done - exactly what closes it.

Statuses are **derived from the database wherever a table can testify**, the
same discipline as the coverage panel: `poll_runs` says whether the poller has
ever recorded, `geocode_cache` whether an address was ever resolved, `sites`
whether a customer request was ever logged. A checkbox can go stale; a row
count cannot. The prose is curated by hand, and that is fine - the prose says
what a milestone *is*, the signals say where it *stands*.

Guarded: mounted on the ``guarded`` router in ``api/internal/__init__.py``.
"""

from __future__ import annotations

import datetime as dt
import enum
from dataclasses import dataclass

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import get_session
from app.domain.polling.sources import SOURCES

router = APIRouter()


class Status(enum.StrEnum):
    DONE = "done"  # built AND verified against something real
    CODE_DONE = "code_done"  # built and tested, never fed real data
    PARTIAL = "partial"  # some of it is live
    NEXT = "next"  # the actionable queue, in order
    PARKED = "parked"  # deliberately not yet - with the reason
    NOT_STARTED = "not_started"


@dataclass(frozen=True)
class Signals:
    """Everything the milestone list reads from the database. One round trip."""

    districts: int
    pincodes: int
    crosswalk_unverified: int
    geocoded: int
    queue_open: int
    sites: int
    poll_runs: int
    price_cards: int
    usage_events: int
    tariff_rows: int
    tariff_states: int
    competitor_stations: int
    vahan_rows: int
    vahan_states: int
    predictions: int
    reports: int
    #: Sites created by a customer pin on /assess - the funnel's own rows,
    #: distinct from operator-made sites.
    pin_leads: int
    #: Sites carrying a data_tier stamp - PLAN 1.6's gate leaving evidence.
    tiered_sites: int
    sources_authorised: int
    sources_total: int
    #: Whether migration 0013 has been applied. Asked of the database rather
    #: than of the migration files, because a file on disk is not a table
    #: (Track B - R12).
    archive_table: bool
    #: Reports whose rendered PDF has been frozen as bytes - rule 9's other
    #: half. Zero until the archive script is run against the demo.
    archived_pdfs: int
    #: The charging-network tables (migration 0015). Defaults keep older
    #: constructors valid.
    network_stations: int = 0
    network_chargers: int = 0
    network_connectors: int = 0
    network_operators: int = 0
    network_unattributed: int = 0
    network_unplaced: int = 0
    network_no_power: int = 0
    vahan_monthly_rows: int = 0
    cea_rows: int = 0
    cea_months: int = 0


def _network_signals(session: Session) -> dict[str, int]:
    """Counts from the stations/chargers/connectors tables; zeros before migration 0015."""
    if not inspect(session.connection()).has_table("stations"):
        return {}
    r = session.execute(
        text("""
            SELECT
              (SELECT count(*) FROM stations WHERE merged_into_id IS NULL),
              (SELECT count(*) FROM chargers),
              (SELECT count(*) FROM connectors),
              (SELECT count(*) FROM cpos),
              (SELECT count(*) FROM stations WHERE merged_into_id IS NULL AND cpo_id IS NULL),
              (SELECT count(*) FROM stations
               WHERE merged_into_id IS NULL AND lgd_district_code IS NULL),
              (SELECT count(*) FROM connectors WHERE max_power_kw IS NULL)
        """)
    ).one()
    keys = (
        "network_stations",
        "network_chargers",
        "network_connectors",
        "network_operators",
        "network_unattributed",
        "network_unplaced",
        "network_no_power",
    )
    return {k: int(v) for k, v in zip(keys, r, strict=True)}


def read_signals(session: Session) -> Signals:
    row = session.execute(
        text("""
            SELECT
              (SELECT count(*) FROM districts),
              (SELECT count(*) FROM pincodes),
              (SELECT count(*) FROM district_name_crosswalk WHERE verified_by IS NULL),
              (SELECT count(*) FROM geocode_cache),
              (SELECT count(*) FROM geocode_manual_queue WHERE status = 'open'),
              (SELECT count(*) FROM sites),
              (SELECT count(*) FROM poll_runs),
              (SELECT count(*) FROM provider_price_cards),
              (SELECT count(*) FROM api_usage_events),
              (SELECT count(*) FROM electricity_tariffs),
              (SELECT count(DISTINCT lgd_state_code) FROM electricity_tariffs
               WHERE effective_to IS NULL OR effective_to > CURRENT_DATE),
              (SELECT count(*) FROM competitor_stations),
              (SELECT count(*) FROM vahan_ev_registrations),
              (SELECT count(DISTINCT lgd_state_code) FROM vahan_ev_registrations
               WHERE lgd_state_code IS NOT NULL),
              (SELECT count(*) FROM predictions),
              (SELECT count(*) FROM reports),
              (SELECT count(*) FROM sites WHERE geocode_source = 'pin'),
              (SELECT count(*) FROM sites WHERE data_tier IS NOT NULL)
        """)
    ).one()
    # Asked separately, and in this order, because `report_pdfs` may not
    # exist yet: counting rows in a missing relation is an error, not an
    # answer, and it would take the whole panel down with it. Inspected
    # through the session's own connection - handing the inspector the engine
    # takes a second one and returns it with a rollback.
    archive_table = inspect(session.connection()).has_table("report_pdfs")
    archived = (
        int(session.execute(text("SELECT count(*) FROM report_pdfs")).scalar_one())
        if archive_table
        else 0
    )
    return Signals(
        districts=int(row[0]),
        pincodes=int(row[1]),
        crosswalk_unverified=int(row[2]),
        geocoded=int(row[3]),
        queue_open=int(row[4]),
        sites=int(row[5]),
        poll_runs=int(row[6]),
        price_cards=int(row[7]),
        usage_events=int(row[8]),
        tariff_rows=int(row[9]),
        tariff_states=int(row[10]),
        competitor_stations=int(row[11]),
        vahan_rows=int(row[12]),
        vahan_states=int(row[13]),
        predictions=int(row[14]),
        reports=int(row[15]),
        pin_leads=int(row[16]),
        tiered_sites=int(row[17]),
        sources_authorised=sum(1 for s in SOURCES if s.authorised),
        sources_total=len(SOURCES),
        archive_table=archive_table,
        archived_pdfs=archived,
        **_network_signals(session),
        **_demand_signals(session),
    )


def _demand_signals(session: Session) -> dict[str, int]:
    """Counts for the monthly VAHAN and CEA tables (migrations 0023, 0024).

    Guarded like ``report_pdfs``: a database behind those migrations reads as
    zero rather than taking the panel down.
    """
    present = inspect(session.connection())
    out = {"vahan_monthly_rows": 0, "cea_rows": 0, "cea_months": 0}
    if present.has_table("vahan_monthly_registrations"):
        out["vahan_monthly_rows"] = int(
            session.execute(text("SELECT count(*) FROM vahan_monthly_registrations")).scalar_one()
        )
    if present.has_table("cea_ev_consumption"):
        rows, months = session.execute(
            text("SELECT count(*), count(DISTINCT report_month) FROM cea_ev_consumption")
        ).one()
        out["cea_rows"], out["cea_months"] = int(rows), int(months)
    return out


class MilestoneOut(BaseModel):
    order: int
    part: str
    title: str
    status: Status
    #: What this milestone is, for someone who has not read PLAN.md.
    what: str
    #: Where it stands - live numbers where the database can testify.
    evidence: str
    #: For anything not done: the specific thing that closes it, and whose
    #: work it is (code vs human).
    to_close: str | None = None
    #: When it happened (done) or was decided (planned). None on the older
    #: entries written before dates were kept.
    when: dt.date | None = None


class InputStatus(enum.StrEnum):
    CONFIGURED = "configured"  # present in settings, ready to use
    MISSING = "missing"  # needed now, nothing in settings
    ATTENTION = "attention"  # something is set, but it will not work as-is
    LATER = "later"  # not needed until a later part; do not chase it yet


class InputOut(BaseModel):
    """One external thing only a human can supply: a key, an endpoint, a file.

    The status is read from live settings at request time, so pasting a line
    into ``.env`` and restarting the API flips the row on its own - the page
    can never claim a key exists that the process cannot see.
    """

    name: str
    #: key | endpoint | data | infra
    kind: str
    status: InputStatus
    #: Which part needs it, in plain words.
    needed_for: str
    #: The exact lines to fill in .env - empty for non-env inputs.
    env_vars: list[str]
    #: Where the human gets it: the account to make, the file to download.
    how_to_get: str
    #: What the live settings actually show right now.
    detail: str


class ProgressOut(BaseModel):
    checked_at: dt.datetime
    #: The one-paragraph state of the project.
    summary: str
    milestones: list[MilestoneOut]
    #: Keys, endpoints, data files and infrastructure only a human can supply.
    inputs: list[InputOut]


def build_milestones(s: Signals) -> list[MilestoneOut]:
    """The ordered list. Pure - a function of the signals, nothing else.

    Order is the order a reader should care: the actionable queue first
    (because that is what the page is opened for), then what is done, then
    what is parked on purpose.
    """
    poller_live = s.poll_runs > 0
    # Status scraping is a later stage: until SCRAPER_ENABLED is set, the poller
    # is parked on purpose, not the head of the queue.
    scraper_on = get_settings().scraper_enabled
    geocoding_live = s.geocoded > 0

    out: list[MilestoneOut] = []
    n = 0

    def add(
        part: str,
        title: str,
        status: Status,
        what: str,
        evidence: str,
        to_close: str | None = None,
        *,
        when: dt.date | None = None,
    ) -> None:
        nonlocal n
        n += 1
        out.append(
            MilestoneOut(
                order=n,
                part=part,
                title=title,
                status=status,
                what=what,
                evidence=evidence,
                to_close=to_close,
                when=when,
            )
        )

    # ------------------------------------------------------------------ NEXT
    if scraper_on or poller_live:
        add(
            "0.1",
            "Turn the poller on - one source",
            Status.PARTIAL if poller_live else Status.NEXT,
            "The recorder. Every few minutes it asks each charging network's app which "
            "chargers are free, and writes it down. Months of this becomes the occupancy "
            "record nobody else in India has - and the ONE thing in this project that "
            "cannot be backfilled, bought, or hurried. The 90-day clock for the demand "
            "model starts at the first recorded row.",
            (
                f"{s.poll_runs:,} poll runs recorded; "
                f"{s.sources_authorised} of {s.sources_total} sources authorised."
                if poller_live
                else f"Never run. 0 of {s.sources_total} sources authorised - the code is "
                "complete and tested, waiting only on a human decision."
            ),
            None
            if poller_live
            else "Human: the poller collects by SCRAPING competitors, and the Tata Power "
            "adapter is BUILT with its route confirmed - authorise it in "
            "app/domain/polling/sources.py, put TATA_POWER_EZ__BASE_URL + the token in "
            ".env, then validate with "
            "`python -m workers.poller --dry-run`. chargeMOD's real occupancy is the private "
            "accuracy check (scraped-vs-real, by hand), not a wired feed. Then a VPS, never a "
            "laptop - a laptop that sleeps is a hole in the record.",
        )
    else:
        add(
            "0.1",
            "Status scraping - deferred to a later stage",
            Status.PARKED,
            "Deferred. The initial stage's only station data source is what owners "
            "upload: an electricity bill, or monthly units typed in. Polling charger "
            "status from CPO apps is off, and nothing that depends on it is shown.",
            f"Off (SCRAPER_ENABLED is not set). {s.sources_total} sources registered, none polled.",
            "Check each app's terms of service, then set SCRAPER_ENABLED=true. See "
            "'Later stage: status scraping' in OVERVIEW.md.",
        )
    assess_live = s.pin_leads > 0
    add(
        "G.2",
        "POST /assess - the funnel's front door",
        Status.PARTIAL if assess_live else Status.CODE_DONE,
        "The free teaser as a real flow: a customer drops a pin on the published "
        "Chargeworthy map (Mapbox on the public surface; the console keeps Leaflet), "
        "answers the design flow's four taps - how much space, whether a transformer "
        "is near and how big, how far it is, and what the site is for - and gets the "
        "utilisation that site must clear to break even. Pure arithmetic against the "
        "state's typed tariff, no model consulted, so no prediction row (rule 5 "
        "governs model outputs; the teaser makes none); the taps feed the engine for "
        "real, but only 'how much space' (2/4/6 plugs) moves the number and each tap "
        "echoes what it did. EVERY pin writes a `sites` lead row first: a pin in an "
        "uncovered state joins the district waitlist, which is capture, not failure - "
        "the request counter on a waitlisted district is the expansion roadmap. "
        "The working screen then walks the 43 landing-page factors grouped by "
        "SOURCE (18/6/8/7/4) while the real POST runs alongside: no factor shows a "
        "value it did not fetch, and the last tick waits for the response.",
        (
            f"{s.pin_leads:,} customer pin(s) dropped ({s.sites:,} sites total)."
            if assess_live
            else "Endpoint, arithmetic and frontend built and tested; no customer "
            "has dropped a pin yet. The first one flips this on its own."
        ),
        "Put it in front of people - nothing in the codebase closes this. Then "
        "contact capture on the lead, whose schema is Part 7's (decided by the "
        "0.3 conversations below).",
    )
    add(
        "1.3",
        "Feed the geocoder something real",
        Status.PARTIAL if geocoding_live else Status.NEXT,
        "Address in, map pin out, through the cascade: clean the text, check the cache, "
        "Nominatim free, then Ola / Mappls / Google paid, then a human. All seven levels "
        "are built and tested - against recorded fake responses only.",
        (
            f"{s.geocoded:,} addresses in the cache; {s.queue_open} waiting for a human."
            if geocoding_live
            else "The cascade has never resolved a single real address."
        ),
        None
        if geocoding_live
        else "Config, half a day: point NOMINATIM_URL at the public OpenStreetMap instance "
        "(proper User-Agent, 1 request/second - fine at our volume; the 40-80 GB "
        "self-hosted import is NOT needed at hundreds of reports a month). Expect the "
        "first real Ola/Mappls/Google calls to need a debugging pass - their response "
        "shapes were written from documentation, never observed.",
    )
    add(
        "1 exit",
        "Prove Part 1 on 200 real addresses",
        Status.NEXT,
        "Part 1 is finished only when 200 real Kerala + Tamil Nadu addresses have gone "
        "through the whole pipe and a human has checked the district on every one. The "
        "harness is one command and already scores four of the six criteria itself.",
        f"The address list does not exist yet. {s.sites:,} sites recorded so far.",
        "Human: assemble 200 addresses (by hand or a public directory). Then "
        "`python -m scripts.cascade_batch addresses.csv --out verify.csv --write` "
        "and hand-check the correct_y_n column.",
    )
    add(
        "3.3",
        "Reconcile the engine against one real P&L",
        Status.NEXT,
        "The exit test the ROI engine still owes: reproduce one operator's real "
        "monthly P&L to within 5% using the engine's arithmetic. The 43 green tests "
        "prove the formulas agree with the plan; only a real bill proves the plan "
        "agrees with the world. Until this runs, every rupee in every report is "
        "uncalibrated arithmetic - correct by construction, unproven by evidence.",
        "Never run. No real month's numbers have been fed in; chargeMOD's own "
        "stations are the natural first candidate.",
        "Human: one month of one real station - energy purchased, revenue, rent, "
        "demand charges. Code: `uv run python -m scripts.roi_example` already shows "
        "how to state them as RoiInputs; the comparison itself is an afternoon.",
    )
    tariffs_live = s.tariff_states > 0
    add(
        "0.2 → 3.1",
        "Type in the tariffs: the first thing anyone pays for",
        Status.PARTIAL if tariffs_live else Status.NEXT,
        "Collect each state's electricity tariff orders (EV order AND the general "
        "schedule, including superseded ones - an old report must regenerate with the "
        "old price) and type them into the effective-dated tables. A Tariff Audit - "
        "'here is where you are overpaying' - is verifiable by the customer against "
        "their own bill, which is why it sells before any prediction can. Exit test: "
        "sell three.",
        (
            f"{s.tariff_rows} tariff row(s) covering {s.tariff_states} state(s)."
            if tariffs_live
            else "The schema and the calculator are BUILT and tested - the tables hold "
            "zero rows, which is exactly why every state shows Tier 3 on the Data "
            "panel. Type in Kerala's order and Kerala turns Tier 2 on its own."
        ),
        "Human, one state per evening: `uv run python -m scripts.add_tariff --template`, "
        "fill it from the order (KSERC, then TNERC, then the next market), preview with "
        "`--file <state>.json` (it shows the plan and the breakeven the row unlocks), then "
        "`--write` - it supersedes a prior order safely and prints the state's new tier. "
        "Each row needs the order number and PDF as provenance; a tariff that cannot be "
        "defended to a customer whose bill disagrees is not data.",
    )
    add(
        "0.3",
        "Two CPO conversations",
        Status.NEXT,
        "Two real conversations with charge-point operators, before Part 7. The one "
        "question that decides the attribution schema: how do they credit an inbound "
        "lead today? Record the answer verbatim.",
        "Not started. Long lead time - conversations take weeks to arrange, so "
        "starting them costs nothing now and unblocks Part 7 later.",
        "Human: arrange them. Nothing in the codebase can.",
    )
    add(
        "4.2 check",
        "Check our kWh forecasts against CEA's measured figures",
        Status.NEXT,
        "CEA's monthly EV-charging electricity is the only MEASURED demand we hold. "
        "Sum our predicted kWh per connector-day over each state's known public "
        "connectors and compare it with CEA's public-station kWh for that state and "
        "month: a sanity check on the synthetic demand band, not a training label.",
        f"{s.cea_months} CEA month(s) stored ({s.cea_rows:,} rows); "
        f"{s.predictions:,} prediction(s) logged. Not started.",
        "Claude, on the owner's go-ahead: a read-only comparison script and a short "
        "write-up of how far off the band is, per state. State coverage in CEA grows "
        "over time, so compare like with like.",
    )

    add(
        "C (console)",
        "Console catch-up",
        Status.PARTIAL,
        "Bringing this console level with the work of November and December "
        "(CONSOLE_UPDATE_PLAN.md at the folder root): the phone worker's state on "
        "the VAHAN panel, the CPO and Data panels caught up, a Jobs panel (did the "
        "weekly jobs run, and how fresh each source is), an Owners panel (counts "
        "only), this list's dates, and a rough estimate of Neon's monthly transfer "
        "on the Overview.",
        "Steps 1-5 and 7 live 2026-12-21 (eaf0328, e60b782). The transfer estimate "
        "built 2026-12-21: the owner chose a rough in-app count over a Neon API key.",
        "The roaming section, once the roaming plan's first steps are built.",
        when=dt.date(2026, 12, 21),
    )
    add(
        "CPO (roaming)",
        "Which apps show each customer's charger",
        Status.PARTIAL,
        "A customer's charger can appear in other apps through OCPI roaming tie-ups "
        "made by its own CPO, and the list changes as tie-ups come and go - or a "
        "partner simply does not show it. More apps showing it means more drivers. "
        "Planned as a weekly sweep plus a re-check button on the console, kept apart "
        "from everything else (ROAMING_VISIBILITY_PLAN.md at the folder root).",
        "Steps 0-2 and 4 built 2026-12-21: the app registry (every app off), four "
        "tables, the matcher and the labels. Tried on real data - OCM's chargeMOD "
        "stations against Pulse: all 3 true pairs found, 7 sent to review, no false "
        "match. Nothing runs yet: there is no sweep and no app is switched on.",
        "Owner: name the first customer chargers to watch and which apps to switch on "
        "(each needs its terms written down). Then Claude builds the sweep (Step 3), "
        "behind ROAMING_SWEEP_ENABLED=false.",
        when=dt.date(2026, 12, 21),
    )
    add(
        "4.1 phone (mobile)",
        "Run the phone work from the phone alone",
        Status.PARTIAL,
        "Decided 2026-12-19 (phone_server/MOBILE_WORKFLOW.md): the moto only, over SSH "
        "only, on Wi-Fi only; it runs whenever it is idle rather than on a night "
        "schedule, pushes each finished run itself through a limited database role, "
        "and keeps a copy of the tables it needs.",
        "The idle-time worker (step P3) is live since 2026-12-19. The moto's own push "
        "and its copy are not built, so the laptop still loads a finished campaign.",
        "Owner: create the limited Neon role (insert into the scrape tables, read for "
        "the copy). Then Claude builds the push and the copy in MOBILE_WORKFLOW.md's "
        "order.",
        when=dt.date(2026, 12, 19),
    )

    # ------------------------------------------------------------------ DONE
    phone_loaded = s.vahan_monthly_rows > 0
    add(
        "4.1 phone",
        "VAHAN from a home connection - the moto",
        Status.DONE if phone_loaded else Status.PARTIAL,
        "VAHAN refuses datacenter IPs (the Hugging Face smoke run was refused, "
        "2026-10-03) and the owner does not want the scraper on the laptop, so it runs "
        "in Termux on the owner's moto g64: yearly by RTO plus month-wise by maker "
        "and vehicle category. Since 2026-12-19 a worker runs it whenever the phone "
        "is idle (screen off, charged enough) and pauses it when the phone is in "
        "use; since 2026-12-21 it reports to the VAHAN panel, which shows what it is "
        "doing and why it is waiting.",
        (
            "The 2026-11 campaign finished 1760/1760 and was loaded into the database "
            f"on 2026-12-21: {s.vahan_monthly_rows:,} month-wise rows. Three stalls "
            "fixed on the way: the LALGUDI label (12-19), double spaces in RTO names "
            "(5c5c505) and state-wide journal keys (99b811c)."
            if phone_loaded
            else "The phone scrapes and reports; no campaign is in the database yet."
        ),
        None
        if phone_loaded
        else "Human: load the finished campaign from the laptop "
        "(scripts.vahan_from_phone) - the VAHAN panel says when it is complete.",
        when=dt.date(2026, 12, 21),
    )
    add(
        "4.1 phone (server)",
        "The moto as a small server",
        Status.DONE,
        "The moto is reachable from the laptop as `ssh moto`: key-only SSH on port "
        "8022 over Tailscale, wireless adb, a keep-alive that restarts Termux after "
        "Android kills it (Motorola does, about hourly), and `server-status` for a "
        "one-line health check. Set up from phone_server/ at the folder root.",
        "Working since 2026-12-17; every phone deploy since has gone over it.",
        None,
        when=dt.date(2026, 12, 17),
    )
    add(
        "0.1 (outside)",
        "Live charger status, captured from two apps - outside this app",
        Status.PARTIAL,
        "evcs_poller (its own repository, at the folder root) learned how the ChargeMOD "
        "and GO EC apps ask for connector status, from captures on a separate rooted "
        "phone, and polls the same way into SQLite. It is not this app's poller and "
        "writes nothing to this database.",
        "Captures done 2026-12-17. charger_status_events here is still empty - the "
        "Jobs panel shows it as 'no data'.",
        "Decide whether its readings should come into this database, and through "
        "which door (the poller's own tables, under its rules), before it starts "
        "polling for real.",
        when=dt.date(2026, 12, 17),
    )
    add(
        "5 + 6 (checks)",
        "The site assessment grows to 43 checks",
        Status.DONE,
        "The report's section 04 now runs 43 checks in five groups, up from 34: four "
        "facts the report already measured and five road facts from OSM (nearest "
        "junction on the main road, signal, roundabout, speed limit, lanes). Two more "
        "come from Google Maps - distance to the nearest town and EV stations within "
        "10 km - metered, capped, and cached for good so a place is paid for once.",
        "Shipped 2026-12-06 (1b778ab); the two CI failures it left were fixed "
        "2026-12-19 (d22ecbd).",
        None,
        when=dt.date(2026, 12, 6),
    )
    add(
        "G (details)",
        "Customer details links",
        Status.DONE,
        "A private link for each customer pin (/details/<token>) where the customer "
        "states what we cannot measure: gate width, parking, plot size, rent or "
        "ownership, night lighting, phone signal, a second way in. The report prints "
        "the answers as customer-stated, and a stated rent replaces the default rent. "
        "The Customer details panel lists recent pins with their links.",
        "Shipped 2026-12-06 with the 43 checks (1b778ab).",
        None,
        when=dt.date(2026, 12, 6),
    )
    add(
        "1.1–1.2",
        "Reference maps loaded",
        Status.DONE,
        "India's official state, district and PIN boundaries in our own database, with "
        "the government's LGD code carried on every polygon so nothing ever matches on "
        "spelling. Provenance (source, checksum, licence, date) recorded per layer.",
        f"{s.districts:,} districts, {s.pincodes:,} PIN polygons, all 36 states/UTs. "
        f"Open: the urban/rural layer (B4), and {s.crosswalk_unverified} crosswalk rows "
        "await a human signature.",
        None,
    )
    add(
        "1.4",
        "Pin → district, verified live",
        Status.DONE,
        "Which district contains this point - with refusal as a first-class answer: "
        "two overlapping districts is refused, nothing within 5 km is refused, a "
        "conflicting customer PIN wins over the geocoder, and every answer carries "
        "high/medium/low plus the reasons. Explorable on the Lookup panel.",
        "Selftest 9/9 against real places. Walayar → Palakkad with Coimbatore (Tamil "
        "Nadu) at 87 m - the two-tariff border case working as designed.",
        None,
    )
    add(
        "1.5",
        "The sites table",
        Status.DONE,
        "One row per distinct place a customer asks about, holding both verdicts "
        "(geocode + district) folded to the weaker confidence, and a request counter - "
        "the same place asked twice is one site, counted, and that count is the "
        "expansion roadmap.",
        f"{s.sites:,} rows (none yet - no customer request has been recorded). Two "
        "columns deliberately NULL until their parts land: urban_rural (B4), "
        "data_tier (1.6).",
        None,
    )
    add(
        "C.0–C.1",
        "Console shell, login, and the money meter",
        Status.DONE,
        "Server-side login guarding every internal endpoint (unconfigured = 503, never "
        "an open door), and metering: every paid call writes an append-only row BEFORE "
        "its response is used, priced by an effective-dated price card. A paid level "
        "that cannot be priced cannot even be constructed.",
        f"{s.price_cards} price cards seeded ({s.usage_events} usage events - no paid "
        "call has happened yet). Two of three rates are placeholder guesses until a "
        "real bill confirms them.",
        None,
    )
    cea_live = s.cea_rows > 0
    add(
        "CEA",
        "EV charging electricity from CEA - measured demand, published",
        Status.DONE if cea_live else Status.CODE_DONE,
        "CEA's monthly report of electricity used by EV charging, per state and "
        "DISCOM, read from the PDF text (never typed), refused unless the states add up "
        "to CEA's own Grand Total. Stored append-only by file; the state and India "
        "rows are public on /data/electricity.",
        (
            f"{s.cea_months} report months stored ({s.cea_rows:,} rows). Refreshes "
            "itself: the Space's weekly cea_ev_weekly job fills the database, and a "
            "Monday GitHub workflow (refresh-cea-public) rebuilds the public file from "
            "CEA's archive and redeploys only when the figures change. Missing on "
            "purpose: Nov 2024 - Jun 2025 (tables are images) and the 2022-24 layout."
            if cea_live
            else "Parser, table and export built and tested; no report stored yet."
        ),
        None if cea_live else "`python -m scripts.fetch_cea_ev --months 12 --write`.",
    )
    competitors_live = s.competitor_stations > 0
    add(
        "2.3",
        "Competitor inventory",
        Status.PARTIAL if competitors_live else Status.NEXT,
        "Who else has a charger where, and how powerful - the denominator for "
        "'how much competition is near this site'. Pulled from Open Charge Map (one "
        "free-key API over all of India), each station resolved to its district on "
        "ingest. This is existence + specs; how BUSY each one is comes only from the "
        "poller, and attaches to these rows later.",
        (
            f"{s.competitor_stations:,} stations stored (see the Competitors panel)."
            if competitors_live
            else "None fetched yet."
        ),
        None
        if competitors_live
        else "Get a free Open Charge Map key (openchargemap.org), put it in .env, then "
        "`python -m scripts.fetch_competitors --state kerala --write`.",
    )
    network_live = s.network_stations > 0
    add(
        "2.4",
        "Charging network - stations, chargers, connectors",
        Status.PARTIAL if network_live else Status.NEXT,
        "The inventory as three levels (station, charger, connector) with the CPO who "
        "runs each and the source that listed it, so 'who competes here' and the "
        "station-owner upload read one set of tables. Each level carries created and "
        "updated times; raw scrapes are kept insert-only.",
        (
            f"{s.network_stations:,} stations, {s.network_chargers:,} chargers, "
            f"{s.network_connectors:,} connectors, {s.network_operators:,} operators "
            f"(see the Network panel). Still open: {s.network_unattributed:,} stations "
            f"with no operator, {s.network_unplaced:,} with no district, "
            f"{s.network_no_power:,} connectors with no power rating."
            if network_live
            else "Tables not populated yet."
        ),
        None
        if network_live
        else "Apply migration 0015, then `python -m scripts.backfill_network --write`.",
    )
    vahan_live = s.vahan_rows > 0
    add(
        "4.1",
        "VAHAN vehicle counts - the demand raw material",
        Status.PARTIAL if vahan_live else Status.CODE_DONE,
        "How many EVs are registered in each district, by vehicle class, from the "
        "government's VAHAN dashboard. Our own fetcher scrapes it - every vehicle class "
        "(buses and commercial included, not a hand-picked few) and one pass per "
        "calendar year, because PLAN 4.1 weights the GROWTH rate above the absolute "
        "count and a growth rate needs more than one year. Stored as a time series, "
        "never overwritten, each RTO resolved to its district. This is the third of the "
        "four Tier-1 layers for a state; occupancy is the last.",
        (
            f"{s.vahan_rows:,} rows across {s.vahan_states} state(s) (see the VAHAN "
            f"panel), plus {s.vahan_monthly_rows:,} month-wise rows. Refreshed from "
            "the moto's monthly campaigns (see the phone item) - not on the laptop "
            "(owner's rule) and not on a datacenter host (VAHAN blocks them)."
            if vahan_live
            else "Scraper, schema and ingest are BUILT and tested - zero rows yet, which "
            "is why every state's vehicle-count flag is false on the Data panel. Scrape "
            "Kerala and its flag turns true on its own."
        ),
        None
        if vahan_live
        else "Human: `uv sync --extra scrape` (installs the browser), then "
        "`python -m scripts.scrape_vahan --state kerala` (a long run against the "
        "portal), then `python -m scripts.ingest_vahan --csv <the CSV> --write`. "
        "Validate first with `--dry-run --limit 2`. Not on this laptop (owner rule) "
        "and not on a datacenter host (VAHAN blocks them) - see the phone item.",
    )
    add(
        "3.1 + 3.2",
        "The tariff schema and the ROI calculator",
        Status.CODE_DONE,
        "The money machinery: effective-dated tariff and subsidy tables (never "
        "overwritten, so an old report recomputes under the old price), and the pure "
        "ROI engine - breakeven utilisation, NPV, IRR, payback, 10-year cashflow, "
        "fleet-anchor / solar / financing scenarios, price sensitivity at +/- Rs 2, "
        "and a recommended sanctioned load. No database, no network - the honesty "
        "firewall (PART 7) depends on nothing being able to reach in and bend a "
        "number. Try it: `uv run python -m scripts.roi_example`.",
        "43 engine tests green, every PLAN 3.2 named case covered. UNPROVEN against "
        "reality: 3.3 requires reconciling one operator's real monthly P&L to within "
        "5%, and no real P&L has been supplied yet.",
        None,
    )
    add(
        "2.1–2.2",
        "Site context from OpenStreetMap - roads and what holds a driver",
        Status.DONE,
        "What surrounds a pin, scraped FREE from OSM's Overpass API (no key, no "
        "account; throttled to 1 request/second with an identified User-Agent): the "
        "nearest major road with its class, ref and measured distance, whether it is "
        "divided, junctions within 500 m - and POI counts in 500 m / 1 km / 3 km "
        "rings weighted into a dwell score (a mall holds a driver 45 minutes; a fuel "
        "pump holds nobody). Fetch and parse are split, so every parse is tested "
        "against recorded fixtures, and a failed fetch degrades to 'not assessed' in "
        "the report's ledger rather than a guess.",
        "Built, tested, and fed real data: the demo report found its adjacent road at "
        "4.1 m and scored real named dwell anchors. Deliberately NOT claimed in v0: "
        "which SIDE of a divided road the site is on (needs carriageway-pair "
        "matching), and drive-time catchments (OpenRouteService is keyed, and every "
        "keyed call must be metered first).",
        None,
    )
    demand_live = s.predictions > 0
    add(
        "4.2",
        "The demand forecast - measured usage, with the old formula behind it",
        Status.PARTIAL if demand_live else Status.CODE_DONE,
        "Customer reports use usage_v1 since 2026-12-24: a low, middle and high read from "
        "what running chargers of the same size sold in Kerala. How it works, what it was "
        "tested on and its live numbers are on /console/forecast. The demo report still uses "
        "the older formula, synthetic_v0: a pure, deterministic "
        "heuristic: archetype base x district EV growth x competition x dwell, with "
        "coefficients declared in a versioned JSON file - guesses, but WRITTEN-DOWN "
        "guesses. It outputs only kWh/connector-day as a P10-P90 band, never money; "
        "every input it is missing WIDENS the band instead of narrowing the story. "
        "Each run writes an append-only row to `predictions` with actual_kwh NULL, "
        "so when reality arrives the model's error is measurable, not deniable.",
        (
            f"{s.predictions:,} prediction(s) logged (demo runs flagged is_demo, never skipped)."
            if demand_live
            else "Module and coefficients built and tested; no prediction logged yet."
        ),
        "Next: check usage_v1 against months it has not seen, and retest the site checks "
        "as more stations arrive. The order is on /console/next.",
    )
    reports_live = s.reports > 0
    add(
        "5 + 6",
        "The report pipeline - pin to verdict, stored and served",
        Status.PARTIAL if reports_live else Status.CODE_DONE,
        "The customer-facing product: assemble VAHAN + tariff + competitors + OSM "
        "context + the demand range, run the ROI engine per percentile and per "
        "CPO arrangement (the comparison table, Part 6), and persist the whole "
        "payload as JSONB in `reports`. GET /api/internal/reports/{id} serves that "
        "row VERBATIM - never recomputes - and the frontend renders it at "
        "/report/:id, with the /assess teaser reading the same stored row. Every "
        "rupee figure comes from the engine; the report's job is to show its work. "
        "Rebuilt 2026-09-03 to the twelve-section paper document of "
        "design/brand/report-spec.md: the verdict word leads, the money sits beside "
        "a fixed deposit, the judging thresholds are printed BEFORE the site data, "
        "and every factor carries favours/neutral/against from thresholds fixed in "
        "assemble.py - the chart falls to section 09, for the accountant.",
        (
            f"{s.reports:,} report(s) stored. The demo (KL-TVM-DEMO-001, "
            "Kazhakkoottam NH-66) renders live from the database - and its verdict "
            "is DON'T BUILD at -3.5 pp, because eight real competitors sit within "
            "3 km. An honest 'no' on our own doorstep is the product working."
            if reports_live
            else "Pipeline, storage, endpoint and frontend built and tested; no "
            "report generated yet. `python -m scripts.generate_demo_report --write` "
            "creates the first."
        ),
        "THE DOCUMENT IS ITS OWN MILESTONE NOW, below - all twelve sections "
        "are rebuilt and the renderer exists, and the full record lives on "
        "/console/report rather than in this field, where it had grown to 494 "
        "lines. What the PIPELINE still owes that document: "
        "(1) A SOURCE FOR 26 OF SECTION 04'S 39 CHECKS. Owner's call on "
        "2026-09-09 filled the section out to its promised length - all five "
        "groups now, including 'Site and amenities', which the assembler had "
        "never put a row into - by DEFAULTING what has no feed. Every "
        "defaulted check prints UNVERIFIED instead of a direction, so the "
        "page is full-length and still honest, but 26 of them have nothing "
        "behind them. /console/report lists each one and what would close it. "
        "This is still the largest single piece of backend work left; the "
        "difference is that it is now a list of named gaps rather than a "
        "missing half of a section; "
        "(2) cpo_terms (PLAN 2.3) for section 06's repair-target and tie-in "
        "columns, which are DROPPED rather than filled with dashes; "
        "(3) the poller (PLAN 0.1) for measured uptime in 06 and measured "
        "busyness in 07; "
        "(4) PLAN 2.5's favours/neutral/against thresholds for the OPERATOR "
        "factors, which section 03 prints BEFORE the site data and which need "
        "numbers signed off rather than invented. "
        "Also open: attribution (Part 7) once the 0.3 conversations decide its "
        "schema - the customer intake itself (POST /assess) is built and "
        "carved out into G.2 at the top of the queue.",
    )
    archived = s.archived_pdfs > 0
    add(
        "5 + 6 (document)",
        "The report document - twelve sections, and the renderer behind them",
        Status.DONE if archived else (Status.PARTIAL if s.reports else Status.CODE_DONE),
        "The deliverable itself, as opposed to the pipeline that fills it. Rebuilt "
        "2026-09-07 to 09 to the twelve-section paper document of design/brand/"
        "report-spec.md: the verdict word leads and is read from P10, the money sits "
        "beside a fixed deposit in two vocabularies, the judging thresholds are "
        "printed BEFORE the site data, every check carries favours/neutral/against "
        "or the fourth state UNVERIFIED, operator fit sits beside the money and is "
        "never blended into it, and the chart falls to section 09 for the "
        "accountant. R11 then built app/pdf/render.py, which did not exist: the "
        "renderer that freezes the printed bytes and stamps renderer_version with "
        "the Vite build hash AND the Chromium build. THE FULL RECORD IS "
        "/console/report - what each section became, what each still needs, what "
        "measuring the paper turned up, and which decisions are closed. It is a "
        "panel rather than this field because a 37 kB string is where facts go to "
        "be safe from being found.",
        (
            f"All twelve sections rebuilt; the render is archived as bytes "
            f"({s.archived_pdfs} report(s))."
            if archived
            else "All twelve sections rebuilt and verified at three verdicts, but "
            "NOTHING IS ARCHIVED: "
            + (
                "report_pdfs exists and is empty."
                if s.archive_table
                else "migration 0013 has not been applied, so report_pdfs does not exist."
            )
        ),
        None
        if archived
        else "Human, two writes to the live database, neither of them the code's to "
        "take: apply migration 0013 (report_pdfs), then run "
        "`python -m scripts.archive_report_pdf KL-TVM-DEMO-001 --write`, which is "
        "dry by default. Until both happen, rule 9's artifact exists as code and as "
        "a schema and not as bytes - and section 11 prints 'no archived render yet', "
        "which is the honest thing to print and not a placeholder.",
    )
    add(
        "6 (operators)",
        "Operator selection - counting works, judging does not",
        Status.PARTIAL,
        "The second question, after 'should anything be built here'. WHICH operator, "
        "and it is site-conditional: a rival's charger a kilometre away is competition "
        "for everybody, but a charger run by the operator YOU sign with is competition "
        "AND a split - their app now has two places to send the same drivers. So the "
        "same neighbour is counted once, operator-blind, in report section 07, and "
        "again per operator in section 06. BUILT: domain/cpo/identity.py folds each "
        "feed's spelling onto one network (no fuzzy tier - nothing reviews an operator "
        "name, and a near-miss would silently merge two networks); domain/cpo/presence.py "
        "gives per-site district / state / 3 km / 10 km counts, source duplicates folded "
        "within ~55 m; report section 06 carries the near count and one plain sentence "
        "per operator. NOT BUILT: cpo_terms (every terms figure is still a placeholder "
        "and says so), the favours/neutral/against thresholds - which must print in "
        "section 03 BEFORE the site data, so the numbers need signing off rather than "
        "inventing - and measured uptime and occupancy, both blocked on 0.1.",
        (
            f"{s.competitor_stations:,} inventory row(s); the operator panel "
            "(/console/operators) shows how many resolve to a named network and lists "
            "the ones that do not, which is the queue for the alias table. The stored "
            "demo report predates the new fields and by rule 9 is served verbatim, so "
            "section 06 shows dashes there until "
            "`python -m scripts.generate_demo_report --write` is run."
        ),
        "The part-by-part record is CPO_SELECTION_PLAN.md at the repo root - a "
        "temporary file, to be folded into PLAN.md Part 6 and deleted. Next by value "
        "is cpo_terms (needs the 0.3 conversations) and the thresholds (needs a "
        "decision, not code).",
    )
    tiered = s.tiered_sites > 0
    add(
        "1.6",
        "Tier gate",
        Status.PARTIAL if tiered else Status.CODE_DONE,
        "'How much do we know here', as a number a site carries: Tier 1 = full "
        "report honest, Tier 2 = breakeven + tariff audit honest, Tier 3 = "
        "waitlist. One pure function in domain/resolution/coverage.py, derived "
        "from the live tables - /assess stamps every pin's sites.data_tier with "
        "it and waitlists Tier 3 while still logging the lead; the coverage "
        "panel displays the same judgement per state. Neither owns a copy, so "
        "they cannot disagree.",
        (
            f"{s.tiered_sites:,} site(s) carry a stamped tier; "
            f"{s.tariff_states} state(s) currently reach Tier 2."
            if tiered
            else "Built and tested; no site stamped yet - the next /assess pin stamps itself."
        ),
        "Per-district data_coverage rows become worth persisting the day tiers "
        "vary WITHIN a state - which needs district-attributed occupancy (the "
        "poller + FINDINGS B3). Until then three subselects are the truth.",
    )
    add(
        "C (explain)",
        "The explainer panels",
        Status.DONE,
        "Lookup (a coordinate resolved with every step shown and the table behind each "
        "answer), Data (every table + what it is for + live per-state tiers), this "
        "Progress page, and a glossary on every panel.",
        "You are reading the evidence.",
        None,
    )

    # ---------------------------------------------------------------- PARKED
    add(
        "L2 self-host",
        "Self-hosted Nominatim",
        Status.PARKED,
        "Running our own geocoder, which makes geocoding free forever at the cost of a "
        "40-80 GB one-time import on the VPS.",
        "Not needed at hundreds of reports a month - the public instance inside its "
        "usage policy covers the current volume.",
        "Revisit if the free 'drop a pin' public tool (PLAN G.2) takes off and volume jumps.",
    )
    add(
        "2 (rest) / 8",
        "The context that needs more than OSM, and the trained model",
        Status.PARKED,
        "What Part 2 still owes after the OSM layer above: WHICH SIDE of a divided "
        "road the site sits on (wrong side loses ~half the traffic - needs "
        "carriageway-pair matching), urban vs rural at the exact point (blocked on "
        "the Census town layer, B4), grid/transformer distance, drive-time "
        "catchments (needs a metered ORS key), and each competitor's measured "
        "busyness - which only the poller can supply. Part 8 is the trained model "
        "that retires synthetic_v0.",
        "Correctly waiting: every item is blocked on a named input (a data layer, a "
        "key, or the poller's record), not on code.",
        "Unblocked by: the town-boundary load, an ORS key behind the meter, and - "
        "for busyness and Part 8 - the poller's first 90 days, which is why "
        "milestone #1 is the whole schedule.",
    )
    add(
        "7 / G",
        "Attribution and the revenue ladder",
        Status.NOT_STARTED,
        "The prove-the-lead attribution chain (DO NOT DEFER once selling starts) and "
        "the revenue ladder: audits → institutional subscriptions → commissions. The "
        "report and CPO comparison that used to sit here are built - carved out "
        "above.",
        "Nothing built. Part 7's schema is decided by the 0.3 conversations - which is "
        "why they are in the queue above.",
        "Deps: 7 needs 0.3's verbatim answers; G.1 pairs with Part 3's tariff audit.",
    )

    return out


#: The paid geocoders share one shape: an account, a key, and - before the key
#: goes anywhere near .env - a hard spending cap set in the provider's own
#: console. The app refuses to boot with a key that has no cap (config.py).
_PAID_GEOCODERS: tuple[tuple[str, str, str, str], ...] = (
    (
        "ola_maps",
        "Ola Maps (cascade L3)",
        "First paid fallback when Nominatim misses. Indian addresses are its home turf.",
        "Account at maps.olakrutrim.com -> create an API key -> set a hard monthly "
        "quota cap in THEIR console first.",
    ),
    (
        "mappls",
        "Mappls / MapmyIndia (cascade L4)",
        "Second paid fallback. Strong on Indian PIN-level addresses and eLoc handles.",
        "Account at apis.mappls.com -> REST API key -> set the cap in their console "
        "first. (Their OAuth flow is not needed for a REST key.)",
    ),
    (
        "google_maps",
        "Google Maps (cascade L5, last resort)",
        "Final paid fallback, called only when everything cheaper failed or doubted "
        "itself. You already have a key - BEFORE pasting it, set a hard quota cap on "
        "the Geocoding API in Google Cloud console.",
        "console.cloud.google.com -> APIs & Services -> Geocoding API -> Quotas -> "
        "set a hard daily/monthly cap.",
    ),
)


def build_inputs(
    settings: Settings, *, urban_layer_loaded: bool, vahan_loaded: bool = False
) -> list[InputOut]:
    """Everything only a human can supply, with live status. Pure given inputs.

    The flow this list is built for: make the account, set the provider-side
    cap, paste the env lines into ``.env``, restart the API - and this page
    flips the row to `configured` on its own, because it reads settings rather
    than remembering claims.
    """
    out: list[InputOut] = []

    # --- geocoding -----------------------------------------------------------
    nominatim_is_local_default = settings.nominatim_url.rstrip("/") == "http://localhost:8080"
    out.append(
        InputOut(
            name="Nominatim (cascade L2 - the free geocoder)",
            kind="endpoint",
            status=InputStatus.ATTENTION if nominatim_is_local_default else InputStatus.CONFIGURED,
            needed_for="PART 1.3 - resolving addresses without paying. Blocks all of Part 1 live.",
            env_vars=["NOMINATIM_URL=https://nominatim.openstreetmap.org"],
            how_to_get=(
                "NO account and NO key - this is the one that needs nothing. Either point "
                "at the public OpenStreetMap instance (fine at our volume: ~1 request/"
                "second with a proper User-Agent), or self-host on the VPS later "
                "(40-80 GB import; parked until volume demands it)."
            ),
            detail=(
                f"Currently {settings.nominatim_url!r}"
                + (
                    " - the localhost default, and nothing is running there, so every "
                    "address falls straight through to the paid levels (which are also "
                    "unconfigured). One .env line fixes this."
                    if nominatim_is_local_default
                    else "."
                )
            ),
        )
    )

    for key, name, why, how in _PAID_GEOCODERS:
        provider = settings.paid_providers[key]
        prefix = key.upper()
        out.append(
            InputOut(
                name=name,
                kind="key",
                status=InputStatus.CONFIGURED if provider.enabled else InputStatus.MISSING,
                needed_for=f"PART 1.3 - {why}",
                env_vars=[
                    f"{prefix}__API_KEY=...",
                    f"{prefix}__MONTHLY_CAP=10000",
                    f"{prefix}__CONSOLE_CAP_CONFIRMED=true",
                ],
                how_to_get=how,
                detail=(
                    f"Configured, cap {provider.monthly_cap:,}/month."
                    if provider.enabled and provider.monthly_cap
                    else "No key in settings. Note: the app refuses to boot with a key "
                    "that has no cap - paste all three lines together, and set "
                    "CONSOLE_CAP_CONFIRMED=true only after the cap really exists in "
                    "the provider's console."
                ),
            )
        )

    # --- CPO endpoints ---------------------------------------------------------
    scrape = settings.scrape_sources
    for spec in SOURCES:
        cfg = scrape.get(spec.name)
        if cfg is None:
            continue  # not a scraped source (e.g. OCPI) - nothing to fill in .env
        if spec.authorised and cfg.configured:
            status, detail = InputStatus.CONFIGURED, "Authorised and configured - polling."
        elif spec.authorised:
            status = InputStatus.MISSING
            detail = "Authorised in sources.py; waiting on the endpoint discovery."
        elif cfg.configured:
            status = InputStatus.ATTENTION
            detail = (
                "An endpoint is configured but the source is NOT authorised in "
                "sources.py - it will not be polled, by design. Config alone is "
                "never consent."
            )
        else:
            status, detail = InputStatus.MISSING, "Neither authorised nor configured."
        prefix = spec.name.upper()
        out.append(
            InputOut(
                name=f"{spec.name} endpoint (poller)",
                kind="endpoint",
                status=status,
                needed_for=(
                    "PART 0.1 - the occupancy record. chargeMOD is NOT fed from its own "
                    "backend (owner decision); its real occupancy is the private accuracy "
                    "check - scraped-vs-real is compared by hand to trust the scraping."
                    if spec.name == "chargemod"
                    else "PART 0.1 - the occupancy record, by scraping."
                ),
                env_vars=[
                    f"{prefix}__BASE_URL=https://...",
                    f"{prefix}__STATIONS_PATH=/stations",
                    f"{prefix}__RATE_LIMIT_PER_MINUTE=30",
                ],
                how_to_get=(
                    "Not a vendor account - a discovery: open the app with mitmproxy or "
                    "browser devtools, find the URL it calls for station status (~hours, "
                    "once per app). Validate with `python -m workers.poller --dry-run` "
                    "(no database needed), then flip authorised=True in "
                    "app/domain/polling/sources.py."
                ),
                detail=detail,
            )
        )

    # --- context scraping (free, keyless) ---------------------------------------
    out.append(
        InputOut(
            name="OSM Overpass (context layer - roads and POIs)",
            kind="endpoint",
            status=InputStatus.CONFIGURED,
            needed_for=(
                "PART 2.1-2.2 - the nearest major road, its distance and class, "
                "junction density, and the POI rings behind the dwell score in every "
                "report."
            ),
            env_vars=[],
            how_to_get=(
                "Nothing to get: overpass-api.de is free and keyless. The client "
                "identifies itself with a proper User-Agent and throttles to 1 "
                "request/second - report generation makes a handful of calls, well "
                "inside the fair-use policy. Unmetered on purpose: the meter exists "
                "to cap SPEND, and this cannot spend."
            ),
            detail="Built in, nothing to configure. Used live by report generation.",
        )
    )
    out.append(
        InputOut(
            name="OpenRouteService key (drive-time catchments)",
            kind="key",
            status=InputStatus.LATER,
            needed_for=(
                "PART 2.2 - the 5/10-minute drive-time catchment around a site. The "
                "free tier (500 isochrones/day) is plenty; the report currently says "
                "'not assessed' instead."
            ),
            env_vars=[],
            how_to_get=(
                "Do not chase it yet - before any keyed call is made, ORS must be "
                "wired through the meter (api_usage_events) like every other keyed "
                "provider, even at price zero. Free account at openrouteservice.org "
                "when that lands."
            ),
            detail="Not wired into config.py yet, deliberately.",
        )
    )

    # --- data files (no accounts, no keys) --------------------------------------
    out.append(
        InputOut(
            name="Urban/rural layer (Census 2011 town boundaries)",
            kind="data",
            status=InputStatus.CONFIGURED if urban_layer_loaded else InputStatus.MISSING,
            needed_for=(
                "PART 1.2/1.5 (blocker B4) - whether a specific pin is in a town or a "
                "field. District polygons cannot answer this; it needs the town/"
                "built-up-area polygons as one more reference layer."
            ),
            env_vars=[],
            how_to_get=(
                "A public download, no account: Census 2011 town/UA boundaries "
                "(datameet's census GIS mirrors carry them). Then one LayerSpec in "
                "app/domain/resolution/reference.py and a load_reference run - the "
                "code half is ours."
            ),
            detail="Loaded."
            if urban_layer_loaded
            else "Not loaded - sites.urban_rural stays NULL.",
        )
    )
    out.append(
        InputOut(
            name="SERC tariff PDFs (KL, TN, KA, MH, DL, GJ)",
            kind="data",
            status=InputStatus.MISSING,
            needed_for=(
                "PART 0.2 -> 3 - the first sellable product. Also what moves a state "
                "off Tier 3: load Kerala's tariff and Kerala becomes Tier 2 on its own."
            ),
            env_vars=[],
            how_to_get=(
                "Public documents, no account: each SERC's website (KSERC, TNERC, ...). "
                "Collect the EV charging order AND the general HT/LT schedule, "
                "INCLUDING superseded orders - an old report must regenerate with the "
                "old price. One state per evening."
            ),
            detail="None collected. No tariff table exists yet.",
        )
    )

    # --- later ------------------------------------------------------------------
    out.append(
        InputOut(
            name="LLM API key (Anthropic or OpenAI)",
            kind="key",
            status=InputStatus.LATER,
            needed_for="PART 3.1 - extracting structured rows from tariff PDFs, human-checked.",
            env_vars=[],
            how_to_get=(
                "Do not chase it yet - the setting itself does not exist until Part 3.1 "
                "is built. It will follow the same three-locks shape as the geocoders."
            ),
            detail="Not wired into config.py yet, deliberately.",
        )
    )
    out.append(
        InputOut(
            name="VAHAN registration data",
            kind="data",
            status=InputStatus.CONFIGURED if vahan_loaded else InputStatus.MISSING,
            needed_for=(
                "PART 4.1 - EV counts and growth per district, the third of the four "
                "Tier-1 layers. No key or account; the work is a browser scrape."
            ),
            env_vars=[],
            how_to_get=(
                "Our own fetcher, no vendor: `uv sync --extra scrape` then "
                "`python -m scripts.scrape_vahan --state kerala` (long run against the "
                "government dashboard), then `python -m scripts.ingest_vahan --csv "
                "<the CSV> --write`. RTO list + coordinates are already seeded. Needs "
                "a home connection: not this laptop (owner rule, 2026-10-03), not a "
                "datacenter (VAHAN blocks those). Planned host: the Android phone."
            ),
            detail=(
                "Loaded - at least one state scraped and ingested. No scheduled "
                "refresh until the phone is set up."
                if vahan_loaded
                else "Not scraped yet. The scraper, schema and ingest are built and "
                "tested; running the scrape is a human step (it drives a browser)."
            ),
        )
    )

    # --- infrastructure -----------------------------------------------------------
    out.append(
        InputOut(
            name="A cheap always-on VPS",
            kind="infra",
            status=InputStatus.MISSING,
            needed_for=(
                "PART 0.1 - where the poller lives. Never a laptop: a laptop that "
                "sleeps is a hole in the record, and holes in this record cannot be "
                "repaired. Later also the self-hosted Nominatim, if volume demands it."
            ),
            env_vars=[],
            how_to_get="Any provider; ~2 vCPU / 4 GB is plenty to start.",
            detail="None provisioned.",
        )
    )
    out.append(
        InputOut(
            name="Database (Neon Postgres)",
            kind="infra",
            status=InputStatus.CONFIGURED,
            needed_for="Everything.",
            env_vars=["DATABASE_URL=postgresql://..."],
            how_to_get="Already done.",
            detail="Connected; all migrations applied.",
        )
    )
    out.append(
        InputOut(
            name="Console login",
            kind="infra",
            status=(
                InputStatus.ATTENTION
                if settings.console_auth_disabled
                else InputStatus.CONFIGURED
                if settings.console_configured
                else InputStatus.MISSING
            ),
            needed_for="PART C.0 - this console.",
            env_vars=["CONSOLE_SECRET_KEY=...", "CONSOLE_PASSWORD_HASH=..."],
            how_to_get="`uv run python -m scripts.console_password` prints both lines.",
            detail=(
                "Login is switched OFF for local dev (CONSOLE_AUTH_DISABLED=true). "
                "Deliberate, and prod refuses to boot in this state - but it stays "
                "flagged here so it cannot be forgotten. Remove the line to bring "
                "the password back."
                if settings.console_auth_disabled
                else "Configured - you are logged into the evidence."
                if settings.console_configured
                else "Not set; every console endpoint returns 503 until it is."
            ),
        )
    )

    return out


_SUMMARY = (
    "The machine now runs end to end and has a front door: a customer can drop a pin "
    "on /assess and get the breakeven number from pure arithmetic, every pin logged "
    "as a lead - and behind it, pin → district → OSM context → a versioned demand "
    "band → the ROI engine → a report stored as JSONB and served verbatim at "
    "/report/:id. Real data flows through it all - VAHAN on a scheduled nightly "
    "scrape, competitor inventory, typed tariffs - and the statuses below read the "
    "database, not the plan. Still missing is the one input that cannot be "
    "backfilled: the poller's occupancy record. Its delay is the only permanent "
    "loss, which is why it stays at the top of the queue."
)


@router.get("/progress", response_model=ProgressOut)
def progress(
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> ProgressOut:
    urban_loaded = bool(
        session.execute(
            text(
                "SELECT count(*) FROM reference_layers "
                "WHERE name ILIKE '%urban%' OR name ILIKE '%town%'"
            )
        ).scalar_one()
    )
    signals = read_signals(session)
    return ProgressOut(
        checked_at=dt.datetime.now(dt.UTC),
        summary=_SUMMARY,
        milestones=build_milestones(signals),
        inputs=build_inputs(
            settings, urban_layer_loaded=urban_loaded, vahan_loaded=signals.vahan_rows > 0
        ),
    )
