import type { components } from "@/api/schema";
import { formatRupees } from "@/lib/money";

import { monthLabel, useConsole } from "./api";
import { Grid, Heading, Loading } from "./kit";

type Out = components["schemas"]["PaidUseOut"];

const NAME: Record<string, string> = {
  ola_maps: "Ola Maps",
  mappls: "Mappls",
  google_maps: "Google Maps",
};

/** The spend meter's own rows. ``kind`` splits map calls from AI model calls:
 *  only the second kind names a model. */
export function Spend({ kind }: { kind: "maps" | "llm" }) {
  const q = useConsole<Out>("/spend");
  const d = q.data;
  if (!d) return <Loading query={q} />;
  const rows = d.rows.filter((r) => (r.model !== null) === (kind === "llm"));
  const month = rows.filter((r) => r.month === d.month).reduce((t, r) => t + r.cost_paise, 0);
  return (
    <div className="max-w-3xl">
      <p className="mb-6 text-[15px]">
        Spent this month: <strong>{formatRupees(month)}</strong>
      </p>
      {kind === "maps" && (
        <section className="mb-8">
          <Heading>Paid providers on this server</Heading>
          <Grid
            head={["Provider", "Key", "Monthly limit, calls"]}
            right={[2]}
            rows={d.providers.map((p) => [
              NAME[p.provider] ?? p.provider,
              p.key_set ? "set" : "not set",
              p.monthly_cap?.toLocaleString("en-IN") ?? "—",
            ])}
          />
        </section>
      )}
      {rows.length === 0 ? (
        <p className="text-[13px] text-ink-muted">No paid call has been made yet.</p>
      ) : (
        <Grid
          head={["Month", "Provider", "Used for", "Calls", "Cost"]}
          right={[3, 4]}
          rows={rows.map((r) => [
            monthLabel(r.month),
            NAME[r.provider] ?? r.provider,
            r.model ? `${r.operation} (${r.model})` : r.operation,
            r.calls.toLocaleString("en-IN"),
            formatRupees(r.cost_paise),
          ])}
        />
      )}
    </div>
  );
}
