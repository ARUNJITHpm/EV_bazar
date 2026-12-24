import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it } from "vitest";

import { ChangeVerdict } from "./ChangeVerdict";
import { Competitors } from "./Competitors";
import { Disclosure } from "./Disclosure";
import { SAMPLES } from "./fixtures/samples";
import { Judged } from "./Judged";
import { Operators } from "./Operators";
import { boxWords, monthName, ramps, type ReportPayload } from "./payload";
import { Site } from "./Site";
import { Statistical } from "./Statistical";
import { Verdict } from "./Verdict";

/**
 * A customer's report on the measured forecast. Three things must hold: it
 * says what the range rests on (including the chargers left out), it never
 * talks like the demonstration, and an older payload still renders as before.
 */

const STATEMENT = "Based on measured usage from charging stations in Kerala.";

function measured(over: Partial<NonNullable<ReportPayload["predicted"]["basis"]>> = {}) {
  const base = SAMPLES.moderate;
  return {
    ...base,
    demo: false,
    hardware: { ...base.hardware, boxes: 1, guns_per_box: 2, box_kw: 60 },
    predicted: {
      ...base.predicted,
      model_version: "usage_v1",
      basis: {
        statement: STATEMENT,
        chargers: 50,
        removed: 12,
        first_month: "2025-01",
        last_month: "2025-12",
        inside_share_pct: 80,
        first_year_share_pct: 65,
        tested_here: true,
        ...over,
      },
    },
    competitors: { ...base.competitors, may_be_incomplete: true },
    cpo: [],
    disclosures: ["The usage records were supplied to us."],
  } satisfies ReportPayload;
}

const text = () => (document.body.textContent ?? "").replace(/\s+/g, " ");
const show = (el: React.ReactNode) => render(<MemoryRouter>{el}</MemoryRouter>);
afterEach(cleanup);

describe("the measured forecast", () => {
  it("prints its basis, what was left out, and the condition it rests on", () => {
    show(<Statistical payload={measured()} />);
    expect(text()).toContain(STATEMENT);
    expect(text()).toContain("if the charger is kept running");
    expect(text()).toContain("We left out 12 more chargers");
    expect(text()).toContain("January 2025 and December 2025");
    expect(text()).toContain("counted at 65%");
    expect(text()).not.toContain("not tested here");
    expect(text()).not.toMatch(/archetype|modelled/);
  });

  it("says so where the range was not tested", () => {
    show(
      <>
        <Verdict payload={measured({ tested_here: false })} />
        <Statistical payload={measured({ tested_here: false })} />
      </>,
    );
    expect(text()).toContain("Not tested in this state yet.");
    expect(text()).toContain("not tested here");
  });

  it("explains why nobody gets a plain BUILD", () => {
    show(<Judged payload={measured()} />);
    expect(text()).toContain("no site gets a plain BUILD");
  });

  it("does not claim that competitors move the range", () => {
    show(<ChangeVerdict payload={measured()} />);
    expect(text()).not.toContain("re-runs the demand band");
  });

  it("does not call a site that clears its bills a bet, or list that as still to do", () => {
    const p = measured();
    p.predicted = { ...p.predicted, p10: p.breakeven.utilisation + 0.01 };
    p.verdict = { ...p.verdict, value: "conditional" };
    show(
      <>
        <Verdict payload={p} />
        <ChangeVerdict payload={p} />
      </>,
    );
    expect(text()).toContain("covers its monthly bills even with slow sales");
    expect(text()).not.toMatch(/but not if it lands at the low end|remove the bet/);
    expect(text()).toContain("12 of 62 chargers of this size mostly stopped selling");
    expect(text()).toContain("would weaken the verdict");
  });

  it("does not suggest a contract that would leave less", () => {
    const p = measured();
    const scenarios = p.financials.scenarios.map((s) => ({ ...s, irr_pct: 24 }));
    p.financials = {
      ...p.financials,
      scenarios,
      anchor_note: { ...p.financials.anchor_note, irr_pct: 22 },
    };
    show(<ChangeVerdict payload={p} />);
    expect(text()).not.toContain("A fleet or campus contract");
  });

  it("draws one charger shared by its guns, not one charger per bay", () => {
    show(<Judged payload={measured()} />);
    expect(text()).toContain("The bays share one 60 kW charger");
    expect(text()).not.toContain("Each bay has its own");
  });

  it("does not deny a ramp that is over after the first year", () => {
    const plain = { ...SAMPLES.moderate.financials.scenarios[0]!.plain! };
    const flat = Array.from({ length: 11 }, (_, i) => -1_000_000 + i * 200_000);
    expect(ramps({ ...plain, cumulative_paise: flat })).toBe(false);
    const slowStart = flat.map((v, i) => (i === 0 ? v : v - 80_000));
    expect(ramps({ ...plain, cumulative_paise: slowStart })).toBe(true);
  });

  it("labels later-year growth as an assumption", () => {
    const p = measured();
    p.financials = {
      ...p.financials,
      growth_scenario: {
        assumed_growth_pct: 10,
        first_growth_year: 3,
        last_growth_year: 7,
        kwh_day_final: 145,
        cash_paise_year_final: 50_000_000,
        npv_paise: 1,
      },
    };
    p.demand = {
      ...p.demand,
      recent: { through_month: "2026-11", last_12: 150, prior_12: 100, growth_pct: 50 },
    };
    show(<ChangeVerdict payload={p} />);
    expect(text()).toContain("our assumption, not a forecast");
    expect(text()).toContain("+50% in the year to November 2026");
  });

  it("invents no operator terms and warns the station list may miss some", () => {
    show(
      <>
        <Operators payload={measured()} />
        <Competitors payload={measured()} />
      </>,
    );
    expect(text()).toContain("No operator terms are on file");
    expect(text()).not.toMatch(/placeholder|Demonstration|ranked/i);
    expect(text()).toContain("there may be stations nearby that it misses");
  });

  it("prints its own disclosures and drops the note to ourselves", () => {
    show(<Disclosure payload={measured()} />);
    expect(text()).toContain("The usage records were supplied to us.");
    expect(text()).not.toMatch(/demonstration|real client/i);
  });

  it("labels every check with what it does", () => {
    const p = measured();
    p.site_facts = p.site_facts.map((f, i) => ({ ...f, use: i === 0 ? "costs" : "checked" }));
    show(<Site payload={p} />);
    expect(screen.getAllByText("used in costs")).toHaveLength(1);
    expect(text()).toContain("it does not change a number");
    expect(text()).not.toContain("archetype");
  });
});

describe("older payloads", () => {
  it("render without any of it", () => {
    show(
      <>
        <Statistical payload={SAMPLES.build} />
        <Judged payload={SAMPLES.build} />
        <Site payload={SAMPLES.build} />
      </>,
    );
    expect(text()).toContain("modelled, not measured");
    expect(text()).not.toMatch(/kept running|no site gets a plain BUILD|checked only/);
  });
});

it("names hardware and months in words", () => {
  expect(boxWords(measured().hardware)).toBe("1 × 60 kW charger with 2 guns");
  expect(boxWords({ connectors: 2, rated_kw_each: 60, sanctioned_kva_full: 1 })).toBe("2 × 60 kW");
  expect(monthName("2026-10")).toBe("October 2026");
});
