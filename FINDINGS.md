# FINDINGS

## VAHAN: two office readings that are wrong — 2026-12-25

- **Chidambaram RTO (TN544), December reading.** 17,939 EVs for January-October 2026
  against 680 in the November reading; every other office is unchanged. Most likely
  the EV filter did not apply to that one read. It inflates Cuddalore district and
  Tamil Nadu. `scripts/vahan_from_phone.py` now refuses a load when an office's
  finished months change this much.
- **Erode is probably counted twice.** The dashboard lists "ERODE" and
  "ERODE RTO - TN33" with identical numbers in all four years. Not corrected: it needs
  a person to confirm they are one office. The loader now warns about such twins.

## First measured forecast, `usage_v1` — 2026-12-24

Customer reports can now carry a range read from what running chargers sold,
instead of the `synthetic_v0` formula. What to know before trusting or changing it:

- **The fitted numbers are not in this repository.** They live in `demand_models`
  (migration 0031, append-only). `scripts/fit_usage_model.py` makes them from
  git-ignored files and refuses to store a fit that fails its own test.
- **It depends on charger size only.** Road, junction, amenity, competitor and
  EV-count checks were each tested on areas held out of the fit, and none lowered
  the error. They are printed as evidence and labelled "checked only". Retest them
  when there are more stations; do not switch one on because it sounds right.
- **It means "if the charger is kept running".** Chargers that had mostly stopped
  selling were left out, not filled in, and every report prints how many. Nobody
  yet knows why they stopped, so **no measured report may say BUILD**.
- **Kerala only.** Elsewhere the range is labelled "not tested here".
- **One charger box, 30 or 60 kW.** Other sizes are refused, not estimated.
- **Reports are made by hand:** `scripts/customer_report.py draft`, read it, then
  `publish`. The free result still shows breakeven only.
- **goec and Zeon feeds are paused** until those operators agree.
- **Tariffs:** a measured report picks the low- or high-tension EV tariff by load.
  The free result still takes the newest order whichever it is, so the two can
  differ slightly. Electricity duty is still 0 and unconfirmed against a real bill.

## Initial stage: owner-uploaded bills only — 2026-09-30

Status scraping (charger status polled from CPO apps) is **deferred**; see
`OVERVIEW.md`, "Later stage: status scraping". Anything below that waits on the
poller waits on that later stage, not on a missing authorisation. The owner flow
that replaces it is PLAN Part O. What that flow does **not** yet have, so a ticked
box there is not read as more than it is:

- **Owner sign-in is a mobile number and a password (migration 0019).** The number
  is **not verified** - nothing proves the person owns it - so it is only a login
  name, and anyone can register a number first. There is **no password reset and
  no forgot-password**: a forgotten password locks the owner out of their account
  (they can only start again with another number). Passwords are scrypt-hashed;
  login is throttled per address and per number (10 tries / 15 minutes). A
  one-time-code method (`OtpProvider`, `DevStubOtp` in `domain/owner/otp.py`) is
  kept for later and nothing calls it; when it lands it should also verify the
  number and provide reset.
- **Bill extraction is manual.** `ManualExtractor` proposes nothing; the owner types
  the fields beside the image. No OCR has been evaluated.
- **Retention and erasure (DPDP), migration 0018.** An owner can delete one bill
  image, or all their data (phone number, stations, bills, images, forecasts) from
  the station page (`DELETE /owner/me`). Bill images expire after 365 days (the
  confirmed figures stay) and an account with no sign-in for 730 days is erased;
  `scripts/purge_owner_data.py` applies both and `deploy/start.sh` runs it daily.
  Both periods are settings (`OWNER_BILL_IMAGE_RETENTION_DAYS`,
  `OWNER_INACTIVE_PURGE_DAYS`) and are **defaults chosen by the engineer, not by
  counsel** - a human should confirm them. The upload screen's "12 months" is
  written text and must be changed with the setting. Erasing a row is final: it is
  not in any backup-aware scheme here, and Neon's own backups are out of scope.
