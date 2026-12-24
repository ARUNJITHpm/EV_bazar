import { keepPreviousData, useQuery, type UseQueryResult } from "@tanstack/react-query";

/** One console read. Every endpoint behind it checks the login itself. */
export function useConsole<T>(path: string): UseQueryResult<T> {
  const query = useQuery<unknown>({
    queryKey: ["console", path],
    queryFn: async () => {
      const res = await fetch(`/api/internal${path}`, { credentials: "include" });
      if (!res.ok) throw new Error(`${path} returned ${res.status}`);
      return (await res.json()) as unknown;
    },
    // Paging back must not blank the table.
    placeholderData: keepPreviousData,
    staleTime: 60_000,
  });
  return query as UseQueryResult<T>;
}

/** "2026-11" → "Nov 2026" */
export function monthLabel(month: string): string {
  const [y, m] = month.split("-").map(Number);
  return new Date(Date.UTC(y ?? 0, (m ?? 1) - 1, 1)).toLocaleString("en-IN", {
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
}

export function dayLabel(iso: string): string {
  return new Date(iso).toLocaleDateString("en-IN", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "Asia/Kolkata",
  });
}
