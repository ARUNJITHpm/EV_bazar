import { useQuery } from "@tanstack/react-query";

import type { components } from "@/api/schema";

import { PanelHeader } from "./ConsoleLayout";
import { Glossary } from "./Glossary";
import { VahanMonthly } from "./VahanMonthly";

/**
 * PART C — VAHAN vehicle counts (PLAN 4.1).
 *
 * How many EVs each state and district holds, how fast that is growing, and the
 * split by vehicle class. Growth is the headline the panel leads with, because
 * PLAN 4.1 weights the year-on-year rate above the absolute count. Everything
 * reflects the latest snapshot; older snapshots live on as the series the growth
 * rate is drawn from.
 */

type StateRow = {
  lgd_state_code: number;
  state: string;
  districts: number;
  ev_total: number;
  growth_pct: number | null;
};
type DistrictRow = {
  lgd_district_code: number | null;
  district: string;
  state: string;
  ev_total: number;
  growth_pct: number | null;
};
type ClassRow = { group: string; ev_total: number };
type VahanOut = {
  checked_at: string;
  snapshot_date: string | null;
  periods: string[];
  display_period: string | null;
  total_rows: number;
  by_state: StateRow[];
  top_districts: DistrictRow[];
  by_class: ClassRow[];
};

function Growth({ pct }: { pct: number | null }) {
  if (pct === null)
    return (
      <span className="text-ink-faint" title="need two calendar years to compute">
        —
      </span>
    );
  const up = pct >= 0;
  return (
    <span className={up ? "text-ok" : "text-warn"}>
      {up ? "+" : ""}
      {(pct * 100).toFixed(0)}%
    </span>
  );
}

