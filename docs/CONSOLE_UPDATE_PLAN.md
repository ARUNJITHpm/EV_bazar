> Copy of `D:\chargeworthy\CONSOLE_UPDATE_PLAN.md` (outside git), committed 2026-12-21 so a phone or cloud session can read it. Whichever copy you edit, bring the other in step (the laptop copies it back after `git pull`).

# Console update plan: bring `/console` up to date with recent work

Written 2026-12-21. Status: **Steps 1–3 committed (`eaf0328`), CI green, live on the Space 2026-12-21. Step 3's phone side deployed to the moto 2026-12-21 21:45 IST and verified end to end. Steps 4, 5 and 7 committed (`e60b782`), CI green, live on the Space 2026-12-21. Step 6 committed (`93cc0c8`, CI fix `288d335`), live 2026-12-21: migration 0029 applied, first samples written (owner chose the rough in-app estimate); Step 8 follows the roaming plan.**
All work is in `app/`. Read `app/AGENTS.md` first. Console code lives in
`app/frontend/src/features/console/`, its endpoints in `app/app/api/internal/`.

## How this was checked

I compared each console panel against the git history from 2026-10-15 to
2026-12-21, the model tables in `app/app/models/`, and the internal API routes.
Below, "missing" means the console has no panel, line or text for it today.

## What is already up to date (no change needed)

- **43 site factors** (2026-12-06): the Concept and Progress panels already
  say 43; nothing in the console still says 34.
- **Customer details links** (2026-12-06): the `Customer details` panel exists.
- **Google Maps lookups**: covered by `Spend → Maps & APIs` and the Geocoding panel.
- **VAHAN data and the phone's progress feed**: the VAHAN panel exists (since 2026-11-26).
- **Owner tables in the Data panel**: `owner_*` tables are listed.

## What is missing or out of date

| # | Panel | Problem | Since |
|---|---|---|---|
| 1 | VAHAN → phone progress | Still describes a **02:00 night window** and counts "nights". The moto now runs **whenever it is idle** (screen off 2 min + Wi-Fi + battery ≥ 15%), pauses when the screen is on, and can be controlled by `worker-ctl`. The panel can't show "paused, phone in use" or "waiting, battery low". | 2026-12-19, 2026-12-21 |
| 2 | (none) | **Background jobs have no panel.** The weekly station refresh on Hugging Face, the weekly CEA jobs and the phone's weekly station scrape write outcomes to `data_refresh_events`, but the console never shows them. A failed Sunday run is invisible. | 2026-09-30 onward |
| 3 | Data | `site_details` (customer-stated answers) and `google_place_cache` are not listed. | 2026-12-06 |
| 4 | (none) | **Owner portal has no console view.** Owners sign up, upload bills and get forecasts (the owner model changed on 2026-12-19), but the team can't see how many owners, stations and bills exist, or whether forecasts are fitting. | 2026-11 onward |
| 5 | CPO | Text dated 2026-08-15 says "chargeMOD is ours — read our own backend, never the app" and that status scraping is only research. Since then `evcs_poller/` captures ChargeMOD (live MQTT feed) and goec (REST, self-renewing token) for real. The page doesn't say so. It also has no place for roaming yet (see `ROAMING_VISIBILITY_PLAN.md`). | 2026-08-19 onward |
| 6 | Progress | The hand-written list in `api/internal/progress.py` stops at 2026-10-03 for most items. It doesn't mention the idle-mode phone worker, the moto as an SSH server, the mobile workflow decisions, the `evcs_poller` captures, or the roaming plan. | 2026-10-03 onward |
| 7 | Overview | Shows health and the poller heartbeat only. Nothing warns about **Neon's free 5 GB monthly transfer cap**, which caused the October 2026 outage. | 2026-10 |

## Stepwise plan

Ordered quick and safe first. Each step ships on its own and changes only the
console, plus a read-only endpoint where noted. No public page, report or owner
page changes.

### Step 1. Text-only fixes — DONE 2026-12-21

