import type { ReactNode } from "react";

/** Small shared pieces for the console's data pages. */

export function Heading({ children }: { children: ReactNode }) {
  return <h2 className="mb-2 font-ui text-[15px] font-bold">{children}</h2>;
}

export function Loading({ query }: { query: { isPending: boolean; isError: boolean } }) {
  if (query.isPending) return <p className="text-[13px] text-ink-faint">Loading…</p>;
  if (query.isError)
    return (
      <p className="max-w-prose bg-warn-ground px-2 py-1 text-[13px] text-warn">
        Could not load this. Refresh the page; if it stays, check Overview.
      </p>
    );
  return null;
}

/** Numbers sit right, words sit left. Scrolls inside itself on a phone. */
export function Grid({
  head,
  rows,
  right = [],
}: {
  head: string[];
  rows: ReactNode[][];
  right?: number[];
}) {
  const side = (i: number) => (right.includes(i) ? "text-right tabular-nums" : "text-left");
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-t border-rule">
        <thead>
          <tr>
            {head.map((h, i) => (
              <th
                key={h}
                className={`py-1 pr-4 font-ui text-[12px] font-medium whitespace-nowrap text-ink-muted ${side(i)}`}
              >
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((cells, r) => (
            <tr key={r} className="border-t border-rule align-top">
              {cells.map((c, i) => (
                <td key={i} className={`max-w-md py-1.5 pr-4 text-[13px] ${side(i)}`}>
                  {c}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