export function Vahan() {
  const q = useQuery({
    queryKey: ["vahan"],
    queryFn: async () => {
      const res = await fetch("/api/internal/vahan", { credentials: "include" });
      if (!res.ok) throw new Error(`vahan returned ${res.status}`);
      return (await res.json()) as VahanOut;
    },
  });

  return (
    <>
      <PanelHeader
        title="VAHAN vehicle counts"
        note="How many EVs are registered in each district, split by vehicle class, from the government's VAHAN dashboard. The demand layer's raw material — and the panel leads with GROWTH, not the absolute count, because a site is a bet on where EVs are going, not only where they are. The month-by-month reading comes first because it is the newest; the yearly reading, with the finer vehicle classes, is below."
      />
      <Glossary terms={["VAHAN", "RTO", "Registration growth", "Snapshot", "LGD", "Tier"]} />

      <VahanMonthly />
      <PhoneProgress />

      <SectionTitle>Year by year</SectionTitle>
      {q.isPending && <p className="font-data text-[13px] text-ink-faint">…</p>}
      {q.isError && (
        <p className="max-w-prose bg-warn-ground px-2 py-1 font-data text-[13px] text-warn">
          Could not read VAHAN data.
        </p>
      )}

      {q.data && q.data.total_rows === 0 && (
        <p className="max-w-prose bg-warn-ground px-2 py-1 font-data text-[13px] text-warn">
          Nothing ingested yet. Run <code>uv sync --extra scrape</code>, then{" "}
          <code>uv run python -m scripts.scrape_vahan --state kerala</code>, then{" "}
          <code>uv run python -m scripts.ingest_vahan --csv &lt;the CSV&gt; --write</code>.
        </p>
      )}

      {q.data && q.data.total_rows > 0 && (
        <>
          <section className="mb-8 flex max-w-3xl flex-wrap gap-x-8 gap-y-2 border-t border-rule pt-2">
            <Figure label="Snapshot" value={q.data.snapshot_date ?? "—"} />
            <Figure label="Showing year" value={q.data.display_period ?? "—"} />
            <Figure label="Years held" value={q.data.periods.join(", ") || "—"} />
            <Figure label="Rows" value={q.data.total_rows.toLocaleString()} />
          </section>

          <section className="mb-8 max-w-3xl">
            <SectionTitle>By state — EV registrations, newest year</SectionTitle>
            <p className="mb-2 max-w-prose text-[13px] text-ink-muted">
              {q.data.display_period} is a part year, compared here with the whole of the year
              before, so this growth is too low. Use the twelve-month growth at the top.
            </p>
            <table className="w-full border-t border-rule text-left">
              <thead>
                <tr className="font-ui text-[10px] tracking-[0.08em] text-ink-faint uppercase">
                  <th className="py-1 font-medium">State</th>
                  <th className="py-1 text-right font-medium">Districts</th>
                  <th className="py-1 text-right font-medium">EV total</th>
                  <th className="py-1 text-right font-medium" title="year over year">
                    Growth
                  </th>
                </tr>
              </thead>
              <tbody>
                {q.data.by_state.map((s) => (
                  <tr key={s.lgd_state_code} className="border-t border-rule">
                    <td className="py-1.5 text-[13px]">{s.state}</td>
                    <td className="py-1.5 text-right font-data text-[13px] text-ink-muted tabular-nums">
                      {s.districts}
                    </td>
                    <td className="py-1.5 text-right font-data text-[13px] tabular-nums">
                      {s.ev_total.toLocaleString()}
                    </td>
                    <td className="py-1.5 text-right font-data text-[13px] tabular-nums">
                      <Growth pct={s.growth_pct} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>

          {q.data.by_class.length > 0 && (
            <section className="mb-8 max-w-3xl">
              <SectionTitle>By vehicle class — {q.data.display_period}</SectionTitle>
              <table className="w-full border-t border-rule text-left">
                <thead>
                  <tr className="font-ui text-[10px] tracking-[0.08em] text-ink-faint uppercase">
                    <th className="py-1 font-medium">Class</th>
                    <th className="py-1 text-right font-medium">EVs</th>
                  </tr>
                </thead>
                <tbody>
                  {q.data.by_class.map((c) => (
                    <tr key={c.group} className="border-t border-rule">
                      <td className="py-1.5 text-[13px]">{c.group}</td>
                      <td className="py-1.5 text-right font-data text-[13px] tabular-nums">
                        {c.ev_total.toLocaleString()}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="mt-2 max-w-prose font-data text-[11px] text-ink-faint">
                Buses and goods vehicles are kept, not dropped — an e-bus depot or a commercial
                fleet is among the largest charging anchors a district can have.
              </p>
            </section>
          )}

          <section className="max-w-3xl">
            <SectionTitle>Top districts — EV registrations, newest year</SectionTitle>
            <table className="w-full border-t border-rule text-left">
              <thead>
                <tr className="font-ui text-[10px] tracking-[0.08em] text-ink-faint uppercase">
                  <th className="py-1 font-medium">District</th>
                  <th className="py-1 font-medium">State</th>
                  <th className="py-1 text-right font-medium">EV total</th>
                  <th className="py-1 text-right font-medium">Growth</th>
                </tr>
              </thead>
              <tbody>
                {q.data.top_districts.map((d) => (
                  <tr key={`${d.lgd_district_code}-${d.district}`} className="border-t border-rule">
                    <td className="py-1.5 text-[13px]">{d.district}</td>
                    <td className="py-1.5 text-[13px] text-ink-muted">{d.state}</td>
                    <td className="py-1.5 text-right font-data text-[13px] tabular-nums">
                      {d.ev_total.toLocaleString()}
                    </td>
                    <td className="py-1.5 text-right font-data text-[13px] tabular-nums">
                      <Growth pct={d.growth_pct} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="mt-2 max-w-prose font-data text-[11px] text-ink-faint">
              Source: VAHAN dashboard, scraped by our own fetcher. Counts are per RTO, each RTO's
              office resolved to its district via point-in-polygon. "—" growth means only one
              calendar year is loaded so far.
            </p>
          </section>
        </>
      )}
    </>
  );
}

type PhoneStatus = components["schemas"]["PhoneStatusOut"];

const IST: Intl.DateTimeFormatOptions = { timeZone: "Asia/Kolkata" };

function when(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString("en-IN", {
    ...IST,
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

function ago(iso: string | null | undefined, now: string): string {
  if (!iso) return "";
  const minutes = Math.round((Date.parse(now) - Date.parse(iso)) / 60_000);
  if (minutes < 2) return "just now";
  if (minutes < 120) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  return hours < 48 ? `${hours} h ago` : `${Math.round(hours / 24)} days ago`;
}

/** Plain names for the runner's job files. */
function jobName(file: string): string {
  if (file.startsWith("monthly_vehicle_category")) return "Month-wise by vehicle category";
  if (file.startsWith("monthly_maker")) return "Month-wise by maker";
  if (file.startsWith("scrape_")) return "Yearly table";
  return file;
}

/**
 * The phone that scrapes VAHAN (scripts/vahan_phone_runner.py) reports its
 * progress here, so it can be followed without plugging the phone in. Since
 * 2026-12-19 there is no night window: scripts/phone/worker.sh runs it whenever
 * the moto is idle and pauses it while the phone is in use. A day of silence
 * is shown as a warning, not as a blank: a phone whose worker was killed sends
 * nothing at all. (The API still says "night" for what is now one run.)
 */
function PhoneProgress() {
  const q = useQuery({
    queryKey: ["vahan-phone-status"],
    queryFn: async () => {
      const res = await fetch("/api/internal/vahan/phone-status", { credentials: "include" });
      if (!res.ok) throw new Error(`phone-status returned ${res.status}`);
      return (await res.json()) as PhoneStatus;
    },
    refetchInterval: 5 * 60_000,
  });

  if (q.isPending) return null;
  if (q.isError)
    return (
      <p className="mb-8 max-w-prose bg-warn-ground px-2 py-1 font-data text-[13px] text-warn">
        Could not read the phone&apos;s scrape progress.
      </p>
    );

  const d = q.data;
  const pct = d.done !== null && d.total ? Math.floor((d.done / d.total) * 100) : null;
  const state = d.never_reported
    ? "never reported"
    : d.running_now
      ? "scraping now"
      : d.campaign_status === "complete"
        ? d.campaign_loaded === true
          ? "campaign complete · in the database"
          : d.campaign_loaded === false
            ? "campaign complete · not yet loaded"
            : "campaign complete"
        : d.phone_state === "paused"
          ? `paused: ${d.phone_state_reason ?? "phone in use"} (since ${when(d.phone_state_since)})`
          : d.phone_state === "waiting"
            ? `waiting: ${d.phone_state_reason ?? "phone not idle"}`
            : "waiting for the phone to be idle";

  return (
    <section className="mb-10 max-w-3xl">
      <SectionTitle>Phone scrape progress</SectionTitle>

      {d.warnings.map((w) => (
        <p
          key={w}
          className="mb-2 max-w-prose bg-warn-ground px-2 py-1 font-data text-[13px] text-warn"
        >
          {w}
        </p>
      ))}
      {d.next_step && (
        <p className="mb-2 max-w-prose bg-ok-ground px-2 py-1 font-data text-[13px] text-ok">
          {d.next_step}
        </p>
      )}

      {!d.never_reported && (
        <>
          <div className="mb-4 flex flex-wrap gap-x-8 gap-y-2 border-t border-rule pt-2">
            <Figure label="Status" value={state} />
            <Figure
              label="Reads done"
              value={
                d.done !== null && d.total !== null
                  ? `${d.done.toLocaleString()} / ${d.total.toLocaleString()}${pct !== null ? ` (${pct}%)` : ""}`
                  : "—"
              }
            />
            <Figure
              label="Avg per run"
              value={d.reads_per_night !== null ? `~${Math.round(d.reads_per_night)}` : "—"}
            />
            <Figure
              label="Runs left (est.)"
              value={d.nights_left !== null ? `~${d.nights_left}` : "—"}
            />
            {d.battery_pct !== null && d.battery_pct !== undefined && (
              <Figure label="Battery" value={`${d.battery_pct}%`} />
            )}
            <Figure
              label="Last heard"
              value={`${when(d.last_seen_at)} · ${ago(d.last_seen_at, d.checked_at)}`}
            />
          </div>

          {pct !== null && (
            <div
              className="mb-4 h-2 w-full bg-rule"
              role="progressbar"
              aria-valuenow={pct}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-label="Campaign progress"
            >
              <div className="h-2 bg-ok" style={{ width: `${pct}%` }} />
            </div>
          )}

          <p className="mb-4 font-data text-[11px] text-ink-faint">
            Campaign {d.campaign_id ?? "—"} ({d.campaign_kind ?? "—"}). Still to read:{" "}
            {Object.entries(d.missing)
              .map(([file, n]) => `${jobName(file)} ${n.toLocaleString()}`)
              .join(" · ") || "—"}
            . Runs whenever the phone is idle (screen off 2 min, on Wi-Fi, battery 15% or more) and
            pauses while it is in use; after 10 minutes paused it stops and tries again an hour
            later, so runs vary in length. Reports every 10 minutes while running. From the laptop:{" "}
            <code>ssh moto worker-ctl status</code>, <code>resume</code> or <code>pause N</code>.
          </p>

          {d.nights.length > 0 && (
            <table className="w-full border-t border-rule text-left">
              <thead>
                <tr className="font-ui text-[10px] tracking-[0.08em] text-ink-faint uppercase">
                  <th className="py-1 font-medium">Run</th>
                  <th className="py-1 font-medium">Ran</th>
                  <th className="py-1 text-right font-medium">Reads</th>
                  <th className="py-1 text-right font-medium">Done after</th>
                  <th className="py-1 pl-6 font-medium">Stopped because</th>
                </tr>
              </thead>
              <tbody>
                {d.nights.map((n) => (
                  <tr key={n.started_at} className="border-t border-rule">
                    <td className="py-1.5 text-[13px]">
                      {new Date(n.started_at).toLocaleDateString("en-IN", {
                        ...IST,
                        day: "numeric",
                        month: "short",
                      })}
                    </td>
                    <td className="py-1.5 font-data text-[13px] text-ink-muted tabular-nums">
                      {when(n.started_at).split(", ").pop()}–{when(n.ended_at).split(", ").pop()}
                    </td>
                    <td className="py-1.5 text-right font-data text-[13px] tabular-nums">
                      {n.done_after !== null && n.done_before !== null
                        ? `+${n.done_after - n.done_before}`
                        : "—"}
                    </td>
                    <td className="py-1.5 text-right font-data text-[13px] tabular-nums">
                      {n.done_after?.toLocaleString() ?? "—"}
                    </td>
                    <td className="py-1.5 pl-6 text-[13px] text-ink-muted">
                      {n.stopped_because ?? "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </>
      )}
    </section>
  );
}

function Figure({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div className="font-ui text-[10px] tracking-[0.08em] text-ink-faint uppercase">{label}</div>
      <div className="font-data text-[15px]">{value}</div>
    </div>
  );
}

function SectionTitle({ children }: { children: React.ReactNode }) {
  return (
    <h2 className="mb-2 font-ui text-[10px] font-bold tracking-[0.08em] text-ink-faint uppercase">
      {children}
    </h2>
  );
}
