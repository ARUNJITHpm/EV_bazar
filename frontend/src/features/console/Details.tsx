import { useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { PanelHeader } from "./ConsoleLayout";

/**
 * Customer details links (api/internal/details.py) - owner's call, 2026-12-06.
 *
 * Every recent pin from the public assessment, newest first, with the private
 * link to send that customer (WhatsApp, SMS, email - anything) and what they
 * have answered so far. The link only ever reaches its own site.
 */

type Answers = {
  submitted_on: string;
  entry_exit_width_m: number | null;
  parking_spaces: number | null;
  plot_area_m2: number | null;
  owns_land: boolean | null;
  rent_paise_per_month: number | null;
  night_lit: boolean | null;
  signal_good: boolean | null;
  second_entrance: boolean | null;
};
type Assessment = {
  space: string | null;
  transformer_kva: number | null;
  transformer_distance_m: number | null;
  intent: string | null;
};
type Lead = {
  site_id: string;
  place: string | null;
  lat: number | null;
  lng: number | null;
  requests: number;
  last_requested_at: string;
  link: string;
  answers: Answers | null;
  assessment: Assessment | null;
};

const ANSWER_KEYS = [
  "entry_exit_width_m",
  "parking_spaces",
  "plot_area_m2",
  "owns_land",
  "night_lit",
  "signal_good",
  "second_entrance",
] as const;

function answered(a: Answers): number {
  return ANSWER_KEYS.filter((k) => a[k] !== null).length;
}

const SPACE: Record<string, string> = {
  small: "A couple of car parks",
  medium: "A corner of a plot",
  large: "An open site",
};

/** The public assessment's answers in one line each; skipped ones are left out. */
export function assessmentLines(a: Assessment | null): string[] {
  if (!a) return [];
  const transformer = [
    a.transformer_kva != null && `${a.transformer_kva} kVA`,
    a.transformer_distance_m != null && `${a.transformer_distance_m} m away`,
  ].filter(Boolean);
  return [
    a.space ? (SPACE[a.space] ?? a.space) : "",
    transformer.length ? `Transformer ${transformer.join(", ")}` : "",
    a.intent ? `Aim: ${a.intent}` : "",
  ].filter(Boolean);
}

export function Details() {
  const q = useQuery({
    queryKey: ["console-details"],
    queryFn: async () => {
      const res = await fetch("/api/internal/console/details", { credentials: "include" });
      if (!res.ok) throw new Error(`details returned ${res.status}`);
      return (await res.json()) as Lead[];
    },
  });

  return (
    <>
      <PanelHeader
        title="Customer details"
        note="Send a customer their link and they fill in what only they know: gate width, parking, plot size, rent, lighting, phone signal, a second way in. Their answers replace 'not assessed' and our default rent in the site report, marked as stated by the customer. Each link opens only its own site. The code under each place is the reference a customer quotes on WhatsApp, and what the report script asks for."
      />
      {q.isPending && <p className="font-data text-[13px] text-ink-faint">…</p>}
      {q.isError && (
        <p className="max-w-prose bg-warn-ground px-2 py-1 font-data text-[13px] text-warn">
          Could not load the list: {(q.error as Error).message}
        </p>
      )}
      {q.data && q.data.length === 0 && (
        <p className="max-w-prose text-[13px] text-ink-muted">
          No customer has dropped a pin yet. Each pin on the assessment page shows up here with its
          link.
        </p>
      )}
      {q.data && q.data.length > 0 && (
        <div className="max-w-5xl overflow-x-auto">
          <table className="w-full border-t border-rule text-left">
            <thead>
              <tr className="font-ui text-[10px] tracking-[0.08em] text-ink-faint uppercase">
                <th className="py-1 font-medium">Site</th>
                <th className="py-1 font-medium">Last asked</th>
                <th className="py-1 font-medium">On the site</th>
                <th className="py-1 font-medium">By link</th>
                <th className="py-1 font-medium">Link</th>
              </tr>
            </thead>
            <tbody>
              {q.data.map((lead) => (
                <tr key={lead.site_id} className="border-t border-rule align-top">
                  <td className="py-2 pr-4 text-[13px]">
                    {lead.place ?? "Outside our districts"}
                    {lead.lat != null && lead.lng != null && (
                      <span className="block font-data text-[12px] text-ink-faint">
                        {lead.lat.toFixed(5)}, {lead.lng.toFixed(5)}
                        {lead.requests > 1 && ` · asked ${lead.requests}×`}
                      </span>
                    )}
                    <span className="block font-data text-[11px] text-ink-faint select-all">
                      {lead.site_id}
                    </span>
                  </td>
                  <td className="py-2 pr-4 font-data text-[13px] whitespace-nowrap">
                    {new Date(lead.last_requested_at).toLocaleDateString("en-IN", {
                      day: "numeric",
                      month: "short",
                    })}
                  </td>
                  <td className="py-2 pr-4 text-[13px]">
                    {assessmentLines(lead.assessment).map((line) => (
                      <span key={line} className="block">
                        {line}
                      </span>
                    ))}
                    {!lead.assessment && <span className="text-ink-faint">Not answered</span>}
                  </td>
                  <td className="py-2 pr-4 text-[13px]">
                    {lead.answers ? (
                      <>
                        {answered(lead.answers)} of 7 answered
                        <span className="block font-data text-[12px] text-ink-faint">
                          on {lead.answers.submitted_on}
                        </span>
                      </>
                    ) : (
                      <span className="text-ink-faint">Not yet</span>
                    )}
                  </td>
                  <td className="py-2">
                    <CopyLink path={lead.link} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

function CopyLink({ path }: { path: string }) {
  const url = `${window.location.origin}${path}`;
  const [copied, setCopied] = useState(false);
  return (
    <div className="flex items-center gap-2">
      <button
        type="button"
        className="border border-rule px-2 py-1 font-ui text-[12px] hover:bg-ink/5"
        onClick={() => {
          void navigator.clipboard
            .writeText(url)
            .then(() => {
              setCopied(true);
              window.setTimeout(() => setCopied(false), 1500);
            })
            .catch(() => window.prompt("Copy this link", url));
        }}
      >
        {copied ? "Copied" : "Copy link"}
      </button>
      <a href={path} target="_blank" rel="noreferrer" className="font-ui text-[12px] underline">
        Open
      </a>
    </div>
  );
}