Done as planned, plus one backend fix found on the way: the phone-status
summary (`app/domain/vahan/phone_status.py`) still raised "the 02:00 run did
not start" whenever nothing arrived after 02:00, a false alarm in idle mode. It
now warns after **24 hours of silence while the campaign is unfinished**, and
still flags a run that stops reporting mid-run. Both warnings name
`ssh moto worker-ctl status`. Tests updated (`tests/test_vahan_phone_status.py`).
The API field names (`reads_per_night`, `nights`) are kept; only labels changed.
Also widened the gap between the last two columns of the runs table.

Original plan:

- **VAHAN panel** (`Vahan.tsx`): replace the 02:00-window wording and "per
  night / nights left" labels with "per run / runs left". Say plainly that the
  phone works when idle and pauses while in use. Add the `worker-ctl
  status|resume|pause N` commands to the help text.
- **CPO panel** (`Cpo.tsx`): replace the 2026-08-15 note with the current state:
  ChargeMOD and goec are captured in `evcs_poller/` (runs on the PC, writes its
  own SQLite, not yet sent to the website). Keep the "deferred" message for
  `SCRAPER_ENABLED=false`.
- **Glossary**: add "Roaming", "eMSP", "Tie-up" for later steps.

### Step 2. Data panel: list the two missing tables — DONE 2026-12-21

- Add `site_details` and `google_place_cache` entries in
  `api/internal/lookup.py` (the `/lookup/tables` list), with a one-line "what it
  holds" each. (Correction: `google_place_cache` is NOT short-lived. By the
  owner's call of 2026-12-06 its rows never expire; the entry says so.)
