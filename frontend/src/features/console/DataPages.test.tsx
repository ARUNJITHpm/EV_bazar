import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";

import { Explore, show } from "./Explore";
import { Forecast } from "./Forecast";
import { Next } from "./Next";
import { Reports } from "./Reports";
import { SpendMaps } from "./SpendMaps";
import { VahanMonthly } from "./VahanMonthly";

const FORECAST = {
  model: {
    version: "usage_v1",
    fitted_at: "2026-12-24T10:00:00Z",
    first_month: "2025-01",
    last_month: "2025-12",
    first_year_share_pct: 60,
    sizes: [{ box_kw: 60, low: 10, middle: 20, high: 30, chargers: 50, removed: 12 }],
    inside_pct: 80,
    error: 5,
    plain_error: 9,
    suppliers: ["Acme Charge"],
  },
  predictions: [{ model_version: "synthetic_v0", made: 6, checked_against_reality: 0 }],
  customer_reports: 0,
  plan: [
    { when: "now", title: "First thing", why: "Because.", who: "you", done: true },
    { when: "later", title: "Last thing", why: "Because.", who: "code", done: false },
  ],
};

const calls: string[] = [];
function serve(answers: Record<string, unknown>) {
  calls.length = 0;
  vi.stubGlobal("fetch", (url: string) => {
    calls.push(url);
    const path = url.replace("/api/internal", "").split("?")[0]!;
    return Promise.resolve(
      path in answers ? Response.json(answers[path]) : new Response("", { status: 500 }),
    );
  });
}
const page = (el: React.ReactNode, at = "/") =>
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <MemoryRouter initialEntries={[at]}>{el}</MemoryRouter>
    </QueryClientProvider>,
  );
const text = () => (document.body.textContent ?? "").replace(/\s+/g, " ");
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("opens a dataset, and searches it on the server from page one", async () => {
  serve({
    "/explore": [
      {
        key: "cea",
        title: "Electricity",
        group: "Power",
        what: "Units.",
        source: "CEA",
        rows: 120,
        newest: "2026-03-01",
        has_state: true,
      },
    ],
    "/explore/cea": {
      key: "cea",
      columns: ["State", "kWh"],
      rows: [["KERALA", 1234567]],
      total: 120,
      page: 1,
      pages: 3,
    },
  });
  page(<Explore />, "/?set=cea");
  expect(await screen.findByText("12,34,567")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Next" }));
  await waitFor(() => expect(calls.at(-1)).toContain("page=2"));
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "ker" } });
  await waitFor(() => expect(calls.at(-1)).toMatch(/page=1&q=ker$/));
});

it("shows empty, yes/no and time cells in words", () => {
  expect([show(null), show(true), show(false)]).toEqual(["—", "yes", "no"]);
  expect(show("2026-12-24T18:30+00:00")).toContain("25 Dec 2026");
  expect(show("2026-12-01")).toBe("2026-12-01");
});

it("explains the forecast from the live numbers, and every check's part in it", async () => {
  serve({ "/forecast": FORECAST });
  page(<Forecast />);
  await screen.findByText("What it predicts");
  expect(text()).toContain("12 of 62");
  expect(text()).toContain("Acme Charge");
  expect(text()).toContain("the charger's size");
  expect(text()).toContain("used in costs: 7");
  expect(text()).toContain("checked only: 18");
  expect(text()).toContain("not checked yet: 18");
});

it("orders the plan and marks what is done", async () => {
  serve({ "/forecast": FORECAST });
  page(<Next />);
  await screen.findByText("First thing");
  expect(text()).toMatch(/First thing.*Done.*Last thing.*Code/);
});

it("draws the open month apart and leaves it out of the totals line", async () => {
  serve({
    "/vahan/monthly": {
      snapshot_date: "2026-12-21",
      first_month: "2025-12",
      last_month: "2026-11",
      states: [
        {
          lgd_state_code: 32,
          state: "KERALA",
          months: [
            { month: "2026-11", evs: 900, partial: false },
            { month: "2026-12", evs: 100, partial: true },
          ],
          last_12: 9000,
          prior_12: 6000,
          growth_pct: 50,
        },
      ],
      categories: [{ label: "2WN", evs: 5 }],
      makers: [{ label: "MAKER", evs: 4 }],
      districts: [
        { district: "Kollam", state: "KERALA", last_12: 9000, prior_12: 6000, growth_pct: 50 },
      ],
    },
  });
  page(<VahanMonthly />);
  await screen.findByText("Month by month");
  expect(text()).toContain("Dec 2026: 100 so far");
  expect(text()).toContain("9,000 in 12 months, +50% on the 12 before");
  expect(document.querySelectorAll("rect[stroke-dasharray]")).toHaveLength(1);
});

it("lists stored reports and links to each", async () => {
  serve({
    "/console/reports": [
      {
        report_id: "R 1",
        created_at: "2026-12-01T00:00:00Z",
        name: "Plot",
        place: null,
        demo: true,
        verdict: "dont",
        model_version: "synthetic_v0",
        breakeven: 0.05,
        low: null,
        middle: 0.02,
        high: 0.03,
        pdf_archived: true,
      },
    ],
  });
  page(<Reports />);
  const link = await screen.findByRole("link", { name: "Plot (demo)" });
  expect(link.getAttribute("href")).toBe("/report/R%201");
  expect(text()).toContain("Don't build5.0%—2.0%3.0%");
});

it("says which paid keys are set, and says so when a page cannot load", async () => {
  serve({
    "/spend": {
      month: "2026-12",
      providers: [{ provider: "google_maps", key_set: true, monthly_cap: 1000 }],
      rows: [],
    },
  });
  page(<SpendMaps />);
  await screen.findByText("Google Maps");
  expect(text()).toContain("No paid call has been made yet.");
  cleanup();
  serve({});
  page(<Reports />);
  expect(await screen.findByText(/Could not load this/)).toBeTruthy();
});
