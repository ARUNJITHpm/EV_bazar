import type { components } from "@/api/schema";

import { dayLabel, useConsole } from "./api";
import { PanelHeader } from "./ConsoleLayout";
import { Glossary } from "./Glossary";
import { Grid, Loading } from "./kit";

type Row = components["schemas"]["ReportRow"];

const VERDICT: Record<string, string> = {
  build: "Build",
  conditional: "Conditional",
  dont: "Don't build",
};
const share = (v: number | null) => (v === null ? "—" : `${(v * 100).toFixed(1)}%`);

/** Every stored report. Leads and commissions are not tracked yet (PLAN 7). */
export function Reports() {
  const q = useConsole<Row[]>("/console/reports");
  return (
    <>
      <PanelHeader
        title="Reports"
        note="Every report stored, newest first, with the answer it gave. Open one to see exactly what the customer sees."
      />
      <Glossary terms={["Breakeven utilisation"]} />
      <Loading query={q} />
      {q.data?.length === 0 && <p className="text-[13px]">No report is stored yet.</p>}
      {q.data && q.data.length > 0 && (
        <div className="max-w-5xl">
          <Grid
            head={[
              "Made",
              "Site",
              "Answer",
              "Breakeven",
              "Low",
              "Middle",
              "High",
              "Forecast",
              "PDF",
            ]}
            right={[3, 4, 5, 6]}
            rows={q.data.map((r) => [
              dayLabel(r.created_at),
              <a
                key="open"
                href={`/report/${encodeURIComponent(r.report_id)}`}
                target="_blank"
                rel="noreferrer"
                className="underline underline-offset-2"
              >
                {r.name ?? r.report_id}
                {r.demo && " (demo)"}
              </a>,
              (r.verdict && VERDICT[r.verdict]) ?? "—",
              share(r.breakeven),
              share(r.low),
              share(r.middle),
              share(r.high),
              r.model_version === "synthetic_v0" ? "Old formula" : "Measured usage",
              r.pdf_archived ? "saved" : "—",
            ])}
          />
          <p className="mt-3 max-w-prose text-[13px] text-ink-muted">
            Breakeven, low, middle and high are shares of what the charger could sell running all
            day. Leads and commissions are not tracked yet.
          </p>
        </div>
      )}
    </>
  );
}
