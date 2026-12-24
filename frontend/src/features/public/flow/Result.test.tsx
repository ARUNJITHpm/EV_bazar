import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";

import { GROUPS, coveredIn, usageOf } from "../../animation/data";
import { Result, fullReportLink } from "./Result";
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
    breakeven_kwh_day: 3,
    connectors: 2,
    rated_kw_each: 60,
    selling_paise_per_kwh: 2200,
    sanctioned_kva: 67,
    energy_tariff_paise_per_kwh: 715,
    tariff_source: "KSEB",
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
