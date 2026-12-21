# Progress and hand-off: console update and roaming visibility

Saved 2026-12-21 (evening). Pick up from here. A copy is in the app repo at
`app/docs/ROAMING_PROGRESS.md` so a cloud session (phone) can read it; this
root copy is the main one. The full plans are `CONSOLE_UPDATE_PLAN.md` and
`ROAMING_VISIBILITY_PLAN.md` in this folder (not in git).

## Done today (all pushed to `main`, CI green, live on the Space)

| Commit | What |
|---|---|
| `eaf0328` | Console Steps 1-3: VAHAN phone worker state, CPO and Data panels caught up |
| `e60b782` | Console Steps 4, 5, 7: Jobs panel (job runs + data freshness), Owners panel (counts only), dated Progress list |
| `93cc0c8`, `288d335` | Console Step 6: rough in-app estimate of Neon's monthly transfer on the Overview (owner chose this over a Neon API key) |
| `25b8033` | Roaming Steps 0-2 and 4: app registry (all apps off), migration 0030 (4 empty tables), matcher, labels |
| this commit | Each roaming app's terms recorded; apps whose terms forbid collection pinned off by a test; warning in `CPO_SOURCES.md` |

Console plan: Steps 1-7 done. Step 8 (roaming section in the console) waits for
the roaming sweep.

## Roaming: where it stands

- **Built:** `app/domain/roaming/apps.py` (registry), `match.py` (is this listing
  our charger?), `changes.py` (labels + change log), `app/models/roaming.py`,
  migration 0030 (`roaming_targets` with `kind` prospect/customer,
  `roaming_agreements`, `roaming_sweeps`, `roaming_sightings`). 25 tests in
  `tests/test_roaming.py`.
- **Matcher tested on real data** (OCM's 297 chargeMOD stations vs Pulse,
  read-only): all 3 true pairs found as strong (66-88 m apart in the two feeds),
  7 sent to review, no false match. 47 of Pulse's 57 chargeMOD stations are not
  in OCM at all.
- **Nothing runs.** No sweep exists, no app is switched on, the tables are empty.

## Owner's choices so far (2026-12-21)

- Watch **prospects now** (every chargeMOD station we hold, `kind = prospect`)
  and **owner-portal stations later** (needs a "which app is your charger on?"
  question in owner sign-up).
- Look in the already-collected feeds **and research** Statiq, Kazam,
  ElectricPe, Bolt.Earth, Jio-bp.
- Claude drafts each app's terms note; **the owner approves every app**.

## What the terms said (read 2026-12-21)

| App | Terms | Usable? |
|---|---|---|
| Open Charge Map | CC BY 4.0; show a credit line to the end user | yes |
| GO EC | bans automated collection (terms 2026-11-24); robots.txt blocks `/api/` | no, without written permission |
| Zeon | bans systematic retrieval and automated use | no, without written permission |
| Statiq | bans robots/scrapers; stations only in the app | no |
| Jio-bp | bans robots, manual copying and commercial reuse | no |
| Bolt.Earth | no ban; claims database rights; sells a "Discovery API" | through that API only |
| Kazam | not read (site moved to kazam.energy); has an integration programme | ask to join |
| ElectricPe | no terms page found; website now sells scooters | unknown |

**Appium (asked 2026-12-21):** possible, but it does not change the answer - GO
EC's and Jio-bp's bans cover the app too, and an Appium script is "automated
means". Fine for chargeMOD's own app (no terms question) and for any app that
gives written permission.

**Live-site issue found:** the weekly `stations_weekly` job has read GO EC's and
Zeon's `/api/` feeds since August; their current terms appear to forbid it.
Not changed - owner decision below.

## Decisions waiting for the owner

1. **GO EC and Zeon feeds in the weekly job**
   - A (recommended): keep running, write to both today asking for permission
     for a weekly read; stop if either says no or has not answered in a few weeks.
   - B: stop reading both now (small change; stored data kept; Jobs panel will
     show them going stale).
   - C: change nothing.
2. **Where roaming data comes from**
   - A (recommended): chargeMOD's own partner list and each charger's
     `publish_allowed_to` (plan Step 8, moved first). Needs someone at chargeMOD.
   - B: ask the partners (Kazam programme, Bolt.Earth Discovery API, permission
     from Statiq, GO EC, Zeon).
   - C: Open Charge Map only for now (allowed; thin - a map, not a payment app).
3. **Build the sweep now** around chargeMOD's own app + Open Charge Map, plus
   monthly **manual checks** of partner apps for a few customer chargers (a
   person looking a charger up as an ordinary user; not Jio-bp)? Claude's
   suggestion: yes, so the pipeline and console work before partner data arrives.

## Next steps once decided

1. Owner answers 1-3 above. Claude can draft the permission emails (never sends).
2. Step 3, the sweep: OCM via the inventory rows (needs OCM switched on with an
   attribution line), chargeMOD via evcs_poller CSV, manual checks as a third
   source. Behind `ROAMING_SWEEP_ENABLED=false`.
3. Seed prospects: one `roaming_targets` row per chargeMOD station we hold.
4. Step 5 API + console Step 8 (roaming grid, change log, review queue).
5. Owner portal: "which app is your charger on?" in sign-up, then auto-watch.

## Rules that still apply

- Never run, schedule or trigger VAHAN scraping on the laptop.
- Commit and push only from `app/`, only when the owner asks. Pushing `main`
  deploys to the Hugging Face Space.
- Neon's free plan: 5 GB transfer a month. Never select archive/blob columns;
  never `select *` on big tables. The Overview now shows the month's estimate.
- An app whose terms forbid collection stays off, Appium included.
