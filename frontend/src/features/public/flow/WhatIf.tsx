import { formatRupees, type Paise } from "../../../lib/money";
import { formatUtilisation } from "../../../lib/units";
import { Slider } from "./Question";
import type { AssessOut } from "./state";

type Teaser = NonNullable<AssessOut["teaser"]>;

/** The rent and price the customer is looking at. Held by the result screen, so
 *  the request for the full report can carry them. */
export interface Terms {
  rent: Paise;
  price: Paise;
}

/**
 * The customer's own price and rent, against the same two breakevens: what
 * covers the running costs, and what pays back the build as well. They are
 * always shown together, because without rent the first alone looks far easier
 * than building a station really is.
 *
 * Every answer was already worked out by the ROI engine and sent with the
 * result (domain/report/teaser.py): the sliders only pick a cell. Nothing here
 * calculates money, and moving a slider asks the server nothing.
 */
export function WhatIf({
  teaser,
  terms: { rent, price },
  onTerms,
}: {
  teaser: Teaser;
  terms: Terms;
  onTerms: (terms: Terms) => void;
}) {
  const { prices_paise, rents_paise, kwh_day, full_cost_kwh_day, max_kwh_day } = teaser.what_if;
  const [r, p] = [rents_paise.indexOf(rent), prices_paise.indexOf(price)];
  const running = kwh_day[r]?.[p] ?? null;
  const full = full_cost_kwh_day[r]?.[p] ?? null;
  const same = price === teaser.selling_paise_per_kwh && rent === teaser.rent_paise_per_month;

  return (
    <section aria-labelledby="what-if-title" className="flex flex-col gap-5">
      <div className="flex flex-col gap-2">
        <h2 id="what-if-title" className="text-[24px] font-medium">
          Try your own price and rent
        </h2>
        <p className="max-w-[720px] text-cw-muted">
          We assumed {formatRupees(teaser.rent_paise_per_month)} rent a month and a selling price of{" "}
          {formatRupees(teaser.selling_paise_per_kwh)} a unit. If you own the land and pay no rent,
          set the rent to ₹0.
        </p>
      </div>
      <div className="grid gap-5 md:grid-cols-2">
        <Slider
          id="what-if-rent"
          label="Rent"
          unit="a month"
          min={rents_paise[0]!}
          max={rents_paise.at(-1)!}
          step={rents_paise[1]! - rents_paise[0]!}
          value={rent}
          format={formatRupees}
          onChange={(v) => onTerms({ rent: v, price })}
        />
        <Slider
          id="what-if-price"
          label="Selling price"
          unit="a unit"
          min={prices_paise[0]!}
          max={prices_paise.at(-1)!}
          step={prices_paise[1]! - prices_paise[0]!}
          value={price}
          format={formatRupees}
          onChange={(v) => onTerms({ rent, price: v })}
        />
      </div>
      <div className="flex flex-wrap items-center justify-between gap-4" aria-live="polite">
        {running === null || full === null ? (
          <p className="text-[20px] text-cw-negative">
            At {formatRupees(price)} a unit, every unit sold loses money.
          </p>
        ) : (
          <Bars running={running} full={full} max={max_kwh_day} />
        )}
        {!same && (
          <button
            type="button"
            onClick={() =>
              onTerms({ rent: teaser.rent_paise_per_month, price: teaser.selling_paise_per_kwh })
            }
            className="inline-flex min-h-[44px] items-center text-cw-muted underline underline-offset-4 hover:text-cw-text"
          >
            Back to our assumptions
          </button>
        )}
      </div>
      {teaser.duty_kwh_day != null &&
        teaser.duty_full_cost_kwh_day != null &&
        teaser.breakeven_kwh_day != null &&
        teaser.full_cost_kwh_day != null && (
          <p className="max-w-[720px] text-[15px] text-cw-muted">
            Electricity duty is not included, because we have not confirmed whether it applies here.
            At 10%, the two figures at the top of this page would be about{" "}
            {Math.round(teaser.duty_kwh_day)} and {Math.round(teaser.duty_full_cost_kwh_day)} units
            a day instead of {Math.round(teaser.breakeven_kwh_day)} and{" "}
            {Math.round(teaser.full_cost_kwh_day)}.
          </p>
        )}
    </section>
  );
}

/** The two figures, side by side and the same size on purpose. */
export function Bars({
  running,
  full,
  max,
  large = false,
}: {
  running: number;
  full: number;
  max: number;
  large?: boolean;
}) {
  return (
    <div className="grid w-full gap-6 sm:grid-cols-2">
      <Bar label="To cover running costs" kwhDay={running} max={max} large={large} />
      <Bar label="To also pay back the build" kwhDay={full} max={max} large={large} />
    </div>
  );
}

function Bar({
  label,
  kwhDay,
  max,
  large,
}: {
  label: string;
  kwhDay: number;
  max: number;
  large: boolean;
}) {
  return (
    <div className="flex flex-col gap-2 border-l-2 border-cw-accent pl-5">
      <span className="text-cw-muted">{label}</span>
      <span
        className={`font-cw-mono leading-none font-medium tracking-[-0.03em] tabular-nums ${
          large ? "text-[clamp(44px,8vw,76px)] text-cw-accent" : "text-[clamp(28px,4vw,38px)]"
        }`}
      >
        {Math.round(kwhDay).toLocaleString("en-IN")}
      </span>
      <span>
        units (kWh) a day,{" "}
        {kwhDay > max
          ? "more than these chargers could deliver"
          : `${formatUtilisation(kwhDay / max)} of what the chargers could deliver`}
      </span>
    </div>
  );
}
