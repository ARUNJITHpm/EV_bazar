import { useState } from "react";

import type { components } from "@/api/schema";

import { dayLabel, monthLabel, useConsole } from "./api";
import { Grid, Heading, Loading } from "./kit";

type Out = components["schemas"]["VahanMonthlyOut"];
type StateRow = components["schemas"]["MonthlyState"];

const n = (v: number) => v.toLocaleString("en-IN");
const pct = (v: number | null) => (v === null ? "—" : `${v > 0 ? "+" : ""}${v}%`);

export function VahanMonthly() {
  const q = useConsole<Out>("/vahan/monthly");
  const [all, setAll] = useState(false);
  const d = q.data;
  if (!d) return <Loading query={q} />;
  if (d.states.length === 0) return null;
  const span =
    d.first_month && d.last_month
      ? `${monthLabel(d.first_month)} to ${monthLabel(d.last_month)}`
      : null;
  // One scale for every state, or two bars of equal height would mean two
  // different numbers.
  const top = Math.max(...d.states.flatMap((s) => s.months.map((m) => m.evs)));

  return (
    <section className="mb-12 max-w-4xl">
      <Heading>Month by month</Heading>
      <p className="mb-4 max-w-prose text-[13px] text-ink-muted">
        New EVs registered each month. Last read {d.snapshot_date && dayLabel(d.snapshot_date)}. The
        month being read is not over, so its bar is outlined and no total counts it.
      </p>
      <div className="mb-8 grid gap-8 md:grid-cols-2">
        {d.states.map((s) => (
          <Bars key={s.lgd_state_code} state={s} top={top} />
        ))}
      </div>
      {span && (
        <>
          <div className="mb-8 grid gap-8 md:grid-cols-2">
            <div>
              <Heading>Kinds of vehicle, {span}</Heading>
              <Grid
                head={["Category", "EVs"]}
                right={[1]}
                rows={d.categories.map((c) => [c.label, n(c.evs)])}
              />
            </div>
            <div>
              <Heading>Biggest makers, {span}</Heading>
              <Grid
                head={["Maker", "EVs"]}
                right={[1]}
                rows={d.makers.map((c) => [c.label, n(c.evs)])}
              />
            </div>
          </div>
          <Heading>Districts, {span}</Heading>
          <Grid
            head={["District", "State", "Last 12 months", "12 months before", "Growth"]}
            right={[2, 3, 4]}
            rows={(all ? d.districts : d.districts.slice(0, 12)).map((r) => [
              r.district,
              r.state,
              n(r.last_12),
              r.growth_pct === null ? "—" : n(r.prior_12),
              pct(r.growth_pct),
            ])}
          />
          {d.districts.length > 12 && (
            <button
              type="button"
              onClick={() => setAll(!all)}
              className="mt-2 min-h-9 text-[13px] underline underline-offset-2"
            >
              {all ? "Show the top 12" : `Show all ${d.districts.length} districts`}
            </button>
          )}
        </>
      )}
    </section>
  );
}

const H = 120;

/** One state, one colour: height is the only thing being read. */
function Bars({ state, top }: { state: StateRow; top: number }) {
  const [at, setAt] = useState<number | null>(null);
  const months = state.months;
  const step = 480 / months.length;
  const shown = months[at ?? months.length - 1];
  if (!shown) return null;
  return (
    <figure className="m-0">
      <figcaption className="mb-2">
        <span className="block text-[14px] font-bold">{state.state}</span>
        <span className="block text-[13px] text-ink-muted">
          {state.growth_pct !== null &&
            `${n(state.last_12)} in 12 months, ${pct(state.growth_pct)} on the 12 before`}
        </span>
        <span className="block text-[13px] tabular-nums" aria-live="polite">
          {monthLabel(shown.month)}: {n(shown.evs)}
          {shown.partial && " so far"}
        </span>
      </figcaption>
      <svg
        viewBox={`0 0 480 ${H + 18}`}
        role="img"
        aria-label={`EVs registered each month in ${state.state}, ${monthLabel(months[0]!.month)} to ${monthLabel(months[months.length - 1]!.month)}. The same numbers are in All data.`}
        className="w-full"
        onPointerLeave={() => setAt(null)}
      >
        {months.map((m, i) => {
          const h = Math.max(1, (m.evs / top) * H);
          const w = Math.max(2, step - 2);
          const box = { x: i * step + 1, y: H - h, width: w, height: h };
          return (
            <g key={m.month} onPointerEnter={() => setAt(i)} onPointerDown={() => setAt(i)}>
              {/* The whole column answers, not just the bar. */}
              <rect x={i * step} y={0} width={step} height={H} fill="transparent" />
              {m.partial ? (
                <rect
                  {...box}
                  fill="none"
                  className="stroke-ink-muted"
                  strokeWidth="1"
                  strokeDasharray="2 2"
                />
              ) : (
                <rect {...box} className={at === i ? "fill-ink" : "fill-ink-muted"} />
              )}
              {m.month.endsWith("-01") && (
                <text x={i * step} y={H + 14} className="fill-ink-muted text-[12px]">
                  {m.month.slice(0, 4)}
                </text>
              )}
            </g>
          );
        })}
        <line x1="0" x2="480" y1={H} y2={H} className="stroke-rule-strong" />
      </svg>
    </figure>
  );
}
