import { useQuery } from "@tanstack/react-query";

import type { components } from "@/api/schema";

import { PanelHeader } from "./ConsoleLayout";

/**
 * Owners — how the owner portal is doing, in counts only (CONSOLE_UPDATE_PLAN
 * Step 5). No phone number, station name, address or bill ever reaches this
 * page; the backend only counts (app/domain/owner/console_summary.py).
 */

type Summary = components["schemas"]["OwnersSummaryOut"];

/** Below this many checked forecasts, a share inside the band says little. */
const BAND_MIN = 20;

function n(value: number): string {
  return value.toLocaleString("en-IN");
}

export function Owners() {
  const q = useQuery({
    queryKey: ["owners-summary"],
    queryFn: async () => {
      const res = await fetch("/api/internal/owners/summary", { credentials: "include" });
      if (!res.ok) throw new Error(`owners returned ${res.status}`);
      return (await res.json()) as Summary;
    },
    staleTime: 5 * 60_000,
  });

  return (
    <>
      <PanelHeader
        title="Owners"
        note="Station owners who signed up on the site: how many, how much they have given us, and whether our forecasts for them hold up. Counts only — no owner's details are shown here."
      />
      {q.isPending && <p className="font-data text-[13px] text-ink-faint">…</p>}
      {q.isError && (
        <p className="max-w-prose bg-warn-ground px-2 py-1 font-data text-[13px] text-warn">
          Could not read the owner counts.
        </p>
      )}
      {q.data && <Body s={q.data} />}
    </>
  );
}

function Body({ s }: { s: Summary }) {
  const b = s.band;
  const share = b.checked ? b.inside / b.checked : null;
  const tooFew = b.checked < BAND_MIN;
  const narrow = !tooFew && share !== null && share < b.expected_inside - 0.15;

  return (
    <div className="max-w-4xl">
      <Section title="Accounts">
        <Figure label="Accounts" value={n(s.accounts)} />
        <Figure label="New, last 30 days" value={n(s.accounts_new_30d)} />
        <Figure label="Logged in, last 30 days" value={n(s.accounts_active_30d)} />
      </Section>

      <Section title="Stations">
        <Figure label="Stations" value={n(s.stations)} />
        <Figure label="New, last 30 days" value={n(s.stations_new_30d)} />
        <Figure
          label="No bill yet"
          value={n(s.stations_without_bill)}
          warn={s.stations > 0 && s.stations_without_bill === s.stations}
        />
        <Figure label="Grid details shared" value={n(s.grid_consents)} />
      </Section>
      {s.stations_by_state.length > 0 && (
        <p className="-mt-4 mb-8 font-data text-[12px] text-ink-muted">
          By state:{" "}
          {s.stations_by_state.map((x, i) => (
            <span key={x.name}>
              {i > 0 && " · "}
              {x.name} {n(x.count)}
            </span>
          ))}
        </p>
      )}

      <Section title="Bills">
        <Figure label="Bills" value={n(s.bills)} />
        <Figure label="Typed in" value={n(s.bills_typed)} />
        <Figure label="From a photo" value={n(s.bills_image)} />
        <Figure label="New, last 30 days" value={n(s.bills_new_30d)} />
        <Figure label="Bill photos stored" value={`${n(s.images)} · ${s.images_mb} MB`} />
      </Section>

      <Section title="Forecasts">
        <Figure label="Forecasts made" value={n(s.forecasts)} />
        <Figure label="New, last 30 days" value={n(s.forecasts_new_30d)} />
        <Figure label="Waiting for the bill" value={n(b.waiting)} />
        <Figure label="Bill now in" value={n(b.checked)} />
      </Section>

      <div className="mb-8 max-w-prose">
        <h2 className="mb-2 font-ui text-[10px] font-bold tracking-[0.08em] text-ink-faint uppercase">
          Does the forecast range hold?
        </h2>
        <p className="font-data text-[13px] leading-relaxed">
          {b.checked === 0 ? (
            "No forecast has its month's bill yet, so nothing to check."
          ) : (
            <>
              Of {n(b.checked)} forecasts whose month now has a bill,{" "}
              <span className={narrow ? "bg-warn-ground px-1 text-warn" : undefined}>
                {n(b.inside)} landed inside the range ({Math.round((share ?? 0) * 100)}%)
              </span>
              , {n(b.below)} below it and {n(b.above)} above it.
            </>
          )}
        </p>
        <p className="mt-1 font-data text-[11px] text-ink-faint">
          Each forecast is a low–high range for one month. An honest range holds about{" "}
          {Math.round(b.expected_inside * 100)}% of bills.
          {tooFew && b.checked > 0 && ` Fewer than ${BAND_MIN} checked so far — too few to judge.`}
          {narrow && " Well under that means the range is too narrow."}
          {s.forecasts_by_model.length > 0 &&
            ` Model: ${s.forecasts_by_model.map((m) => `${m.name} (${n(m.count)})`).join(", ")}.`}
        </p>
      </div>

      <p className="font-data text-[11px] text-ink-faint">
        Checked {new Date(s.checked_at).toLocaleString("en-IN", { timeZone: "Asia/Kolkata" })} IST.
      </p>
    </div>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="mb-8">
      <h2 className="mb-2 font-ui text-[10px] font-bold tracking-[0.08em] text-ink-faint uppercase">
        {title}
      </h2>
      <div className="flex flex-wrap gap-x-10 gap-y-3 border-t border-rule pt-3">{children}</div>
    </section>
  );
}

function Figure({ label, value, warn = false }: { label: string; value: string; warn?: boolean }) {
  return (
    <div>
      <div className="font-ui text-[10px] tracking-[0.08em] text-ink-faint uppercase">{label}</div>
      <div
        className={
          warn ? "bg-warn-ground px-1 font-data text-[15px] text-warn" : "font-data text-[15px]"
        }
      >
        {value}
      </div>
    </div>
  );
}
