import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";

import { api } from "@/api/client";
import type { components } from "@/api/schema";
import { useFeatures } from "@/lib/features";
import { cn } from "@/lib/utils";

import { PanelHeader } from "./ConsoleLayout";
import { Glossary } from "./Glossary";

/** PART C.0 — health, spend, and the poller heartbeat. */
export function Overview() {
  const { scraperEnabled } = useFeatures();
  const ready = useQuery({
    queryKey: ["readyz"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/internal/readyz");
      if (error) throw new Error("readiness check failed");
      return data;
    },
    refetchInterval: 30_000,
  });

  const poller = useQuery({
    queryKey: ["poller-health"],
    // Status scraping is deferred: the endpoint does not exist until it is on.
    enabled: scraperEnabled,
    // A 503 here is meaningful data (the poller is silent), not a failure to
    // fetch — so it must not be thrown away as an error.
    queryFn: async () => {
      const res = await fetch("/api/internal/poller/health", { credentials: "include" });
      return (await res.json()) as {
        alive: boolean;
        never_run: boolean;
        threshold_minutes: number;
        stale_sources: string[];
        sources: {
          source: string;
          pollable: boolean;
          blocking_reason: string | null;
          last_success_at: string | null;
          last_error: string | null;
          events_last_run: number;
          connectors_last_run: number;
          raw_pages_last_run: number;
          silent_for_seconds: number | null;
          stale: boolean;
        }[];
      };
    },
    refetchInterval: 60_000,
  });

  return (
    <>
      <PanelHeader
        title="Overview"
        note={
          scraperEnabled
            ? "Is the system alive, is it recording, and what has it spent. The poller heartbeat is shown even when nothing is wrong, because for a recorder the failure mode is silence rather than errors — a poller that died quietly loses history that cannot be re-acquired."
            : "Is the system alive, and what has it spent. Status scraping is deferred to a later stage, so there is no poller to report."
        }
      />
      <Glossary
        terms={
          scraperEnabled
            ? ["Poller", "CPO", "Connector", "Archive", "Change log", "Dead-man's switch"]
            : ["CPO", "Connector"]
        }
      />

      {scraperEnabled && (
        <section className="max-w-3xl">
          <SectionTitle>Poller</SectionTitle>
          {poller.isPending ? (
            <p className="font-data text-[13px] text-ink-faint">…</p>
          ) : poller.isError || !poller.data ? (
            <p className="bg-warn-ground px-2 py-1 font-data text-[13px] text-warn">
              Could not reach the poller health endpoint.
            </p>
          ) : (
            <>
              <dl className="border-t border-rule">
                <Row
                  label="Recording"
                  value={
                    poller.data.never_run
                      ? "never run"
                      : poller.data.alive
                        ? "alive"
                        : `silent > ${poller.data.threshold_minutes} min`
                  }
                  warn={!poller.data.never_run && !poller.data.alive}
                  ok={poller.data.alive && !poller.data.never_run}
                />
                <Row label="Dead-man threshold" value={`${poller.data.threshold_minutes} min`} />
              </dl>

              <table className="mt-4 w-full border-t border-rule text-left">
                <thead>
                  <tr className="font-ui text-[10px] tracking-[0.08em] text-ink-faint uppercase">
                    <th className="py-1 font-medium">Source</th>
                    <th className="py-1 font-medium">State</th>
                    <th className="py-1 text-right font-medium" title="Pages archived losslessly">
                      Pages
                    </th>
                    <th
                      className="py-1 text-right font-medium"
                      title="Connectors the source reported in its last successful poll"
                    >
                      Connectors
                    </th>
                    <th
                      className="py-1 text-right font-medium"
                      title="Status changes recorded. Zero is normal — this is a change log."
                    >
                      Changes
                    </th>
                    <th className="py-1 text-right font-medium">Silent for</th>
                  </tr>
                </thead>
                <tbody>
                  {poller.data.sources.map((s) => (
                    <tr key={s.source} className="border-t border-rule align-top">
                      <td className="py-1.5 font-data text-[13px]">{s.source}</td>
                      <td className="py-1.5 text-[13px]">
                        {s.pollable ? (
                          <span className="font-data">{s.stale ? "stalled" : "polling"}</span>
                        ) : (
                          <span
                            className="font-data text-ink-faint"
                            title={s.blocking_reason ?? undefined}
                          >
                            not authorised
                          </span>
                        )}
                      </td>
                      {/* Pages is the one that must never be zero on a live
                        source: the archive is the only unrecoverable table. */}
                      <td
                        className={cn(
                          "py-1.5 text-right font-data text-[13px] tabular-nums",
                          s.pollable && s.raw_pages_last_run === 0 && "bg-warn-ground text-warn",
                        )}
                      >
                        {s.pollable ? s.raw_pages_last_run : "—"}
                      </td>
                      <td
                        className={cn(
                          "py-1.5 text-right font-data text-[13px] tabular-nums",
                          s.pollable && s.connectors_last_run === 0 && "bg-warn-ground text-warn",
                        )}
                      >
                        {s.pollable ? s.connectors_last_run : "—"}
                      </td>
                      <td className="py-1.5 text-right font-data text-[13px] text-ink-muted tabular-nums">
                        {s.pollable ? s.events_last_run : "—"}
                      </td>
                      <td className="py-1.5 text-right font-data text-[13px] tabular-nums">
                        {s.silent_for_seconds === null
                          ? "—"
                          : `${Math.round(s.silent_for_seconds / 60)}m`}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="mt-2 max-w-prose font-data text-[11px] text-ink-faint">
                A source reads “not authorised” until its terms, rate limit and authorisation are
                recorded in <code>app/domain/polling/sources.py</code>. That is deliberate — traffic
                requires a reviewed change, never a default.
              </p>
              <p className="mt-1 max-w-prose font-data text-[11px] text-ink-faint">
                <strong>Changes of zero is healthy.</strong> We store one row per status transition,
                not one per observation, so a quiet five minutes writes nothing. The numbers that
                must not be zero on a live source are <em>pages</em> — the lossless archive — and{" "}
                <em>connectors</em>, which reads zero when an endpoint answers 200 with an empty
                feed.
              </p>
            </>
          )}
        </section>
      )}

      <section className="mt-8 max-w-3xl">
        <SectionTitle>Backend</SectionTitle>
        <dl className="border-t border-rule">
          <Row label="Database" value={fmt(ready.isPending, ready.isError, ready.data?.database)} />
          <Row label="PostGIS" value={fmt(ready.isPending, ready.isError, ready.data?.postgis)} />
          <Row label="Environment" value={fmt(ready.isPending, ready.isError, ready.data?.env)} />
          <Row
            label="Paid providers enabled"
            value={
              ready.isPending || ready.isError
                ? "…"
                : ready.data.paid_providers_enabled.length
                  ? ready.data.paid_providers_enabled.join(", ")
                  : "none"
            }
          />
        </dl>
      </section>

      <Transfer />

      <section className="mt-8 max-w-3xl">
        <SectionTitle>Awaiting their Part</SectionTitle>
        <dl className="border-t border-rule">
          <Row label="Spend today" value="not built — PLAN C.2" warn />
          <div className="flex justify-between gap-4 border-b border-rule py-1.5">
            <dt className="font-ui text-[13px] text-ink-muted">Stale data layers</dt>
            <dd className="font-data text-[13px]">
              <Link to="/console/jobs" className="underline">
                see Jobs
              </Link>
            </dd>
          </div>
        </dl>
      </section>
    </>
  );
}

type TransferOut = components["schemas"]["TransferOut"];

function size(bytes: number): string {
  if (bytes >= 1e9) return `${(bytes / 1e9).toFixed(2)} GB`;
  if (bytes >= 1e6) return `${(bytes / 1e6).toFixed(1)} MB`;
  return `${Math.round(bytes / 1e3)} kB`;
}

function pct(share: number): string {
  return `${Math.round(share * 100)}%`;
}

/**
 * Neon's free plan allows 5 GB of network transfer a month; running out took
 * the site down in October 2026. A rough in-app estimate (owner's call
 * 2026-12-21): read once on open, because every read wakes the database.
 */
function Transfer() {
  const q = useQuery({
    queryKey: ["db-transfer"],
    queryFn: async () => {
      const res = await fetch("/api/internal/db-transfer", { credentials: "include" });
      if (!res.ok) throw new Error(`db-transfer returned ${res.status}`);
      return (await res.json()) as TransferOut;
    },
    staleTime: 10 * 60_000,
  });
  const t = q.data;
  const since =
    t?.counted_since &&
    new Date(t.counted_since).toLocaleDateString("en-IN", {
      timeZone: "Asia/Kolkata",
      day: "numeric",
      month: "short",
    });

  return (
    <section className="mt-8 max-w-3xl">
      <SectionTitle>Database transfer this month (Neon, estimate)</SectionTitle>
      {q.isPending ? (
        <p className="font-data text-[13px] text-ink-faint">…</p>
      ) : q.isError || !t ? (
        <p className="bg-warn-ground px-2 py-1 font-data text-[13px] text-warn">
          Could not read the transfer estimate.
        </p>
      ) : t.state === "no data" ? (
        <p className="max-w-prose font-data text-[13px] text-ink-muted">
          Nothing counted yet. Each process writes its count after about ten minutes of use, so this
          fills in once the site has been used.
        </p>
      ) : (
        <>
          <dl className="border-t border-rule">
            <Row
              label={`Used since ${since}`}
              value={`${size(t.bytes_est)} of ${size(t.cap_bytes)} (${pct(t.share)})`}
              warn={t.share >= t.warn_share}
            />
            <Row
              label="Whole month at this rate"
              value={
                t.projected_bytes === null || t.projected_share === null
                  ? "too early to tell (under a day counted)"
                  : `about ${size(t.projected_bytes)} (${pct(t.projected_share)})`
              }
              warn={t.projected_share !== null && t.projected_share >= t.warn_share}
              ok={t.state === "ok" && t.projected_share !== null}
            />
            {t.by_source.map((s) => (
              <Row
                key={`${s.host_kind}-${s.process}`}
                label={`${s.process} · ${s.host_kind === "space" ? "the Space" : "elsewhere"}`}
                value={`${size(s.bytes_est)} · ${s.queries.toLocaleString("en-IN")} queries`}
              />
            ))}
          </dl>
          {t.state === "warn" && (
            <p className="mt-2 max-w-prose bg-warn-ground px-2 py-1 font-data text-[12px] text-warn">
              On course for {pct(t.warn_share)} or more of the allowance. If it runs out, the site
              stops until the month turns over. Look at the biggest line above first.
            </p>
          )}
        </>
      )}
      <p className="mt-2 max-w-prose font-data text-[11px] text-ink-faint">
        A rough estimate, counted inside this app: the size of every result the database sends it,
        plus connection overhead. It cannot see psql, the Neon console, backups or the content
        factory, so Neon&apos;s real figure is higher. Month = calendar month, UTC.
      </p>
    </section>
  );
}

function fmt(pending: boolean, error: boolean, value?: string): string {
  if (pending) return "…";
  if (error || value === undefined) return "unknown";
  return value;
}

function SectionTitle({ children }: { children: React.ReactNode }) {
  return (
    <h2 className="mb-2 font-ui text-[10px] font-bold tracking-[0.08em] text-ink-faint uppercase">
      {children}
    </h2>
  );
}

function Row({
  label,
  value,
  warn = false,
  ok = false,
}: {
  label: string;
  value: string;
  warn?: boolean;
  ok?: boolean;
}) {
  return (
    <div className="flex justify-between gap-4 border-b border-rule py-1.5">
      <dt className="font-ui text-[13px] text-ink-muted">{label}</dt>
      <dd
        className={
          warn
            ? "bg-warn-ground px-1 font-data text-[13px] text-warn"
            : ok
              ? "bg-ok-ground px-1 font-data text-[13px] text-ok"
              : "font-data text-[13px] tabular-nums"
        }
      >
        {value}
      </dd>
    </div>
  );
}
