import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";

import type { components } from "@/api/schema";
import { cn } from "@/lib/utils";

import { dayLabel, useConsole } from "./api";
import { PanelHeader } from "./ConsoleLayout";
import { Loading } from "./kit";

type Dataset = components["schemas"]["DatasetOut"];
type Rows = components["schemas"]["DatasetRows"];

const STATES = [
  { code: "", name: "All states" },
  { code: "32", name: "Kerala" },
  { code: "33", name: "Tamil Nadu" },
];

/** Every dataset we hold, opened row by row. The choice lives in the address,
 *  so a view can be bookmarked and the back button works. */
export function Explore() {
  const [params, setParams] = useSearchParams();
  const list = useConsole<Dataset[]>("/explore");
  const key = params.get("set") ?? "vahan-monthly";
  const current = list.data?.find((d) => d.key === key);

  const groups = new Map<string, Dataset[]>();
  for (const d of list.data ?? []) groups.set(d.group, [...(groups.get(d.group) ?? []), d]);

  return (
    <>
      <PanelHeader
        title="All data"
        note="Everything we have scraped or typed in, row by row. Pick a dataset, then search it."
      />
      <Loading query={list} />
      {list.data && (
        <div className="grid max-w-4xl gap-x-8 gap-y-4 sm:grid-cols-2">
          {[...groups].map(([group, sets]) => (
            <section key={group}>
              <h2 className="mb-1 font-ui text-[13px] font-bold">{group}</h2>
              {sets.map((d) => (
                <button
                  key={d.key}
                  type="button"
                  aria-pressed={d.key === key}
                  onClick={() => setParams({ set: d.key })}
                  className={cn(
                    "flex w-full items-baseline justify-between gap-3 border-t border-rule px-2 py-2 text-left hover:bg-ground-sunk",
                    d.key === key && "bg-ground-sunk font-bold",
                  )}
                >
                  <span className="text-[13px]">{d.title}</span>
                  <span className="shrink-0 text-[12px] text-ink-muted tabular-nums">
                    {d.rows.toLocaleString("en-IN")}
                  </span>
                </button>
              ))}
            </section>
          ))}
        </div>
      )}
      {current && <Table key={current.key} dataset={current} />}
      <p className="mt-8 max-w-prose text-[13px] text-ink-muted">
        Not here: station owners' phone numbers and bills, which stay private, and the monthly
        charger usage behind the forecast, which is kept in files on the laptop and not in this
        database. Its results are on the Forecast page.
      </p>
    </>
  );
}

function Table({ dataset }: { dataset: Dataset }) {
  const [typed, setTyped] = useState("");
  const [q, setQ] = useState("");
  const [state, setState] = useState("");
  const [page, setPage] = useState(1);

  // Search once the typing pauses, not on every letter.
  useEffect(() => {
    const t = setTimeout(() => {
      setQ(typed.trim());
      setPage(1);
    }, 350);
    return () => clearTimeout(t);
  }, [typed]);

  const search = new URLSearchParams({ page: String(page) });
  if (q) search.set("q", q);
  if (state) search.set("state", state);
  const rows = useConsole<Rows>(`/explore/${dataset.key}?${search}`);
  const d = rows.data;
  const box = "min-h-9 border border-rule bg-ground px-2 text-[13px]";

  return (
    <section className="mt-8">
      <h2 className="font-ui text-[17px] font-bold">{dataset.title}</h2>
      <p className="mt-1 max-w-prose text-[13px] text-ink-muted">{dataset.what}</p>
      <p className="mt-1 text-[13px] text-ink-muted">
        Source: {dataset.source}
        {dataset.newest && `. Newest: ${dayLabel(dataset.newest)}`}
      </p>
      <div className="my-3 flex flex-wrap items-center gap-3">
        <input
          type="search"
          aria-label={`Search ${dataset.title}`}
          placeholder="Search"
          value={typed}
          onChange={(e) => setTyped(e.target.value)}
          className={box}
        />
        {dataset.has_state && (
          <select
            aria-label="State"
            value={state}
            onChange={(e) => {
              setState(e.target.value);
              setPage(1);
            }}
            className={box}
          >
            {STATES.map((s) => (
              <option key={s.code} value={s.code}>
                {s.name}
              </option>
            ))}
          </select>
        )}
        {d && (
          <span className="text-[13px] text-ink-muted" aria-live="polite">
            {d.total.toLocaleString("en-IN")} rows
          </span>
        )}
      </div>
      <Loading query={rows} />
      {d && d.total === 0 && <p className="text-[13px]">No rows match.</p>}
      {d && d.total > 0 && (
        <div className={cn("overflow-x-auto", rows.isPlaceholderData && "opacity-50")}>
          <table className="border-t border-rule">
            <thead>
              <tr>
                {d.columns.map((c) => (
                  <th
                    key={c}
                    className="py-1 pr-5 text-left font-ui text-[12px] font-medium whitespace-nowrap text-ink-muted"
                  >
                    {c}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {d.rows.map((cells, r) => (
                <tr key={r} className="border-t border-rule align-top">
                  {cells.map((c, i) => (
                    <td
                      key={i}
                      className={cn(
                        "max-w-xs py-1.5 pr-5 text-[13px] break-words",
                        typeof c === "number" && "text-right tabular-nums",
                        typeof c === "string" && c.length < 24 && "whitespace-nowrap",
                      )}
                    >
                      {show(c)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {d && d.pages > 1 && (
        <div className="mt-3 flex items-center gap-4 text-[13px]">
          <button
            type="button"
            disabled={page <= 1}
            onClick={() => setPage(page - 1)}
            className="min-h-9 border border-rule px-3 disabled:opacity-40"
          >
            Previous
          </button>
          <span className="tabular-nums">
            Page {d.page.toLocaleString("en-IN")} of {d.pages.toLocaleString("en-IN")}
          </span>
          <button
            type="button"
            disabled={page >= d.pages}
            onClick={() => setPage(page + 1)}
            className="min-h-9 border border-rule px-3 disabled:opacity-40"
          >
            Next
          </button>
        </div>
      )}
    </section>
  );
}

export function show(cell: string | number | boolean | null): string {
  if (cell === null || cell === "") return "—";
  if (typeof cell === "boolean") return cell ? "yes" : "no";
  if (typeof cell === "number") return cell.toLocaleString("en-IN", { maximumFractionDigits: 5 });
  // Database times are UTC; the reader is in India.
  if (/^\d{4}-\d\d-\d\d[T ]\d\d:\d\d/.test(cell)) {
    const at = new Date(cell.replace(" ", "T"));
    return at.toLocaleString("en-IN", {
      timeZone: "Asia/Kolkata",
      day: "numeric",
      month: "short",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    });
  }
  return cell;
}
