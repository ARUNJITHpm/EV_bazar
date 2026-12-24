import { useState } from "react";

import { formatRupees, type Paise } from "../../../lib/money";
import { formatUtilisation } from "../../../lib/units";
import { Slider } from "./Question";
import type { AssessOut } from "./state";

type Teaser = NonNullable<AssessOut["teaser"]>;

/**
 * The customer's own price and rent, against the same breakeven.
 *
 * Every answer was already worked out by the ROI engine and sent with the
 * result (domain/report/teaser.py): the sliders only pick a cell. Nothing here
 * calculates money, and moving a slider asks the server nothing.
 */
export function WhatIf({ teaser }: { teaser: Teaser }) {
  const { prices_paise, rents_paise, kwh_day, max_kwh_day } = teaser.what_if;
  const [price, setPrice] = useState<Paise>(teaser.selling_paise_per_kwh);
  const [rent, setRent] = useState<Paise>(teaser.rent_paise_per_month);

  const answer = kwh_day[rents_paise.indexOf(rent)]?.[prices_paise.indexOf(price)] ?? null;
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
          set the rent to ₹0: it often changes the answer more than anything else.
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
          onChange={setRent}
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
          onChange={setPrice}
        />
      </div>
      <div className="flex flex-wrap items-center justify-between gap-4" aria-live="polite">
        {answer === null ? (
          <p className="text-[20px] text-cw-negative">
            At {formatRupees(price)} a unit, every unit sold loses money.
          </p>
        ) : (
          <p className="text-[20px]">
            Your site would need to sell about{" "}
            <span className="font-cw-mono font-medium">{Math.round(answer)}</span> units (kWh) a day
            to cover its running costs, {formatUtilisation(answer / max_kwh_day)} of what it could
            deliver.
          </p>
        )}
        {!same && (
          <button
            type="button"
            onClick={() => {
              setPrice(teaser.selling_paise_per_kwh);
              setRent(teaser.rent_paise_per_month);
            }}
            className="inline-flex min-h-[44px] items-center text-cw-muted underline underline-offset-4 hover:text-cw-text"
          >
            Back to our assumptions
          </button>
        )}
      </div>
      <p className="max-w-[720px] text-[15px] text-cw-muted">
        This covers running costs only, not the cost of building the station.
        {teaser.duty_kwh_day != null &&
          teaser.breakeven_kwh_day != null &&
          ` Electricity duty is not included, because we have not confirmed whether it applies here. At 10%, the figure at the top of this page would be about ${Math.round(teaser.duty_kwh_day)} units a day instead of ${Math.round(teaser.breakeven_kwh_day)}.`}
      </p>
    </section>
  );
}
