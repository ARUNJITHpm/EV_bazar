import { useQuery } from "@tanstack/react-query";

import type { components } from "@/api/schema";
import { cn } from "@/lib/utils";

import { PanelHeader } from "./ConsoleLayout";

/**
 * Jobs — did the scheduled data jobs run, and how fresh is each source?
 * (CONSOLE_UPDATE_PLAN Step 4.) Read-only: there is no "run now" button.
 *
 * Two tables on purpose, because the answers differ: a job can succeed every
 * week while its data stays old (CEA adds nothing new; Pulse's upstream is off).
 * The backend never reads the run archives (app/domain/refresh/status.py).
 */

type JobsOut = components["schemas"]["JobsOut"];
type Job = JobsOut["jobs"][number];
type Source = JobsOut["sources"][number];

const IST: Intl.DateTimeFormatOptions = { timeZone: "Asia/Kolkata" };

function when(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString("en-IN", {
    ...IST,
    weekday: "short",
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

function day(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleDateString("en-IN", {
    ...IST,
    day: "numeric",
    month: "short",
    year: "numeric",
  });
}

const OK = "bg-ok-ground text-ok";
const WARN = "bg-warn-ground text-warn";
const INFO = "bg-info-ground text-info";
const GREY = "bg-ground-sunk text-ink-faint";

/** Plain words for each job state, and its colour. */
function jobState(j: Job): { label: string; cls: string } {
  switch (j.state) {
    case "ok":
      return { label: "done this period", cls: OK };
    case "due":
      return { label: "due — runs when the site is awake", cls: INFO };
    case "late":
      return { label: "late — not run yet", cls: WARN };
    case "running":
      return { label: "running now", cls: INFO };
    case "retrying":
      return { label: "failed — will retry", cls: WARN };
    case "failed":
      return { label: "failed — out of attempts", cls: WARN };
    case "never":
      return { label: "no run in 10 weeks", cls: WARN };
    case "off":
      return { label: "switched off", cls: GREY };
    default:
      return { label: j.state, cls: GREY };
  }
}

function sourceState(s: Source): { label: string; cls: string } {
  switch (s.state) {
    case "fresh":
      return { label: "fresh", cls: OK };
    case "stale":
      return { label: "stale", cls: WARN };
    case "dead":
      return { label: "source is gone", cls: WARN };
    case "no schedule":
      return { label: "no schedule", cls: INFO };
    case "never":
      return { label: "no data", cls: GREY };
    default:
      return { label: s.state, cls: GREY };
  }
}

const TH = "py-1 font-medium";
const TD = "py-1.5 pr-3 align-top";

export function Jobs() {
  const q = useQuery({
    queryKey: ["jobs"],
    queryFn: async () => {
      const res = await fetch("/api/internal/jobs", { credentials: "include" });
      if (!res.ok) throw new Error(`jobs returned ${res.status}`);
      return (await res.json()) as JobsOut;
    },
    // Each look wakes the database; the jobs run weekly. Once on open is enough.
    staleTime: 5 * 60_000,
  });

  return (
    <>
      <PanelHeader
        title="Jobs"
        note="The data jobs that run on their own, and how fresh each source's data is. A job can succeed every week while its data stays old — that is why there are two tables. Read-only."
      />

      {q.isPending && <p className="font-data text-[13px] text-ink-faint">…</p>}
      {q.isError && (
        <p className="max-w-prose bg-warn-ground px-2 py-1 font-data text-[13px] text-warn">
          Could not read the jobs.
        </p>
      )}
      {q.data && <JobsTable jobs={q.data.jobs} checkedAt={q.data.checked_at} />}
      {q.data && <SourcesTable sources={q.data.sources} />}
      {q.data && (
        <p className="mt-4 max-w-prose font-data text-[11px] text-ink-faint">
          Checked {when(q.data.checked_at)} IST. Weekly jobs are due Sunday 03:00 IST, monthly ones
          on the 1st at 04:00. The site sleeps when nobody visits and runs a due job when it next
          wakes, so a few hours late is normal; a whole week missed is not.
        </p>
      )}
    </>
  );
}

/** A due time already passed means "as soon as the worker looks", not a date. */
function nextLook(iso: string | null | undefined, checkedAt: string): string {
  if (!iso) return "—";
  return Date.parse(iso) <= Date.parse(checkedAt) ? "now — when the site is awake" : when(iso);
}

function JobsTable({ jobs, checkedAt }: { jobs: Job[]; checkedAt: string }) {
  return (
    <section className="mb-10 max-w-5xl">
      <h2 className="mb-2 font-ui text-[10px] font-bold tracking-[0.08em] text-ink-faint uppercase">
        Scheduled jobs
      </h2>
      <table className="w-full border-t border-rule text-left">
        <thead>
          <tr className="font-ui text-[10px] tracking-[0.08em] text-ink-faint uppercase">
            <th className={TH}>Job</th>
            <th className={TH}>This period</th>
            <th className={TH}>Last success</th>
            <th className={TH}>Last failure</th>
            <th className={TH}>Next look</th>
          </tr>
        </thead>
        <tbody>
          {jobs.map((j) => {
            const st = jobState(j);
            return (
              <tr
                key={j.job}
                className={cn(
                  "border-t border-rule",
                  j.missed_last_period && "bg-warn-ground",
                  !j.enabled && "text-ink-faint",
                )}
              >
                <td className={TD}>
                  <span className="block text-[13px]">{j.label}</span>
                  <span className="block max-w-[22rem] font-data text-[10px] leading-snug text-ink-faint">
                    {j.note}
                  </span>
                  {j.missed_last_period && (
                    <span className="mt-0.5 block font-data text-[11px] text-warn">
                      Last period ended without a success.
                    </span>
                  )}
                </td>
                <td className={TD}>
                  <span className={cn("px-1 font-data text-[12px]", st.cls)}>{st.label}</span>
                  {j.enabled && (
                    <span className="mt-0.5 block font-data text-[11px] text-ink-muted">
                      {j.period} · attempts {j.attempts_this_period}/{j.max_attempts}
                    </span>
                  )}
                </td>
                <td className={cn(TD, "font-data text-[12px] text-ink-muted")}>
                  {when(j.last_success_at)}
                </td>
                <td className={cn(TD, "font-data text-[12px] text-ink-muted")}>
                  {j.last_failure_at ? (
                    <>
                      {when(j.last_failure_at)}
                      {j.last_failure_reason && (
                        <span className="block text-[11px]">{j.last_failure_reason}</span>
                      )}
                    </>
                  ) : (
                    "—"
                  )}
                </td>
                <td className={cn(TD, "font-data text-[12px] text-ink-muted")}>
                  {nextLook(j.next_due_at, checkedAt)}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </section>
  );
}

function SourcesTable({ sources }: { sources: Source[] }) {
  return (
    <section className="max-w-5xl">
      <h2 className="mb-2 font-ui text-[10px] font-bold tracking-[0.08em] text-ink-faint uppercase">
        How fresh each source is
      </h2>
      <table className="w-full border-t border-rule text-left">
        <thead>
          <tr className="font-ui text-[10px] tracking-[0.08em] text-ink-faint uppercase">
            <th className={TH}>Source</th>
            <th className={TH}>State</th>
            <th className={cn(TH, "text-right")}>Rows</th>
            <th className={cn(TH, "pl-3")}>Last loaded</th>
            <th className={TH}>Data is from</th>
            <th className={TH}>Age / expected</th>
          </tr>
        </thead>
        <tbody>
          {sources.map((s) => {
            const st = sourceState(s);
            return (
              <tr key={s.key} className="border-t border-rule">
                <td className={TD}>
                  <span className="block text-[13px]">{s.label}</span>
                  <span className="block max-w-[24rem] font-data text-[10px] leading-snug text-ink-faint">
                    {s.note}
                  </span>
                </td>
                <td className={TD}>
                  <span className={cn("px-1 font-data text-[12px] whitespace-nowrap", st.cls)}>
                    {st.label}
                  </span>
                </td>
                <td className={cn(TD, "text-right font-data text-[12px] tabular-nums")}>
                  {s.rows !== null && s.rows !== undefined ? s.rows.toLocaleString("en-IN") : "—"}
                </td>
                <td className={cn(TD, "pl-3 font-data text-[12px] text-ink-muted")}>
                  {day(s.last_fetch)}
                </td>
                <td className={cn(TD, "font-data text-[12px] text-ink-muted")}>
                  {s.newest_item ? day(s.newest_item) : "—"}
                </td>
                <td className={cn(TD, "font-data text-[12px] text-ink-muted tabular-nums")}>
                  {s.age_days !== null && s.age_days !== undefined ? `${s.age_days} d` : "—"}
                  {s.cadence_days ? ` / ${s.cadence_days} d` : ""}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <p className="mt-2 max-w-prose font-data text-[11px] text-ink-faint">
        &ldquo;Last loaded&rdquo; is when we fetched it; &ldquo;data is from&rdquo; is what the data
        is about (CEA&apos;s report month, VAHAN&apos;s snapshot). Stale means older than expected
        plus three days of slack.
      </p>
    </section>
  );
}
