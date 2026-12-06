import { useState, type ReactNode } from "react";
import { useParams } from "react-router-dom";
import { useMutation, useQuery } from "@tanstack/react-query";

import { formatRupees, rupeesToPaise } from "../../../lib/money";
import { areaToM2, m2ToArea, type AreaUnit } from "../../../lib/units";
import { PublicHeader } from "../PublicHeader";

/**
 * The customer details link - /details/:token (api/internal/details.py).
 *
 * Owner's call, 2026-12-06: what only someone standing on the plot knows is
 * asked here, by a private link sent after the customer is a lead, never as
 * extra screens in the public assessment. Every question has "Don't know",
 * because a guess typed to get past a form is worse than a gap the report
 * names. No dropdowns and 56px taps, as in the assessment (IMPLEMENT.md):
 * the customer may be standing at the gate holding a phone.
 *
 * Fetches with plain fetch and local types, like the console panels, until
 * `npm run api:generate` has these routes.
 */

type YesNo = boolean | null;

export type DetailsAnswers = {
  submitted_on: string;
  entry_exit_width_m: number | null;
  parking_spaces: number | null;
  plot_area_m2: number | null;
  owns_land: boolean | null;
  rent_paise_per_month: number | null;
  night_lit: YesNo;
  signal_good: YesNo;
  second_entrance: YesNo;
};
type DetailsView = { place: string | null; answers: DetailsAnswers | null };
type DetailsIn = Omit<DetailsAnswers, "submitted_on">;

const ENDPOINT = (token: string) => `/api/internal/details/${encodeURIComponent(token)}`;

const inputCls =
  "min-h-[56px] w-full border border-cw-line bg-cw-surface px-5 text-[18px] text-cw-text tabular-nums placeholder:text-cw-muted focus:border-cw-slate focus:outline-none";
const primaryCls =
  "inline-flex min-h-[58px] items-center justify-center bg-cw-accent px-7 text-[17px] font-semibold text-cw-ground transition-[filter] duration-200 hover:brightness-107 disabled:cursor-not-allowed disabled:opacity-40";
const choiceCls = (on: boolean) =>
  `inline-flex min-h-[56px] items-center justify-center border px-5 text-[17px] transition-colors duration-200 ${
    on
      ? "border-cw-accent bg-cw-surface-2 text-cw-text"
      : "border-cw-line bg-cw-surface text-cw-text hover:border-cw-slate"
  }`;

/** A number the customer typed, or null for blank / not a number. */
function num(raw: string): number | null {
  const n = Number(raw.replace(/,/g, "").trim());
  return raw.trim() === "" || !Number.isFinite(n) || n < 0 ? null : n;
}
const show = (n: number | null | undefined) => (n == null ? "" : String(Math.round(n * 10) / 10));

export function Details() {
  const { token = "" } = useParams();
  const q = useQuery({
    queryKey: ["details", token],
    retry: false,
    queryFn: async () => {
      const res = await fetch(ENDPOINT(token));
      if (res.status === 404) return "invalid" as const;
      if (!res.ok) throw new Error(`details returned ${res.status}`);
      return (await res.json()) as DetailsView;
    },
  });

  return (
    <div className="cw-surface-root relative flex min-h-dvh flex-col bg-cw-ground font-cw-sans text-[17px] leading-[1.6] text-cw-text antialiased">
      <PublicHeader />
      <main className="public-container flex flex-grow flex-col pt-[clamp(24px,5vw,56px)] pb-[clamp(96px,10vw,120px)]">
        {q.isPending && <p className="text-cw-muted">Loading your site…</p>}
        {q.isError && (
          <p className="text-cw-muted">
            We could not load this page. Check your connection and open the link again.
          </p>
        )}
        {q.data === "invalid" && (
          <div className="flex max-w-[620px] flex-col gap-4">
            <h1 className="text-[clamp(28px,4vw,40px)] leading-[1.2] font-medium">
              This link is not valid
            </h1>
            <p className="text-cw-muted">
              It may have been copied only in part. Ask us to send it again.
            </p>
          </div>
        )}
        {q.data && q.data !== "invalid" && <DetailsForm token={token} view={q.data} />}
      </main>
    </div>
  );
}