- Added two tests in `tests/test_lookup_panel.py`: every model table is
  described, and every described table is a real model table (a missing one
  would break the panel's single count query).

### Step 3. VAHAN phone: show what the worker is doing — DONE 2026-12-21 (server and moto)

What was built (differs from the original plan below in two places):

- Events are `paused` (run frozen: phone in use / no Wi-Fi / battery low),
  `resumed` and `waiting` (no run: battery low, paused by owner, "phone was in
  use - next try 15:20"). The planned `frozen` event became a `waiting` with
  that reason, since the runner's own "ended" already marks the stop.
- The worker reports through a new module, `scripts/vahan_phone_report.py`,
  NOT a flag on the runner: the worker finds the run by matching
  `scripts.vahan_phone_runner` in command lines, and a reporter with that name
  would be frozen, killed or adopted as the run.
- Migration `0028`: widens the event check and adds `battery_pct` (0–100).
- `load()` now also fetches the newest row with campaign data and the newest
  with a battery reading, so a pause doesn't hide progress made before it;
  ties on `received_at` are broken by id.
- New warning: "paused … and no word since" after 30 minutes (the worker
  should resume or stop a paused run within ~10), meaning the worker died with
  the run frozen.
- Findings below, handled the same day: **2** stall warning ("Stuck at
  1756/1760 since … (3 runs, +0)", from 3 finished runs in a row with no
  progress); **3** the worker reports its state once at startup, so the hourly
  Motorola kill leaves no stale "progress"/"paused" behind; **4** waiting text
  reads "battery 12% (needs 15%)"; **5** runner reports now carry
  `campaign_snapshot` (column added to 0028), and the panel shows "campaign
  complete · not yet loaded" / "· in the database" by checking
  `vahan_monthly_registrations` for that snapshot date. **1** is not code: it
  needs the owner (Space secret + `~/.vahan-status` on the moto).
- Tests: `tests/test_vahan_phone_status.py`, `tests/test_vahan_phone_runner.py`.

**Deploy order (do not change it):**

1. DONE 2026-12-21 (`eaf0328`). Owner approves the commit; push so the HF Space deploys and runs migration
   0028. Until then the live server refuses the new events (harmless: the
   worker logs "console report … not delivered" and carries on).
2. DONE 2026-12-21 (token on the Space; moto key file present and matching, checked with a refused empty report). Owner sets up the reporting key, finding **1** below: `VAHAN_PHONE_TOKEN`
   as a Space secret, and `~/.vahan-status` (mode 600) on the moto. Without
   it every report is a silent no-op, the new ones included.
3. DONE 2026-12-21 21:45: clone pulled to eaf0328, the three files copied to bundle and ~/vahan (one md5 each), worker restarted (new pid adopted the running run 24814 unfrozen), and a `resumed` report from the moto returned 2xx, which proves migration 0028 is live. On the moto, copy the files exactly as finding **6** says (bundle AND
   `~/vahan/scripts/`, `worker.sh` to `~/worker.sh` and `bundle/scripts/phone/`;
   check md5s), then restart the worker as it says - not mid-office unless
   frozen. The new worker reports "waiting: worker restarted …" at startup,
   which is the first sign it works.
4. Check: lock the phone, wait 2 minutes, unlock it - the VAHAN panel should
   show "paused: phone in use" with the battery.

Original plan:

- Phone side (`scripts/phone/worker.sh` / `vahan_phone_runner.py`): send three
  more events to the existing `/vahan/phone-status` feed: `paused` (screen on),
  `waiting` (battery below 15% or no Wi-Fi) and `frozen` (stopped after
  10 minutes, retry in 1 hour). Battery level goes along as a number.
- Backend (`vahan_phone.py`): accept the new event names. Older phones that only
  send the four current events keep working.
- Frontend: a status line, for example "Paused: phone in use since 14:20" or
  "Waiting: battery 12%". A silence warning stays, but is based on time since
  the last message, not on a night window.
- Needs one phone deploy over `ssh moto`. VAHAN rules still apply: nothing here
  runs VAHAN on the laptop.

**Findings from 2026-12-21 that Step 3 must handle** (from the VAHAN session
that fixed the 448 and 1756 stalls, commits 5c5c505 and 99b811c):

1. **The phone has never reported anything.** `vahan_phone_status` in Neon is
   empty: the moto has no `~/.vahan-status` (the `URL=` / `TOKEN=` file
   `StatusReporter` reads), so every report is a silent no-op. The VAHAN panel
   has shown nothing since it was built. Step 3 is only visible once:
   (a) `VAHAN_PHONE_TOKEN` is set as a Space secret (check; owner adds it), and
   (b) `~/.vahan-status` exists on the moto, mode 600, with
   `URL=https://talk-to-nitara.hf.space/api/internal/vahan/phone-report` and the same
   token. The owner pastes the token; never put it in chat or a repo.
   Then send one test event and see it in the panel.
2. **Stall warning, not only a silence warning.** Both stalls today were loud,
   not silent: the runner started every ~30 min and ended "+0" for 33 h
   (stuck at 448) and ~6 h (stuck at 1756). A silence check misses that. Warn
   when **`done` has not moved across 3 or more ended runs** while the campaign
   is unfinished: "Stuck at 1756/1760 since 14:46 (8 runs, +0), check cron.log".
3. **Hourly Motorola kill is normal, not an alarm.** SmartBackground kills the
   whole Termux UID at about xx:00 every hour (locking Termux in Recents did not
   stop it). The watchdog restarts the worker at about xx:04–xx:10, and a
   running VAHAN dies with it and restarts from its journal. So expect a
   5–10 min gap every hour; the silence warning must allow well over an hour.
   After a kill the last event may be a stale `paused`: have the worker send
   its current state once at startup.
4. **Battery threshold is 15%** (`MIN_BATT=15`, owner 2026-12-21), already in
   `worker.sh`. The `waiting` text should say "battery 12% (needs 15%)".
5. **Campaign complete is a state of its own.** After 1760/1760 the phone says
   "plug into the laptop to load Neon". Show "Complete, not yet in Neon" until
   rows exist in `vahan_monthly_registrations` with the campaign's
   `snapshot_date`, then "Complete, in Neon". (The 2026-11 backfill was
   uploaded 2026-12-21 via `scripts.vahan_from_phone --no-pull --write` after
   an scp copy; adb was not connected.)
6. **Deploy note:** the worker copies `vahan_phone_runner.py` and
   `vahan_phone_report.py` from `/sdcard/Download/vahan/bundle/scripts/`, so
   put both there AND in `~/vahan/scripts/`, `worker.sh` to `~/worker.sh` and
   `bundle/scripts/phone/`, then restart the worker (kill the pid in
   `~/.worker.pid`, run `~/vahan-keepalive.sh`). Check md5s. Don't restart while
   `pgrep -f scripts.scrape_vahan` shows a scrape mid-office unless it is
   frozen; it resumes from the journal anyway.

### Step 4. New "Jobs" panel for background runs — DONE 2026-12-21 (`e60b782`)

Done as planned: `app/domain/refresh/status.py` (pure folds + the loader),
`api/internal/jobs.py`, `console/Jobs.tsx` under Explain next to Data. The
schedule helpers moved from `workers/data_refresh.py` to
`app/domain/refresh/schedule.py` so the worker and the panel share one
definition (the worker re-imports them). The events query selects only
`job, period, attempt, outcome, observed_at` and three payload keys via `->>`;
a test compiles it for Postgres and fails if `archive` or the whole `payload`
appears. Checked read-only against Neon 2026-12-21: 40 events read; both weekly
jobs "done this period"; freshness matches the table below (CEA stale, newest
report month 2026-03; VAHAN yearly stale; Pulse "source is gone"; live status
"no data"). Tests: `tests/test_jobs_panel.py` (20).


- New endpoint `GET /api/internal/jobs`, a short handler that reads the latest
  rows of `data_refresh_events` for each job: station refresh, CEA, phone station
  scrape, VAHAN server smoke.
- New panel `/console/jobs` under the Data group: one row per job with last
  success, last failure and its reason, next due time, and attempts used this
  week. A red row when a weekly job missed its week.
- Read-only. No "run now" button in this step.
- **Never select `data_refresh_events.archive`** (or `select *`). Each row holds a
  zip of several MB; one careless `select * ... limit 12` on 2026-12-21 read
  about 40 MB of Neon's 5 GB monthly transfer. Select `id, job, period, attempt,
  outcome, observed_at` and only the small `payload` keys you need.
- **Also show data freshness per source** (found 2026-12-21; "succeeded" is
  not the same as "fresh"):

  | Source | Latest in Neon (2026-12-21) | Note |
  |---|---|---|
  | goec, zeon, Open Charge Map (`competitor_stations`) | 19 Dec | fine, weekly |
  | Pulse | 29 Sep | upstream API disabled; frozen |
  | Tata Power | 29 Sep | not refreshed since |
  | Combined `stations` / `chargers` (2,858 / 7,280) | 30 Sep | per-operator listings refresh weekly, the combined list does not |
  | CEA (`cea_ev_consumption`) | 3 Oct | job succeeds weekly with "already_stored"; CEA's newest PDF is Jan 2026 |
  | VAHAN yearly / monthly | 18 Aug / none | 2026-11 backfill (snapshot 2026-11-11) being loaded 2026-12-21 |
  | Live connector status (`charger_status_events`, `poll_raw_payloads`) | never (0 rows) | `evcs_poller` on the moto waits for env files; writes SQLite, not Neon |

  One row per source: last fetch, expected cadence, and a stale flag when it
  is overdue or upstream is known dead.
- Regenerate `frontend/src/api/schema.d.ts`.

### Step 5. New "Owners" panel (counts and health, not personal data) — DONE 2026-12-21 (`e60b782`)

Built as `app/domain/owner/console_summary.py`, `api/internal/owner_console.py`
(`no-store`, like the owner routes) and `console/Owners.tsx` under Output next to
Customer details (there is no "Customers" group). Two changes from the plan:
- **No "fitted / powell / failed" split**: owner forecasts are `owner_peer_v0`, a
  fixed curve with nothing fitted, and the table stores no fit result (powell
  belongs to the separate analytics model, `owner_mixed`). The panel shows
  forecasts by model version, plus a band check instead: of the forecasts whose
  month now has a bill, how many bills landed inside P10–P90 (about 80% expected).
- **State, not district**: stricter than "at most a district". No station id
  either; only counts.
The consent count was dropped: `consent_aggregate` is required by a check
constraint, so it always equals the station count. A test records every SQL
statement and fails if it reads a phone, name, address, coordinate or image
bytes. Live check (read-only) 2026-12-21: 1 account, 0 stations. A GROUP BY that
passed on SQLite failed on Postgres and was fixed before this note. Tests:
`tests/test_owners_panel.py` (6).


- New endpoint `GET /api/internal/owners/summary`: counts of owner accounts,
  stations, bills (typed vs image), consents, and forecasts by fit result
  (fitted / fell back to powell / failed) for the last 30 days.
- No phone numbers or names. The rules in `owner_privacy.py` apply. At most a
  station id and district.
- Panel `/console/owners` under the Customers group, next to Reports and
  Customer details.

### Step 6. Neon transfer warning on Overview — DONE 2026-12-21 (`93cc0c8`, `288d335`)

**Owner's decision 2026-12-21: the rough in-app estimate, no Neon API key.**
Built as `app/metering/db_transfer.py`, hooked into the engine in `app/db.py`:
after every query it estimates the result's size from the result psycopg
already holds (up to 64 rows measured, the rest extrapolated, plus protocol
framing), adds ~6 kB per new connection (TLS + startup), and every ~10 minutes
writes one row per process to the new append-only table `db_transfer_samples`
(migration 0029). It writes only right after a query of its own, so it never
wakes a suspended database, and whatever is left is written at exit. Off on
SQLite, under pytest and with `DB_TRANSFER_METER=off`; a failure inside it can
never break a query. `GET /api/internal/db-transfer` sums the month; the
Overview shows used vs 5 GB, the whole month at the current rate, the biggest
processes, and a warning from 70% (used or projected). It cannot see psql, the
Neon console, backups or the content factory, so Neon's real figure is higher;
the panel says so. Checked against Neon read-only: a real psycopg cursor gives
27 rows → 2,407 bytes estimated (1,810 of data + framing). Tests:
`tests/test_db_transfer.py` (20). The "Stale data layers — not built" row on
the Overview now links to Jobs.


- Show the month's database transfer use against the 5 GB cap, with a warning
  from 70%.
- **Owner decision needed:** reading the real figure needs a Neon API key stored
  as a Space secret. The other option is a rough in-app estimate, which is
  weaker. Neon's API is free, but per `AGENTS.md` rule 10 any metered outside
  call must be counted in `api_usage_events`.

### Step 7. Progress list catch-up — DONE 2026-12-21 (`e60b782`)

Milestones now carry an optional `when` date, shown on the panel. Added:
console catch-up (partial), roaming (not started; owner approves), mobile
workflow (partial: P3 worker live, push and copy not built), moto as server, live
status via evcs_poller (partial: outside the app, nothing in Neon), 43 checks,
customer details links. The stale "4.1 phone" queue item that still said "plug
the phone in by USB" is replaced by a done item with the 1760/1760 backfill and
the three stall fixes. The VAHAN data item no longer calls the phone "next".
A test pins the dates and the missing USB step.


- Add or tick items in `api/internal/progress.py` for: 43 factors (done),
  customer details links (done), idle-mode phone worker (done), moto as SSH
  server (done), mobile workflow (planned, `phone_server/MOBILE_WORKFLOW.md`),
  `evcs_poller` captures (done outside the app), roaming visibility (planned,
  `ROAMING_VISIBILITY_PLAN.md`), console update (this plan), VAHAN 2026-11
  backfill complete 1760/1760 on the moto and loaded into Neon (2026-12-21;
  three stall fixes: LALGUDI label 12-19, double-space names 5c5c505,
  state-wide journal key 99b811c).
- Each entry gets its date, so the panel shows when things happened.

### Step 8. Roaming section (after the roaming plan's Steps 1–5)

- This is Step 6 of `ROAMING_VISIBILITY_PLAN.md`: a grid of chargers against
  apps, the change log, the review queue and the "re-check" button. Listed here
  so the two plans stay in step.

## Checks for every step

- `npm run lint`, `npm run test` and `npm run typecheck` in `frontend/`.
- `uv run pytest` for backend changes. When an endpoint changes, re-export
  `openapi.json` (`app/export_openapi.py`) and run `npm run api:generate`,
  because CI fails on a stale `schema.d.ts`.
- Open the changed panel in the local app and look at it before calling it done.
- Commit only when the owner asks, and only from `app/`.