- **Phone numbers are stored in full** (owner's decision), shown to the browser
  masked (last four digits), and erased with the account. They are not encrypted
  at rest by the application; restrict who can read the `owner_accounts` column.
- **Peer cohort is the state, the consent text says "district averages".** The
  comparison uses same charger type, similar age (±3 months) and same state, with
  a floor of 10 stations. The consent wording was given verbatim; whether a
  state-level cohort honours "district averages" is a wording decision for a human.
- **The peer curve is `owner_peer_v0`**, an assumption, not a fit (see
  `app/domain/owner/forecast.py`). It is stamped on every stored forecast.
- **The owner pages were verified through the API tests and the type-checker, not in
  a browser** (the browser extension was not connected). Layout on a mid-range
  Android phone, the map pin and the chart are unchecked by eye.


## Station inventory refresh — 2026-09-30

User-requested combined scrape saved 2,101 resolved source records to the
existing `competitor_stations` cache; a read-back query on the run's exact
`fetched_at` verified the count. All 2,103 exported records and raw response
captures are in `data/station_inventory/20260930T095820Z-07fbc1ad/`, with separate
state/CPO CSVs. 18 canonical CPOs observed; source overlap remains explicit.
Two points were retained for geography review and excluded from database writes.

Strategy and repeat command: [STATION_PIPELINE.md](STATION_PIPELINE.md), linked
from `CPO_SOURCES.md`. OCM, GoEC and Zeon succeeded. Optional OSM fetch returned
HTTP 406; a documented public mirror timed out. The official NCR subregion GIS
service timed out: default scope remains five states + Delhi UT, and an optional
`delhincr` run refuses to proceed without all four official geometries. No claim
of exhaustive CPO/station coverage or live status; direct-feed gaps remain listed.
Cache writes are bulk upserts in a single transaction. No append-only table was
changed; no source was enabled in the availability-polling registry.

**What this is.** `PLAN.md` says what to build. This says what we **learned while
building it** — every blocker, every decision made under uncertainty, every gap
between what a checkbox claims and what is actually verified, and everything
that only a human can close.

Read it before picking up any part. A tick in `PLAN.md` means the code exists;
a line here tells you what it does *not* cover.

**Last updated:** 2026-08-12, after PART 1.5.
**Repo state at that point:** 278 tests green · ruff/format/mypy/import-linter
clean · `alembic check` clean at revision `0008` · frontend tsc/prettier/vitest
clean, builds.

**Legend** — `🚫 BLOCKED` cannot proceed · `👤 HUMAN` no code can close it ·
`⚠️ GAP` shipped but incompletely verified · `🧭 DECISION` settled, do not
relitigate without a reason · `🐛 FOUND` a real defect caught and fixed.

---

## 1. Blockers — nothing downstream moves until these clear

### ✅ B1 · ~~Self-hosted Nominatim~~ — CLOSED 2026-08-15, differently than planned
*Was blocking: 1.3 live behaviour · all six Part 1 exit criteria · any real 1.5 site*

Closed by pointing `NOMINATIM_URL` at the **public instance**
(`nominatim.openstreetmap.org`) instead of self-hosting. At hundreds of
reports/month this sits comfortably inside its usage policy; the identifying
User-Agent and the 1 req/s throttle are enforced **in code**
(`providers/nominatim.py`), switched on automatically when the URL is the
public host, so no caller has to remember either.

Verified live the same day: selftest **5/5**, and the first real end-to-end
site row exists — "MG Road, Kochi 682035" → Nominatim (PIN match, `high`) →
Ernakulam (555) `contained` → `sites` row, `requests=1`. Second run served
from cache.

Self-hosting is now a parked optimisation (revisit if G.2's public teaser
takes off), not a blocker. The compose profile and disk warning remain in
`docker-compose.yml` for that day. L3–L5 have still never spoken to a live
provider — G1 stands, and D14 below is exactly the class of break it predicts.

### 🚫 B2 · The 200 KL+TN addresses do not exist
*Blocks: all six Part 1 exit criteria, independently of B1*

No CPO source is authorised, so there is no list to draw from. It has to be
assembled by hand or from a public directory.

*Note:* the harness is built and is one command —
`uv run python -m scripts.cascade_batch addresses.csv --out verify.csv --write`.
It runs the cascade **and** 1.4, prints four of six criteria PASS/FAIL, enqueues
misses into L6, measures cost per address from `api_usage_events` rather than
assuming it, and writes an empty `correct_y_n` column for the hand check.

### 🚫 B3 · No authorised polling source
*Blocks: 0.1 producing any data · C.4 measured uptime · 2.3 competitor live status*

The poller is complete and its dead-man's switch is live, but every source ships
`authorised=False`. Two locks are required by design (registry + endpoint), and
only a human can flip the first. Endpoint discovery is also human work (~hours
per app, mitmproxy or devtools).

### 🚫 B4 · Urban/rural layer not loaded
*Blocks: `sites.urban_rural` (1.5) · any urban/rural split downstream*

The one part of 1.2 still open. District-level SHRUG gives an urban *share*;
1.5 needs a **per-point** flag, which wants the Census 2011 town / built-up
layer. Adding it is one more `LayerSpec` in `app/domain/resolution/reference.py`.

---

## 2. 👤 Human-only actions

### Security — outstanding, and the oldest items here

| | Action | Why it matters |
|---|---|---|
| S1 | **Rotate the OpenAI key** found in the old `.env` | It was live, and it belonged to an unrelated Flask project. Removed from the project `.env`; removal is not rotation. |
| S2 | **Rotate the Google API key** from the same file | Same. Live, unrelated project, still valid until rotated. |
| S3 | **Rotate the Neon database password** | It sat in a plaintext file inside a OneDrive-synced folder, i.e. it has been through a third party's storage. |

These are unchanged since they were first raised. Nothing in the codebase can
close them.

### Data and commercial

- **0.2 SERC tariff PDFs** — Kerala, Tamil Nadu, Karnataka, Maharashtra, Delhi,
  Gujarat. EV charging order **and** the general HT/LT schedule, **including
  superseded orders** (a report dated last year must regenerate with last year's
  tariff). One state per evening.
- **0.3 CPO conversations** — two, non-negotiable before Part 7. The question
  that decides the attribution schema is *how they attribute inbound leads*;
  record the answer **verbatim**.
- **1.2 crosswalk sign-off** — 40 rows exist, **all with `verified_by` NULL**.
  Two are fuzzy matches needing judgement (`vizag` / `waltair` →
  "Visakhapatanam"). Nothing in the codebase writes `verified_by`, by design,
  and re-running the matcher will not overwrite a signed row.
- **C.1 price cards** — confirm the Ola and Mappls rates (see ⚠️ G3).
- **Part 1 exit criteria** — 100% hand-verification of 200 districts. Deliberately
  not automatable.

---

## 3. ⚠️ Gaps — shipped, but not verified as far as the tick implies

| | Gap | What would close it |
|---|---|---|
| G1 | **L3–L5 have never called a real provider.** Every paid geocoder is tested against `httpx.MockTransport` only. Response shapes were written from published docs, not observed traffic. | One live call per provider, once keys exist. Watch especially Mappls `copResults` (object vs list) and Ola's `status` vocabulary. |
| G2 | **Mappls auth is assumed.** The configured `api_key` is sent as an OAuth bearer token, which is right for a REST key or an out-of-band token. If we adopt their OAuth flow, the refresh belongs in that module and **outside `meter()`** — a token refresh is not a geocode and must not consume a geocode unit. | Signing a Mappls plan. |
| G3 | **Two of three price cards carry placeholder rates.** Ola (25 paise/call overage) and Mappls (20 paise/call, 10k free) are conservative guesses; only Google's ₹0.44/call (\$5/1,000 at ₹88/USD) is real. `scripts/seed_price_cards` warns on every run. | Confirming against an actual bill. Supersede with a **new card**; never edit the old row. |
| G4 | **Google's free tier is seeded low on purpose** — 10,000 (global Essentials), not the 70,000 an India-billed account gets. Understating the free tier overstates our cost, which is the safe direction. | Confirm the Indian billing entity, then add a new card at 70,000. |
| G5 | **`sites` upsert is not in CI.** The table carries a PostGIS geometry, so it cannot be created on SQLite. All judgement (`combine`, `choose_pincode`) is pure and unit-tested; the round-trip, the generated `geom` and its read-only guarantee are covered by `scripts/resolve_site --selftest`, which needs a database. | Run the selftest after every reference reload. A CI Postgres service would close it properly. |
| G6 | **`npm run lint` is broken** — no eslint config exists at all. Pre-existing; CI does not run it, so nothing is currently failing because of it. | Add a flat config, or remove the script so it stops implying coverage. |
| G7 | **C.2 is partly shipped.** Cost per resolved address and the free-share funnel are live. % of cap, burn-rate projection, the Google-escalation list in the console, and tie/disagreement aggregation are not. | Part C.2 proper. |
| G8 | **Live status reconstruction is designed, not demonstrated.** ② plus `poll_runs` liveness should reconstruct live status exactly without materialising 288 ticks/day. `replay()` is tested; the live status query itself does not exist. | First real polling data (B3). |
| G9 | **Row-count sizing is an estimate.** ~1M rows/day for ②, ~30× for every-observation, resting on ~100k public connectors. The **ratio** is the robust part; the absolute numbers are not measured. | Real volume. |

---

## 4. 🧭 Decisions — settled, with the reason, so they are not relitigated

### Storage and capture

- **Raw archive ① then derived events ②, committed separately.** Capture before
  interpretation. A derivation bug then costs a recompute, not a day of history.
- **Never change-detect at ingest.** Only-on-change straight from the network is
  presence-blind *and* irreversible. Detection is a derivation over ①, replayable
  by `scripts/rederive.py`.
- **Disappearance is derived only from a successful fetch.** One HTTP 500 must
  never append a fleet-wide vanishing to an append-only table. This is the single
  most dangerous failure in the poller design and has a test in both directions.
- **A vanished connector records `unknown`, not `offline`.** We stopped being
  told; we did not learn it went offline.
- **Rejected: the optional hourly heartbeat snapshot.** 2.4M rows/day at 100k
  connectors against a ~1M/day target, for information ②+liveness already carries.
- **Zero events is healthy.** ② is a change log. The console highlights *pages
  archived* and *connectors seen* instead, because those are the numbers that
  must be non-zero on a live source.

### Resolution

- **`ST_Contains`, not `ST_Intersects`.** A point on a shared edge would match two
  districts and trip the overlap refusal; with Contains it matches zero, falls to
  nearest at 0.0 m, and lands in the branch built for it.
- **Boundary ambiguity is "another district within 500 m"**, not "within 500 m of
  any line". A coastline is not a tariff boundary. Cheaper, index-friendly, and it
  hands the report the neighbour's name and state.
- **Overlapping polygons are refused, not arbitrated.** Whichever district were
  chosen would be wrong for half the sites in the overlap.
- **Confidence is `high|medium|low` plus a `reasons` tuple, never a number.** A
  `0.83` implies a calibration nobody has done. One downgrade per doubt, never
  recovers, and a test asserts every downgrade carries a reason.
- **`ogr2ogr` dropped.** The source is GeoParquet, so the loader reads WKB
  directly — one fewer system dependency on the VPS.
- **The cascade stops at the first confident hit.** Calling every level produces
  identical output and a 4× bill, and makes "≥90% without Google" unmeasurable.
- **Escalation triggers on doubt, not on failure alone.** Consequence of the
  above: with strict stop-at-first, two geocoders never both answer, so the >2 km
  rule could never fire. Doubt = the matched PIN contradicts the supplied one, or
  the provider flags a partial match. "No PIN to check against" is deliberately
  **not** doubt — escalating on it would send nearly every address to a paid level.
- **At most two opinions (`MAX_OPINIONS`).** A third costs money to break a tie we
  have already decided goes to a human rather than to a vote.
- **A site records one confidence: the weaker of the cascade's and 1.4's.** They
  are different claims. A Google hit whose PIN matches (high) that lands 3 km
  outside every polygon and resolves by nearest-fallback (low) is a **low**
  confidence site.
- **`sites.geom` is a generated column.** `GENERATED ALWAYS AS ... STORED` from
  lat/lng, so it cannot drift. Postgres refuses direct writes to it — verified.
- **An unresolved address is still a site.** PLAN 1.6's "log the site anyway",
  applied a step earlier. It is a lead, and it is the row L6's answer lands in.
- **One site row per distinct place, with a `requests` counter.** Two customers
  pasting the same address are one site asked about twice; Part 2's context
  features are expensive. The counter is the expansion-roadmap signal.
- **PIN preference is a decision, not a coalesce.** Customer's PIN → the polygon
  at the point *only if exactly one* → the geocoder's own postcode last. Several
  overlapping PIN polygons is India Post's delivery rounds showing through, and
  picking one invents a fact.

### Money and access

- **Three locks before a paid call.** (1) cap-before-boot in `config.py`,
  (2) client-side counter that *refuses* rather than warns, (3) a price card —
  `build_cascade` will not assemble a paid level that cannot be priced.
- **Metering is structural, not remembered.** `build_cascade` is the only place a
  paid geocoder is constructed, and it constructs them wrapped. An unmetered
  provider is not one that skips its row; it is one the cascade cannot reach.
- **A cap writes its own `capped` row.** Otherwise a self-inflicted refusal is
  indistinguishable from a provider outage.
- **Cache hits are priced at the cost they avoided.** That is how "median cascade
  cost per address = ₹0" is evidenced rather than asserted.
- **Guard at the router, not per-endpoint.** A test walks the live OpenAPI schema
  and asserts every non-public `/api/internal` path returns 401, so a panel added
  next month is covered without anyone remembering.
- **Unconfigured means 503, never 200.** "We have not chosen a password" must not
  mean "anyone may read CPO terms".

---

## 5. 🐛 Defects found and fixed — worth remembering, they recur

| | Defect | Root cause |
|---|---|---|
| D1 | Cache-wipe: `update_connector_state(seen=…)` set every seen-but-unchanged connector to `unknown` each cycle | A design error of mine, caught while writing the test. Fixed by deleting `last_seen_at` entirely — which also removed ~100k upserts per cycle. |
| D2 | Flaky security test, ~1 run in 8: `test_a_tampered_session_is_rejected` | **Not** the first diagnosis (that the appended char matched). Base64's final character carries padding bits, so several different characters decode to identical bytes — the "tampered" token was frequently byte-identical, meaning the test asserted a *valid* session was rejected. Replaced with 5 deterministic mutations. A security test that cries wolf gets ignored. |
| D3 | FastAPI returned 422 on every guarded request in tests | The `get_settings` override had `**kwargs`, which FastAPI introspected as query parameters. |
| D4 | Login cookie silently dropped by TestClient | `secure=` was set for `env="test"` over plain http. Now `secure = (env == "prod")`, with an explicit prod-Secure test. |
| D5 | `ST_MakeValid` returned a GeometryCollection, rejected by the MULTIPOLYGON column | Fixed with `ST_Multi(ST_CollectionExtract(…, 3))`. **13 of 819 district features were published invalid** — the repair is now counted, not swallowed. |
| D6 | Pincode parquet carried India Post circle/region/division, not state/district | Columns renamed to `postal_*` so nobody joins a postal circle to a state. |
| D7 | `app/models/__init__.py` was missing a model import | The file's own docstring warns: a model not imported there is a migration that silently does not get written. |
| D8 | `alembic check` was permanently red | Every monthly partition child looks like a table with no model, so autogenerate proposed dropping all 21 — and it would worsen every month until nobody read it. Filtered in `env.py`. |
| D9 | `choose_pincode` reached into `raw["address"]["postcode"]` | Nominatim's shape; would silently return nothing for Ola/Mappls/Google. `GeocodeOutcome` now carries `postcode`, filled by each parser. |
| D10 | A selftest check passed vacuously | With Nominatim down nothing had coordinates, so "geom matches lat/lng" verified nothing. It now places a known point first and fails when there is nothing to check. |
| D11 | Leaflet added 160 kB to the main bundle | The public report would have carried a mapping library so one operator could place pins. Lazy-loaded. |
| D12 | The Lookup panel's step 1 named the **overriding** district, not the one the containment query returned | A trace reconstructed from `Resolution` could not see what a `pin_override` had replaced, so it described a query returning a district that query never saw. `Resolution` now carries `overridden_district`; a test asserts step 1 names Ernakulam while the answer says Thrissur. Exactly the drift the module docstring warns about. |
| D13 | Two console-auth tests passed only while `.env` had no console password | `Settings()` reads `.env` from disk, so "unconfigured console returns 503" was asserting against the developer's machine. Both now pass `_env_file=None`. Found by configuring a console locally — i.e. by the first person to use the feature. |
| D14 | Nominatim's **first real call returned 400** for an address with a PIN | The live API refuses `q` combined with any structured parameter ("cannot be used together with 'q'") — written from docs, never observed, exactly as G1 predicted. Now: structured `postalcode` only when the PIN is all we have; with a text query the PIN stays out of the request and the existing `doubt_about`/1.4 cross-checks do its work. Selftest went 4/5 → 5/5. Budget the same debugging pass for Ola/Mappls/Google's first real calls. |
| D15 | D13's mirror image, caught pre-emptively | Adding `CONSOLE_AUTH_DISABLED=true` to the real `.env` broke two auth tests that read it implicitly — and would later have let real `CHARGEZONE__BASE_URL`/provider keys leak into poller and cascade-assembly tests (a test that assembles a real paid level is a test that spends). Every `Settings(...)` in tests now passes `_env_file=None`. |

---

## 6. Findings by plan part

### PART 0 — Poller
Built and tested; **produces nothing** until B3. Three commits per cycle (run
row → raw pages → derived transitions). A fetch failure is `FAILED` with nothing
derived; a derivation failure is `PARTIAL` with the archive intact. Append-only
enforced by DB `RULES` on `api_usage_events`, `charger_status_events` and
`poll_raw_payloads` — ⚠️ **`TRUNCATE` bypasses rules.** `poll_runs` and
`connector_state` are a ledger and a cache, updated in place deliberately.
*Still open:* VPS deploy, endpoint discovery, rate-limit tuning, 0.2, 0.3.

### PART 1.1–1.2 — Infrastructure and reference layers
Complete except B4. 783 district polygons across all 36 states/UTs (Telangana
and Ladakh included), 19,312 PIN polygons. District polygons carry **LGD codes
natively**, which removed name-matching from the critical path. Provenance per
layer (URL, SHA-256, licence, feature count, fetch time) feeds C.5's data-vintage
row. The overlap audit found **one pair at 1.06 m²** — a shared-edge digitisation
sliver, below the 1000 m² material threshold, reported but not a failure.

### PART 1.3 — Geocoding cascade
All seven levels built. L0–L2 free, L3–L5 metered, L6 queue with a Leaflet panel.
Blocked live by B1; see G1, G2, G3, G4 for what is unverified.
⚠️ Tiles come from `tile.openstreetmap.org`, so the **viewport of an address
under review leaves the building**. Acceptable for an internal console; point
`TILE_URL` at a self-hosted renderer when one exists.

### PART 1.4 — Point-in-polygon
Complete and verified live. Selftest 9/9. Walayar on NH-544 → Palakkad,
`medium`, neighbour **Coimbatore (Tamil Nadu) at 87 m** — two SERCs, exactly the
case the ambiguity flag exists for. PIN override verified: Kochi coordinates +
PIN 680001 → Thrissur, `low`.

### PART 1.5 — `sites`
Complete except the two deliberate NULLs (`urban_rural` → B4, `data_tier` → 1.6)
and G5. Verified live: Kochi `9.9312, 76.2673` + PIN `682035` → **Ernakulam
(555)**, `contained`, confidence **low** — the point actually sits in PIN 682005,
so 1.4 records the conflict, declines to override (same district either way), and
downgrades; the site inherits the weaker label.

### PART 3.1–3.2 — Tariff schema and ROI engine — code done 2026-08-15
Both built ahead of 0.2's data, so typing in the first SERC order is now the
only thing between here and a computable breakeven.

- `electricity_tariffs` + `subsidy_rules` (migration `0009`, applied): integer
  paise, duty/rates in basis points, `effective_to` **exclusive**, provenance
  (`order_number`, `source_pdf`) NOT NULL. Selection is a pure function
  (`domain/tariffs/select.py`); on overlapping rows the newest
  `effective_from` wins, mirroring how SERC orders supersede.
- The engine (`domain/roi/engine.py`): purity is structural (import-linter
  contract), 43 tests, every PLAN 3.2 named case covered. Decisions worth
  remembering: **breakeven excludes the fleet anchor** (it answers "how busy
  must retail be"; the anchor de-risks NPV instead); **gateway cut applies to
  retail revenue only**; **O&M is a share of hardware only, never civil**;
  negative margin → `breakeven=None` plus the reason, never a sentinel.
- ⚠️ GST treatment is deliberately NOT modelled yet — input tax credit on EV
  charging is genuinely unsettled and a wrong guess would bias every margin;
  it enters with the first real bill at 3.3.
- ⚠️ Unproven against reality, by definition: 3.3 needs one operator's real
  monthly P&L to reconcile within 5%. The worked example
  (`scripts/roi_example.py`) uses stated placeholder numbers - ₹7.50/kWh
  energy, ₹400/kVA/mo - that LOOK plausible and are exactly the kind of
  plausible that 3.3 exists to catch.
- The coverage panel now reads tariff presence per state live: the first
  Kerala row typed in turns Kerala Tier 2 with no code change.

### PART 0.2 / 3.1 — First tariffs seeded (KL + TN) 2026-08-15
`scripts/seed_tariffs.py` loaded four EV-charging tariff rows; Kerala and Tamil
Nadu are now **Tier 2** on the coverage panel, computed live from the rows.

- **Kerala LT-X + HT-VI — gazette-exact**, transcribed from the KSERC schedule
  PDF itself (order 05.12.2024). LT-X public charging: flat "ruling" ₹7.15, or
  ToD ₹5.00 solar (9AM–4PM) / ₹9.30 non-solar; **nil fixed and demand charge**.
  That demand-charge exemption is a genuine finding: it drops a 2×60 kW site's
  annual fixed cost from ~₹8.4L (my earlier placeholder, which assumed a demand
  charge) to ~₹1.2L, and the worked example's IRR jumps to ~35%. Worth its own
  line in the eventual State-of-Utilisation note.
- **Tamil Nadu LT-VII EV — news-sourced, LOWER confidence.** TNERC SMT.No.6/2025
  (eff. 01.07.2025): ₹6.50 solar / ₹9.75 peak / ₹8.10 off-peak, fixed ~₹304/kW.
  Rates agree across sources but the **time-band edges and kW-vs-kVA on the fixed
  charge still need the order PDF**; the row's note says so. A prior 2023 order
  (~₹8/10/12) should be added as a superseded row when the PDFs are collected.
- ⚠️ **Every row is UNVERIFIED against a real bill (3.3).** The riskiest single
  number is **Kerala's electricity duty**, seeded at 0: if duty is actually
  payable, every Kerala margin here is overstated (the unsafe direction). This
  is the first thing to check against a real KSEB bill — chargeMOD has one.

### PART 2.3 — Competitor inventory live (OCM) 2026-08-15
`competitor_stations` (migration `0010`) is populated: **1,079 stations across
Kerala, Tamil Nadu and Karnataka** (the generous state bboxes caught border
areas; point-in-polygon placed each — only 1 unplaced). Source: Open Charge
Map, one free key. chargeMOD leads with 291 stations / 100 DC-fast, then GO EC,
Zeon, Tata Power, Statiq, ChargeZone, Jio-bp.

- **District resolution is bulk, not per-row** (D16): the first version resolved
  each station with the full 1.4 cascade — hundreds of remote round-trips,
  killed after 5 min with nothing written. Now one `ST_Contains`-over-`unnest`
  query places the whole batch; a state imports in seconds. Containment-only, so
  a coastal-sliver station lands NULL (unplaced) rather than snapping to nearest
  — the right trade for an inventory import.
- **verbose=false, NOT compact=true**: compact drops `OperatorInfo`, and the
  operator is the field a competitor comparison turns on. Found on the first
  real fetch (500 stations all "unattributed") — the same G1-shaped "shape
  written from docs" lesson.
- ⚠️ This is inventory + specs + an operational flag, **NOT live status**. OCM is
  crowd-sourced, so counts are a floor and freshness varies. Live status — the
  moat — still comes only from the poller (B3), and will attach to these rows.
- The "tamilnadu" bbox overlaps Karnataka heavily (Bengaluru sits inside it), so
  a lot of Karnataka coverage came for free. Not wrong — the resolver is
  authoritative — just why the state split is not 50/50.

### PART 4.1 — VAHAN vehicle counts — code done 2026-08-15
`vahan_ev_registrations` (migration `0011`) and a **fresh in-project scraper**
are built and tested; **zero rows ingested** (a real scrape is a human step — it
drives a browser). Once a state is scraped, its `has_vahan_data` flag turns true
on the Data panel on its own, and the VAHAN console panel lights up.

- **Why a fresh fetcher, not the SalesAI CSV** (user decision): the SalesAI RTO
  scraper keeps only 5 vehicle classes and a single *cumulative* "Till Today"
  total — so buses/commercial were dropped and there was **no growth signal at
  all**. PLAN 4.1 weights the 12-month growth rate above the absolute count, so
  `scripts/scrape_vahan.py` keeps **every** class (buses + goods included) and
  scrapes **per calendar year** (last ~3 + optional cumulative). The PrimeFaces
  dropdown navigation is adapted from the proven SalesAI scraper; what is new is
  what it keeps and when.
- **Tall, time-series schema.** One row per (district, snapshot, period, fuel,
  class); `period` is a calendar year or `till_today`, `snapshot_date` is the
  capture vintage. Never overwritten — a re-scrape is a new snapshot, because a
  growth rate needs more than one reading. VAHAN's category axis is open-ended, so
  a wide table would need a migration per new class; tall needs none.
- **RTO → district by point-in-polygon on the RTO office coordinate**, reusing
  the 2.3 bulk `ST_Contains`-over-`unnest` helper. Seeded `data/vahan/
  rto_reference.csv` (KL 87 + TN 132 RTOs, coordinates from SalesAI's geocode)
  drives both the scrape loop and the resolution. End-to-end verified against the
  live DB: **all 219 RTOs place**, and spot checks are right — ADOOR→Pathanamthitta,
  Aluva→Ernakulam, Alangudi→Pudukkottai (TN). An unplaced RTO keeps its **state**
  (from its own code), so a state total never goes missing.
- **Growth off a zero base is refused** (returns "new", not +∞), and non-year
  periods are ignored so a snapshot may mix per-year and cumulative rows.
- Scrape and ingest are **two steps on purpose**: the long CSV is the vintaged
  artifact and its sha256 is each row's provenance; the DB write is fast and
  idempotent per snapshot. Scheduled monthly (not nightly — a snapshot a day late
  is harmless) via `scripts/vahan_refresh.bat` + `vahan_etl_task.xml`. Browser is
  an opt-in extra: `uv sync --extra scrape`.
- ⚠️ **Not yet run against reality.** The scraper's table-extraction was written
  against the known VAHAN layout but has not been driven end-to-end through a live
  browser here — expect the first real run to need a debugging pass on the
  header/column mapping, the same "shape written from observation, not docs"
  caution as the geocoders (G1) and OCM.

### CPO source research 2026-08-15
- **Open Charge Map is the "better source" for competitor *inventory***: one
  free-key REST API covering all of India (operator, connectors, kW, an
  operational flag) instead of seven fragile app captures. Live-tested — it now
  returns **403 without an API key** (historically keyless). It does NOT carry
  real-time live status, so the app-scrape moat (starting with chargeMOD) stands.
  `CPO_SOURCES.md` updated with the verified shape and a KL+TN-first order.

### PART 2.3 — GoEC + Zeon inventory added 2026-08-17
Two more public inventory sources beside OCM, verified live and stored: **GoEC
251 stations (Kerala-dominant), Zeon 458 (strong in Tamil Nadu)** — 709 rows,
**every one placed in a district**. Competitor total 1,079 → **1,788**. Both are
keyless national GETs. GoEC ships ~one row PER CONNECTOR with **no id**, so rows
are grouped by (label, point) into one station with a hashed stable id (490 rows
→ 251); its bare host 308-redirects to `www` (now followed). Zeon ships a stable
`id` + `connector_data`. Each keeps its own `source`, so the same network seen via
both OCM and its own feed is two rows until the downstream dedupe — visible now as
"Zeon" (458) beside OCM's "Zeon Charging" (154). Inventory only; no live status.

### PART 0.1 — Tata Power live status adapter — code done 2026-08-17
`TataEzChargeAdapter` is built and tested: a **POST** to
`ezcharge.tatapower.com/HobsIntegration/syncRequestHandler?service=GET_CHARGING_
STATIONS_ALL`, station-level `stationStatus` normalised through the (extended)
`from_scraped_stations` — `statusList` wrapper + `stationStatus`/`stationId` keys,
plus `outofservice→OFFLINE`. Wired in `build_targets` (Tata gets this adapter, the
rest keep the generic GET one). **The first confirmed live-status route to a
competitor** (browser-verified 2026-08-15).

- ⚠️ **TWO things stay UNVERIFIED until one authorised `--dry-run`**, because a
  clean replay without the app's embedded credential returns an app-level 401:
  the **auth mechanism** (adapter assumes `Authorization: Bearer`; the real header
  was redacted in capture) and the **exact success fields** (my 401 hid them).
  Both are one clearly-marked fix each (`_auth_headers`, the id/status keys).
- **Deliberately still `authorised=False`.** Polling replays Tata's own app
  credential, so it is a governance decision a human owns — read the ToS (a
  customer service agreement, no explicit anti-scraping clause), supply the token
  in `.env`, flip `authorised`. Config + a token never grant permission alone.
- The credential itself was **never extracted** — the browser tool redacted it,
  and it must live in `.env`, never in the repo.

### PART 1.6 — Tier gate — **next**
Not started. What it needs and what it unblocks:

- `data_coverage(lgd_district_code, tier, has_tariff_data, has_competitor_poll,
  has_vahan_data, osm_road_quality)`.
- ⚠️ **Every one of those four evidence columns is currently `false` for every
  district.** No tariffs (0.2), no polling (B3), no VAHAN (4.1), no OSM import
  (2.1). So a tier derived honestly from evidence is Tier 3 everywhere today —
  which is the correct answer and needs to be stated rather than worked around
  by hardcoding "KL+TN = Tier 1".
- It fills `sites.data_tier`, and `tier > 1` → waitlist **while still logging the
  site**. `sites.requests` is already the demand counter that makes the waitlist
  an expansion roadmap.
- Also feeds C.5: *which uncovered district has the most waitlisted pins*.

### PARTS 2–8, G — not started
Their `PLAN.md` ⚠️ markers stand as written and are not duplicated here. The
three most likely to be regretted if skipped:
- **2.1 median access direction** — a site on the wrong side of a divided highway
  loses about half its addressable traffic.
- **4.4 selection-bias hunt** — without ≥20 confirmed failed/closed stations the
  model learns "everywhere is fine", and telling someone their site is bad is the
  entire product.
- **Part 7 attribution** — marked DO NOT DEFER; the honesty firewall ships with
  the first commission, not after.

### PART C — Console
C.0 and C.1 complete. C.2 partly (G7). C.3–C.6 not started.
⚠️ **Console auth is currently bypassed for local dev** —
`CONSOLE_AUTH_DISABLED=true` in `.env`, an explicit flag added 2026-08-15 at
the operator's request. Two locks keep it dev-only: prod **refuses to boot**
with the flag set (config.py validator, tested), and `require_operator`
re-checks env before honouring it. The Progress panel flags the state as
"needs attention" so it cannot be quietly forgotten. Remove the line to bring
the password back.
⚠️ **Panels are read-only today**, so C.0's "writes are attributed to the
operator" rule has not yet been tested by a real write — the manual queue's
resolve/reject endpoints are the first, and they do record `resolved_by`.

---

## 7. Standing rules that keep being load-bearing

1. **Two locks for polling**: authorised in `sources.py` *and* configured. Config
   alone is never consent.
2. **Three locks for spending**: provider-console cap, client-side counter, price
   card.
3. **Never overwrite an effective-dated row** — tariffs, subsidies, price cards.
   Insert a new one and close the old range.
4. **Refuse rather than guess.** The crosswalk, the point-in-polygon resolver and
   the cascade all return "ask a human" as a first-class answer. L6 is what makes
   that affordable.
5. **A test that passes vacuously, or flakes, is worse than no test** — see D2 and
   D10. Both trained a reader to ignore a signal.
