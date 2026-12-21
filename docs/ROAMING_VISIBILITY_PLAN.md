> Copy of `D:\chargeworthy\ROAMING_VISIBILITY_PLAN.md` (outside git), committed 2026-12-21 so a phone or cloud session can read it. Whichever copy you edit, bring the other in step (the laptop copies it back after `git pull`).

# Roaming visibility plan: which apps show a customer's charger

Written 2026-12-21. Status: **Steps 0, 1, 2 and 4 built 2026-12-21 (owner said
"start the roaming plan"), committed `25b8033` and live (empty tables). Terms notes added 2026-12-21, not committed. Nothing runs:
every app is switched off and no sweep exists. Next: Step 3, the sweep.**
Applies to `app/` (read `app/AGENTS.md` before changing anything there) and to
`evcs_poller/` for apps that need a login.

## The goal

A customer's charger runs on their CPO's app (for example chargeMOD). Through
OCPI roaming tie-ups it can also show in other apps: goec, Tata EZ, Statiq,
Kazam, Pulse and others. Tie-ups get added and dropped over time, and a partner
with a tie-up may still choose not to show the charger. More apps means more
drivers can find the charger, so this is a CPO service we can offer and prove.

The feature answers, per customer charger: **which apps show it right now, which
should show it but don't, and what changed since last time.**

## Most of what this needs is already in the code

- **`competitor_stations`** stores every station once per app it was seen in.
  `app/PLAN.md:63` already says to keep these duplicates because "it maps the
  roaming graph". This feature is that graph, made visible.
- **`app/domain/cpo/identity.py`** works out the real operator behind a listing.
  If goec shows a chargeMOD charger, the listing says "chargeMOD", not goec.
  That is exactly the signal needed.
- **`app/workers/data_refresh.py`** already runs a weekly sweep (Sunday 03:00
  IST) and archives every raw response.
- **`scripts/refresh_stations.py --csv`** can take a station list made on the PC
  or phone. Apps that need a login (goec's app API, ChargeMOD) can feed in this way.
- **`app/domain/polling/sources.py`** has the two-lock rule: nobody reads an app
  until a person has checked its terms and switched it on.

## Live check or during scraping?

**Do it during the scheduled sweep, plus a manual "re-check" button in the
console. Never live-check when a customer opens a page.**

| | Scheduled sweep (chosen) | Live check on page view |
|---|---|---|
| How often tie-ups change | Over weeks, so weekly or daily is enough | Overkill |
| Cost | One bulk request per app covers every customer | One request per app per customer per view |
| History of added and removed | Built in: each sweep is a snapshot | Nothing stored |
| Blocking risk | Low, at a polite pace | High: the server sits on a datacenter IP (the VAHAN lesson), and app login tokens would have to live on the server |
| Hugging Face Space | Already handled by the wake-up logic | Fails while the Space is asleep |

The "re-check now" button is for the team, never for customers. It runs the
same sweep code for one charger and one app and writes the same rows.

## Stepwise plan

Each step can ship on its own. Everything sits behind a new flag,
`ROAMING_SWEEP_ENABLED=false`, kept separate from `SCRAPER_ENABLED`. Nothing
that exists today changes how it behaves.

### Step 0. Decide the words and the apps — BUILT 2026-12-21

Built as `app/domain/roaming/apps.py`. **Change from the plan: the apps are a
code registry, not a `roaming_apps` table**, because `domain/polling/sources.py`
says switching a source on must be a reviewable diff, not an inserted row.
Every app starts **off**; switching one on needs its terms URL and note written
down, or the registry refuses it. Each app records how it is read (`inventory`
= reuse the weekly job's `competitor_stations` rows, `csv` = evcs_poller
export, `none`) and whether it **relabels** roamed chargers with its own brand
(GO EC names all 583 stations "GO EC"; Pulse keeps 30+ networks' names). Two
labels added beside the plan's: **Needs review** and **Not listed** (no tie-up,
never seen).


- Pick the apps to watch: goec, Tata EZ, Statiq, Kazam, Pulse, ElectricPe,
  Bolt.Earth, Jio-bp. Each one goes through the two locks in `sources.py`.
- Leave out Google Maps: its terms forbid storing the data.
- Each charger gets one of four labels for each app:
  - **Listed**: a tie-up is on record and we see the charger in the app.
  - **Tie-up, not showing**: the partner has a tie-up but doesn't share the charger.
  - **Showing, no tie-up on record**: often roaming through a hub.
  - **Removed**: it used to show, and now it doesn't.
  - (Plus **Not checked** when that app's sweep failed. It is never shown as "not listed".)

**Owner's choices 2026-12-21:** watch prospects now (every chargeMOD station
we hold, `kind = prospect`) and owner-portal stations later; the already-
collected feeds plus research into Statiq, Kazam, ElectricPe, Bolt.Earth and
Jio-bp; Claude drafts each app's terms note and the owner approves each.

**Terms read 2026-12-21 - this blocks the "already-collected feeds" route:**

| App | Terms say | Route |
|---|---|---|
| Open Charge Map | CC BY 4.0, attribution shown to the end user | **usable** |
| GO EC | forbids systematic retrieval and any scraper (terms dated 2026-11-24); robots.txt `Disallow: /api/` | written permission |
| Zeon | forbids systematic retrieval and automated use | written permission |
| Statiq | forbids robots/scrapers; stations only in the app | ask (support@statiq.in) |
| Jio-bp | forbids robots and commercial reuse; stations only in the app | ask, or via a partner |
| Bolt.Earth | no automated-access clause; claims database rights | its paid Discovery API |
| Kazam | not read (site moved to kazam.energy) | its integration programme (UBC/Beckn) |
| ElectricPe | no terms page found; robots.txt `Disallow: /api/` | in-app terms only |

The live weekly inventory job fetches GO EC's and Zeon's `/api/` feeds today,
which their current terms appear to forbid - an owner decision, flagged, not
changed. Every roaming app stays off; the notes are in `apps.py`.

### Step 1. Database — BUILT 2026-12-21 (migration 0030)

`roaming_targets` (the watch list of customer chargers: place, home app,
network, plugs, OCPI EVSE ids, optional links to `stations` and
`owner_stations`), `roaming_agreements`, `roaming_sweeps` and
`roaming_sightings`. **Two tables added to the plan's list:** targets (nothing
marked which chargers are our customers') and sweeps (one row per app per
sweep, so "not checked" and "two complete sweeps in a row" can be told
apart). No `roaming_apps` table (see Step 0).