function DetailsForm({ token, view }: { token: string; view: DetailsView }) {
  const prev = view.answers;
  const [width, setWidth] = useState(show(prev?.entry_exit_width_m));
  const [parking, setParking] = useState(show(prev?.parking_spaces));
  const [areaUnit, setAreaUnit] = useState<AreaUnit>("m2");
  const [area, setArea] = useState(show(prev?.plot_area_m2));
  const [land, setLand] = useState<"own" | "rent" | null>(
    prev?.owns_land ? "own" : prev?.rent_paise_per_month != null ? "rent" : null,
  );
  const [rent, setRent] = useState(
    prev?.rent_paise_per_month != null ? String(prev.rent_paise_per_month / 100) : "",
  );
  const [lit, setLit] = useState<YesNo>(prev?.night_lit ?? null);
  const [signal, setSignal] = useState<YesNo>(prev?.signal_good ?? null);
  const [second, setSecond] = useState<YesNo>(prev?.second_entrance ?? null);
  const [saved, setSaved] = useState<DetailsAnswers | null>(null);

  const changeUnit = (unit: AreaUnit) => {
    const value = num(area);
    if (value != null) setArea(show(m2ToArea(areaToM2(value, areaUnit), unit)));
    setAreaUnit(unit);
  };

  const areaValue = num(area);
  const rentValue = num(rent);
  const body: DetailsIn = {
    entry_exit_width_m: num(width) || null,
    parking_spaces: num(parking) == null ? null : Math.round(num(parking)!),
    plot_area_m2: areaValue ? areaToM2(areaValue, areaUnit) : null,
    owns_land: land === "own" ? true : land === "rent" ? false : null,
    rent_paise_per_month: land === "rent" && rentValue != null ? rupeesToPaise(rentValue) : null,
    night_lit: lit,
    signal_good: signal,
    second_entrance: second,
  };
  const anything = Object.values(body).some((v) => v !== null);

  const send = useMutation({
    mutationFn: async () => {
      const res = await fetch(ENDPOINT(token), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (res.status === 429)
        throw new Error("Too many tries from this connection. Please try again later.");
      if (!res.ok)
        throw new Error("Some answers could not be saved. Check the numbers and try again.");
      return ((await res.json()) as DetailsView).answers;
    },
    onSuccess: (answers) => {
      setSaved(answers);
      window.scrollTo({ top: 0 });
    },
  });

  if (saved) {
    return (
      <div className="flex max-w-[720px] flex-col gap-6">
        <h1 className="text-[clamp(30px,4.5vw,46px)] leading-[1.15] font-medium">
          Thank you. Your answers are saved.
        </h1>
        <p className="text-cw-muted">
          Your site report will use them in place of our standard assumptions, marked as stated by
          you. If anything changes, open this link again and update it.
        </p>
        <Summary answers={saved} />
        <div>
          <button type="button" className={choiceCls(false)} onClick={() => setSaved(null)}>
            Change my answers
          </button>
        </div>
      </div>
    );
  }

  return (
    <form
      className="flex max-w-[760px] flex-col gap-[clamp(28px,4vw,40px)]"
      onSubmit={(e) => {
        e.preventDefault();
        if (anything) send.mutate();
      }}
    >
      <header className="flex flex-col gap-3">
        {view.place && (
          <span className="font-cw-mono text-[14px] tracking-[0.1em] text-cw-muted uppercase">
            Your site · {view.place}
          </span>
        )}
        <h1 className="text-[clamp(30px,4.5vw,46px)] leading-[1.15] font-medium text-balance">
          A few things only you can tell us about the site
        </h1>
        <p className="max-w-[62ch] text-cw-muted">
          Maps cannot see these. Answer what you know and tap “Don’t know” for the rest. It takes
          about two minutes.
          {prev && ` You last answered on ${prev.submitted_on}; your answers are filled in below.`}
        </p>
      </header>

      <Question
        id="width"
        title="How wide is the gate or entrance?"
        hint="In metres, at the narrowest point. A normal car is about 2 m wide."
      >
        <NumberField id="width" unit="m" value={width} onChange={setWidth} />
      </Question>

      <Question
        id="parking"
        title="How many cars can park or wait on the plot?"
        hint="Not counting the charging bays themselves."
      >
        <NumberField id="parking" unit="cars" value={parking} onChange={setParking} step="1" />
      </Question>

      <Question id="area" title="How big is the plot?">
        <div className="flex flex-wrap gap-3">
          {(
            [
              ["m2", "m²"],
              ["sqft", "sq ft"],
              ["cent", "cents"],
            ] as const
          ).map(([unit, label]) => (
            <button
              key={unit}
              type="button"
              aria-pressed={areaUnit === unit}
              className={choiceCls(areaUnit === unit)}
              onClick={() => changeUnit(unit)}
            >
              {label}
            </button>
          ))}
        </div>
        <NumberField
          id="area"
          unit={areaUnit === "m2" ? "m²" : areaUnit === "sqft" ? "sq ft" : "cents"}
          value={area}
          onChange={setArea}
        />
      </Question>

      <Question id="land" title="Do you own the land or pay rent for it?">
        <div className="flex flex-wrap gap-3">
          <button
            type="button"
            aria-pressed={land === "own"}
            className={choiceCls(land === "own")}
            onClick={() => setLand("own")}
          >
            I own it
          </button>
          <button
            type="button"
            aria-pressed={land === "rent"}
            className={choiceCls(land === "rent")}
            onClick={() => setLand("rent")}
          >
            I pay rent
          </button>
          <button
            type="button"
            aria-pressed={land === null}
            className={choiceCls(land === null)}
            onClick={() => setLand(null)}
          >
            Don’t know
          </button>
        </div>
        {land === "rent" && (
          <label className="flex flex-col gap-2" htmlFor="rent">
            <span className="text-[15px] text-cw-muted">Rent per month, in rupees</span>
            <NumberField id="rent" unit="₹ / month" value={rent} onChange={setRent} step="1" />
          </label>
        )}
      </Question>

      <YesNoQuestion id="lit" title="Is the site lit at night?" value={lit} onChange={setLit} />
      <YesNoQuestion
        id="signal"
        title="Is the phone signal good at the site?"
        hint="Can you make a call and load a web page standing where the chargers would go?"
        value={signal}
        onChange={setSignal}
      />
      <YesNoQuestion
        id="second"
        title="Is there a second way in, from another road or lane?"
        value={second}
        onChange={setSecond}
      />

      <div className="flex flex-col gap-3 border-t border-cw-line pt-8">
        {send.isError && <p className="text-cw-accent">{(send.error as Error).message}</p>}
        <div>
          <button type="submit" className={primaryCls} disabled={!anything || send.isPending}>
            {send.isPending ? "Saving…" : "Save my answers"}
          </button>
        </div>
        {!anything && (
          <p className="text-[15px] text-cw-muted">Answer at least one question to save.</p>
        )}
      </div>
    </form>
  );
}

function Question({
  id,
  title,
  hint,
  children,
}: {
  id: string;
  title: string;
  hint?: string;
  children: ReactNode;
}) {
  return (
    <fieldset className="flex flex-col gap-4 border border-cw-line bg-cw-surface p-6 sm:p-8">
      <legend className="sr-only">{title}</legend>
      <div className="flex flex-col gap-1">
        <h2 id={`${id}-q`} className="text-[21px] leading-[1.35] font-medium">
          {title}
        </h2>
        {hint && <p className="text-[15px] text-cw-muted">{hint}</p>}
      </div>
      {children}
    </fieldset>
  );
}

function NumberField({
  id,
  unit,
  value,
  onChange,
  step = "any",
}: {
  id: string;
  unit: string;
  value: string;
  onChange: (v: string) => void;
  step?: string;
}) {
  return (
    <div className="flex items-center gap-3">
      <input
        id={id}
        aria-labelledby={`${id}-q`}
        type="number"
        inputMode="decimal"
        min="0"
        step={step}
        placeholder="Don’t know"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className={`${inputCls} max-w-[240px]`}
      />
      <span className="text-cw-muted">{unit}</span>
    </div>
  );
}

function YesNoQuestion({
  id,
  title,
  hint,
  value,
  onChange,
}: {
  id: string;
  title: string;
  hint?: string;
  value: YesNo;
  onChange: (v: YesNo) => void;
}) {
  const options: [YesNo, string][] = [
    [true, "Yes"],
    [false, "No"],
    [null, "Don’t know"],
  ];
  return (
    <Question id={id} title={title} hint={hint}>
      <div className="flex flex-wrap gap-3" role="group" aria-labelledby={`${id}-q`}>
        {options.map(([v, label]) => (
          <button
            key={label}
            type="button"
            aria-pressed={value === v}
            className={choiceCls(value === v)}
            onClick={() => onChange(v)}
          >
            {label}
          </button>
        ))}
      </div>
    </Question>
  );
}

const yn = (v: YesNo, yes: string, no: string) => (v == null ? "Don’t know" : v ? yes : no);

/** What was saved, in the customer's words. Shared with the console panel. */
export function Summary({ answers }: { answers: DetailsAnswers }) {
  const rows: [string, string][] = [
    [
      "Gate width",
      answers.entry_exit_width_m == null ? "Don’t know" : `${answers.entry_exit_width_m} m`,
    ],
    [
      "Cars that can park",
      answers.parking_spaces == null ? "Don’t know" : String(answers.parking_spaces),
    ],
    [
      "Plot size",
      answers.plot_area_m2 == null
        ? "Don’t know"
        : `${Math.round(answers.plot_area_m2).toLocaleString("en-IN")} m²`,
    ],
    [
      "Land",
      answers.owns_land
        ? "Owned"
        : answers.rent_paise_per_month != null
          ? `Rented, ${formatRupees(answers.rent_paise_per_month)} a month`
          : "Don’t know",
    ],
    ["Lit at night", yn(answers.night_lit, "Yes", "No")],
    ["Phone signal", yn(answers.signal_good, "Good", "Weak")],
    ["Second way in", yn(answers.second_entrance, "Yes", "No")],
  ];
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-2 border-t border-cw-line pt-4">
      {rows.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-cw-muted">{k}</dt>
          <dd className="tabular-nums">{v}</dd>
        </div>
      ))}
    </dl>
  );
}
