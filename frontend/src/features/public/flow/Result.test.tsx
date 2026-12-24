import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";

import { GROUPS, coveredIn, usageOf } from "../../animation/data";
import { Result, fullReportLink, waitlistLink } from "./Result";
import type { AssessOut } from "./state";

vi.mock("./YourDistrict", () => ({ YourDistrict: () => null }));
afterEach(cleanup);

const out: AssessOut = {
  site_id: "00000000-0000-0000-0000-000000000001",
  requests: 1,
  lgd_district_code: 555,
  district: "Ernakulam",
  state: "KERALA",
  confidence: "high",
  boundary_ambiguous: false,
  tier: 2,
  tier_why: "tariffs are loaded",
  waitlisted: false,
  waitlist_reason: null,
  teaser: {
    breakeven_utilisation: 0.05,
    breakeven_kwh_year: 1000,
    breakeven_kwh_day: 105,
    full_cost_utilisation: 0.0575,
    full_cost_kwh_day: 166,
    build_cost_paise: 182_000_000,
    connectors: 2,
    rated_kw_each: 60,
    selling_paise_per_kwh: 2200,
    sanctioned_kva: 67,
    energy_tariff_paise_per_kwh: 715,
    tariff_source: "KSEB",
    rent_paise_per_month: 4_000_000,
    duty_kwh_day: 110,
    duty_full_cost_kwh_day: 174,
    what_if: {
      prices_paise: [2100, 2200],
      rents_paise: [0, 2_000_000, 4_000_000],
      kwh_day: [
        [null, 14],
        [70, 60],
        [120, 105],
      ],
      full_cost_kwh_day: [
        [null, 75],
        [140, 121],
        [190, 166],
      ],
      max_kwh_day: 2880,
    },
    taps: [],
    notes: [],
  },
  full_report: { whatsapp_number: "910000000000", price_rupees: 4999 },
};
const show = (o: AssessOut) =>
  render(
    <MemoryRouter>
      <Result out={o} onRestart={() => {}} />
    </MemoryRouter>,
  );

it("offers the full report with the site's reference already written", () => {
  show(out);
  const link = screen.getByRole("link", { name: /Get full report/ });
  const url = new URL(link.getAttribute("href") ?? "");
  expect(url.origin + url.pathname).toBe("https://wa.me/910000000000");
  expect(url.searchParams.get("text")).toContain(out.site_id);
  expect(url.searchParams.get("text")).toContain("Ernakulam, Kerala");
  expect(document.body.textContent).toContain("₹4,999");
});

it("shows no button and no price when no number is set", () => {
  show({ ...out, full_report: null });
  expect(screen.queryByRole("link", { name: /WhatsApp/ })).toBeNull();
  expect(fullReportLink({ ...out, full_report: null })).toBeNull();
  expect(screen.getByRole("link", { name: /Read a full assessment/ })).toBeTruthy();
});

it("keeps the free result to breakeven: no sales forecast on it", () => {
  show(out);
  expect(document.body.textContent).not.toMatch(/likely range|kWh a day \(low/);
});

it("labels all 43 checks and claims none it does not have", () => {
  const all = GROUPS.flatMap((g) => g.checks);
  const uses = all.map(usageOf);
  expect(uses.filter((u) => u === "costs")).toHaveLength(7);
  expect(uses.filter((u) => u === "checked")).toHaveLength(18);
  expect(uses.filter((u) => u === "later")).toHaveLength(18);
  expect(GROUPS.reduce((n, g) => n + coveredIn(g), 0)).toBe(25);
  expect(usageOf(all.find((c) => c.label === "AADT traffic count")!)).toBe("later");
});

it("says what rent was assumed, and answers for the customer's own", () => {
  show(out);
  expect(document.body.textContent).toContain("We assumed ₹40,000 rent a month");
  const answer = () => document.querySelector("[aria-live]")!.textContent;
  expect(answer()).toContain("To cover running costs105");
  fireEvent.change(screen.getByLabelText("Rent"), { target: { value: "0" } });
  // Never the easy figure without the one that pays for the station.
  expect(answer()).toContain("To cover running costs14");
  expect(answer()).toContain("To also pay back the build75");
  fireEvent.change(screen.getByLabelText("Selling price"), { target: { value: "2100" } });
  expect(document.body.textContent).toContain("every unit sold loses money");
  fireEvent.click(screen.getByRole("button", { name: "Back to our assumptions" }));
  expect(answer()).toContain("To cover running costs105");
});

it("leads with both figures and the build cost behind the second", () => {
  show(out);
  const top = document.body.textContent!.split("Try your own price")[0];
  expect(top).toContain("To cover running costs105");
  expect(top).toContain("To also pay back the build166");
  expect(top).toContain("₹18.20 lakh");
});

it("asks for the report with the rent and price the customer chose", () => {
  show(out);
  const text = () =>
    new URL(
      screen.getByRole("link", { name: /Get full report/ }).getAttribute("href")!,
    ).searchParams.get("text")!;
  expect(text()).not.toContain("My rent");
  fireEvent.change(screen.getByLabelText("Rent"), { target: { value: "0" } });
  expect(text()).toContain("My rent: ₹0 a month.");
  expect(text()).not.toContain("My selling price");
  fireEvent.change(screen.getByLabelText("Selling price"), { target: { value: "2100" } });
  expect(text()).toContain("My selling price: ₹21 a unit.");
});

it("says so when a price would need more than the chargers can deliver", () => {
  const what_if = { ...out.teaser!.what_if, max_kwh_day: 150 };
  show({ ...out, teaser: { ...out.teaser!, what_if } });
  expect(document.body.textContent).toContain("more than these chargers could deliver");
});

it("says electricity duty is missing only while it is", () => {
  show(out);
  expect(document.body.textContent).toContain("Electricity duty is not included");
  cleanup();
  show({ ...out, teaser: { ...out.teaser!, duty_kwh_day: null } });
  expect(document.body.textContent).not.toContain("Electricity duty");
});

it("still opens a result saved by an older version of the page", () => {
  const { what_if, rent_paise_per_month: _r, full_cost_kwh_day: _f, ...old } = out.teaser!;
  show({ ...out, teaser: old as typeof out.teaser });
  expect(screen.queryByText("Try your own price and rent")).toBeNull();
  // It has no rent to state, so it must not claim we assumed none.
  expect(document.body.textContent).not.toContain("Assumed rent");
  expect(document.body.textContent).toContain("Utilisation to break even");
  cleanup();
  const { full_cost_kwh_day: _t, ...table } = what_if;
  show({ ...out, teaser: { ...old, what_if: table } as typeof out.teaser });
  expect(screen.queryByText("Try your own price and rent")).toBeNull();
});

it("gives a waitlisted customer a way to ask, with the pin's reference", () => {
  const waiting = {
    ...out,
    waitlisted: true,
    waitlist_reason: "No tariff yet.",
    teaser: null,
    full_report: null,
    waitlist_whatsapp: "910000000000",
  };
  show(waiting);
  const link = screen.getByRole("link", { name: "Tell me when it is ready" });
  expect(link.getAttribute("href")).toBe(waitlistLink(waiting));
  expect(decodeURIComponent(link.getAttribute("href")!)).toContain(out.site_id);
  cleanup();
  show({ ...waiting, waitlist_whatsapp: null });
  expect(screen.queryByRole("link", { name: "Tell me when it is ready" })).toBeNull();
});
