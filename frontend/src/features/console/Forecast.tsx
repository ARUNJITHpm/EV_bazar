import { Link } from "react-router-dom";

import type { components } from "@/api/schema";
import { GROUPS, TOTAL_CHECKS, USE_LABEL, usageOf } from "@/features/animation/data";

import { dayLabel, monthLabel, useConsole } from "./api";
import { PanelHeader } from "./ConsoleLayout";
import { Grid, Heading, Loading } from "./kit";

type Out = components["schemas"]["ForecastOut"];
type Model = components["schemas"]["ModelOut"];

const n = (v: number) => Math.round(v).toLocaleString("en-IN");

/** What each kind of check does, in the words the public site uses. */
const MEANING = {
  costs: "Changes the money: breakeven, monthly cash and payback.",
  checked: "Printed as evidence for the reader. It does not change a number.",
  later: "No reliable source yet, so the report says so.",
} as const;

export function Forecast() {
  const q = useConsole<Out>("/forecast");
  const m = q.data?.model;
  return (
    <>
      <PanelHeader
        title="How the forecast works"
        note="How we predict what a charger will sell, what that depends on today, and how far to trust it."
      />
      <Loading query={q} />
      {q.data && !m && (
        <p className="max-w-prose bg-warn-ground px-2 py-1 text-[13px] text-warn">
          No forecast is stored yet, so customer reports cannot be made.
        </p>
      )}
      {q.data && m && <Working model={m} out={q.data} />}
      <Checks />
    </>
  );
}

function Working({ model: m, out }: { model: Model; out: Out }) {
  const kept = m.sizes.reduce((t, s) => t + s.chargers, 0);
  const removed = m.sizes.reduce((t, s) => t + s.removed, 0);
  return (
    <>
      <section className="mb-10 max-w-3xl">
        <Heading>What it predicts</Heading>
        <Grid
          head={[
            "Charger",
            "Low, kWh a day",
            "Middle",
            "High",
            "Chargers it learned from",
            "Left out",
          ]}
          right={[1, 2, 3, 4, 5]}
          rows={m.sizes.map((s) => [
            `${s.box_kw} kW`,
            n(s.low),
            n(s.middle),
            n(s.high),
            n(s.chargers),
            n(s.removed),
          ])}
        />
        <p className="mt-2 max-w-prose text-[13px] text-ink-muted">
          One in ten chargers sold less than the low figure and one in ten sold more than the high
          one. A new charger's first year is counted at {m.first_year_share_pct}% of these.
        </p>
      </section>

      <section className="mb-10 max-w-3xl">
        <Heading>How we get there</Heading>
        <ol className="max-w-prose list-decimal space-y-2 pl-5 text-[14px]">
          <li>
            Take real monthly sales of fast chargers in Kerala, from {monthLabel(m.first_month)} to{" "}
            {monthLabel(m.last_month)}. Source: {m.suppliers.join(", ")} (private, never shown to
            customers).
          </li>
          <li>
            Leave out chargers that sold nothing in more than half of those months: {n(removed)} of{" "}
            {n(kept + removed)}. So the forecast means “if the charger is kept running”.
          </li>
          <li>Group the rest by size, and read off the low, middle and high daily sales.</li>
          <li>
            For a customer's site, pick the range for the charger size they want. Everything about
            money is then worked out from it by fixed arithmetic.
          </li>
          <li>
            Compare the low figure with breakeven to get the answer. No report may say a plain Build
            until we know why some chargers stopped.
          </li>
        </ol>
      </section>

      <section className="mb-10 max-w-3xl">
        <Heading>How far to trust it</Heading>
        <ul className="max-w-prose list-disc space-y-2 pl-5 text-[14px]">
          <li>
            We hid whole areas and predicted them. {m.inside_pct}% of the hidden chargers landed
            inside the range; an honest range should hold about 80%.
          </li>
          {m.error != null && m.plain_error != null && (
            <li>
              The average miss was {m.error.toFixed(1)} kWh a day, against{" "}
              {m.plain_error.toFixed(1)} if we gave every charger the same average.
            </li>
          )}
          <li>
            It covers Kerala only, for one 30 or 60 kW charger. Tamil Nadu reports show the same
            range marked “not tested here”.
          </li>
          <li>It has not yet been checked against months after it was made.</li>
        </ul>
        <p className="mt-3 text-[13px] text-ink-muted">
          Made {dayLabel(m.fitted_at)}. Version {m.version}. Customer reports published with it:{" "}
          {out.customer_reports}.
        </p>
      </section>

      {out.predictions.length > 0 && (
        <section className="mb-10 max-w-3xl">
          <Heading>Predictions made so far</Heading>
          <Grid
            head={["Model", "Made", "Checked against real sales"]}
            right={[1, 2]}
            rows={out.predictions.map((p) => [
              p.model_version === "synthetic_v0" ? "Old formula (demo reports)" : p.model_version,
              n(p.made),
              n(p.checked_against_reality),
            ])}
          />
        </section>
      )}
    </>
  );
}

function Checks() {
  const all = GROUPS.flatMap((g) => g.checks);
  return (
    <section className="max-w-3xl">
      <Heading>What it depends on</Heading>
      <p className="max-w-prose text-[14px]">
        The sales forecast depends on one thing today: <strong>the charger's size</strong>. We
        tested roads, junctions, amenities, rival chargers and EV counts against real stations, and
        none of them made it more accurate. They are still checked and printed. This is what each of
        the {TOTAL_CHECKS} checks does now.
      </p>
      <dl className="my-4 max-w-prose">
        {(["costs", "checked", "later"] as const).map((use) => (
          <div key={use} className="border-t border-rule py-2 text-[13px]">
            <dt className="font-bold">
              {USE_LABEL[use]}: {all.filter((c) => usageOf(c) === use).length}
            </dt>
            <dd className="text-ink-muted">{MEANING[use]}</dd>
          </div>
        ))}
      </dl>
      {GROUPS.map((g) => (
        <div key={g.key} className="mb-6">
          <h3 className="mb-1 font-ui text-[13px] font-bold">{g.name}</h3>
          <Grid
            head={["Check", "What it does today", "Where it comes from"]}
            rows={g.checks.map((c) => [c.label, USE_LABEL[usageOf(c)], c.source])}
          />
        </div>
      ))}
      <p className="text-[14px]">
        <Link to="/console/next" className="underline underline-offset-2">
          See what we plan to improve
        </Link>
      </p>
    </section>
  );
}