- `roaming_apps`: each app, the company behind it, how we read it, and whether
  it is switched on.
- `roaming_agreements`: the tie-ups we declare. Each has start and end dates. A
  change adds a new row instead of editing an old one.
- `roaming_sightings`: one row per sweep, per app, per customer charger. It
  records seen / not seen / not checked, how the match was made, and a link to
  the archived raw response. Rows are only ever added (append-only, like the
  other event tables in `AGENTS.md` constraint 3).
- `competitor_stations` stays untouched. It is a cache that gets overwritten,
  so it can't hold history; that is why sightings need their own table.

### Step 2. Matcher — BUILT 2026-12-21 (`app/domain/roaming/match.py`)

**Changed from the table below after testing on real data** (OCM's 297
chargeMOD stations as stand-in customers, against Pulse and GO EC, read-only):
the same charger sits 66-88 m apart in two feeds, sometimes ~180 m, while two
different chargeMOD stations sat 25 m apart. Final rules: exact EVSE id;
**strong** = our network named + same plugs within 30 m, or within 100 m when
the name agrees too; **probable** = same plugs within 30 m on an app that names
nobody, same name within 100 m, or same name + our network named within 250 m;
an operator name nobody can place ("HPCL eCharge", "Electrasaur") only ever
reaches review; a different known network never matches. Names are compared
with network names dropped as whole phrases and filler ("EVCS", "fast")
ignored. Result on that sample: all 3 true Pulse pairs **strong** (66, 87,
88 m), 7 to review (mostly OCM saying chargeMOD where Pulse names another
network - exactly what a person should look at), no false match. Also found:
47 of Pulse's 57 chargeMOD stations are not in OCM at all, so OCM is an
incomplete list of chargeMOD's network.


Match levels, strongest first:

| Level | Rule |
|---|---|
| exact EVSE id | the OCPI id, for example `IN*CMD*…` |
| strong | within 30 m, the same operator, and the same connector and power set |
| probable | within 100 m and the name matches |
| unresolved | sent to a review queue in the console |

No silent fuzzy merging, following the same rule as `identity.py`. Unit tests,
including the required test for missing data.

### Step 3. Sweep job (`app/scripts/roaming_sweep.py`)

- Runs straight after the weekly inventory refresh, behind the flag.
- Public web feeds run on the server.
- Apps that need a login run in `evcs_poller` on the PC or the moto, export a
  CSV, and come in through the existing `--csv` path.
- **Safety rule:** if an app's fetch failed or came back partial, record
  "not checked", never "not listed".

### Step 4. Change detection — BUILT 2026-12-21 (`app/domain/roaming/changes.py`)

As planned, plus: a failed/partial sweep reads "not checked" with the last
known label beside it; one miss keeps the label and flags it; the charger's own
app needs no tie-up; a tie-up row for one charger overrides the network-wide
row (so "except this charger" is one extra row). Tests: `tests/test_roaming.py`
(24).


- A charger counts as **Removed** only after two complete sweeps in a row
  without it. It counts as **Listed again** when it comes back.
- Declared tie-ups are compared against what we actually saw, which produces
  the labels from Step 0.

### Step 5. API (`app/api/internal/roaming.py`, short handlers)

- Two endpoints: a network-wide grid for the console, and a per-station view
  for the owner portal.
- Regenerate `frontend/src/api/schema.d.ts`.
- `api/v1/` stays unchanged for now. Partners rely on it.

### Step 6. Console

- A **Roaming** section on the CPO page, or a new `/console/roaming` tab.
- Shows a grid of chargers against apps, a change log ("Charger X dropped off
  Statiq on 14 Jan"), the review queue, and the "re-check" button.

### Step 7. Customer view

- On `/owner/station/:id`, a card: "Drivers can find your charger in 4 apps",
  with when each was last checked and which apps are missing.
- Also the selling point for our CPO services ("more apps, more customers").

### Step 8. Later: direct OCPI from chargeMOD's own system

- The **declared** list can fill itself from chargeMOD's OCPI partner list and
  each location's `publish_allowed_to` field.
- The strongest proof of "more apps means more customers" is chargeMOD's session
  records (OCPI CDRs). They show which partner app brought each charging
  session, so we can count sessions per app instead of claiming them.

## Things to watch

- Don't promise customers rupee figures from app counts. `AGENTS.md` forbids any
  financial number that doesn't come from `roi_engine`. Show counts, and later
  sessions per app.
- Reading an app's station list is lighter than polling live status, but each
  app still needs its terms checked before it is switched on.
- Assumption to confirm with the owner: "the CPO page" means the console CPO
  page, and customers see this on their owner station page.
