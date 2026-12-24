import { expect, it } from "vitest";

import { shouldReload } from "./staleBuild";

function store() {
  const kept = new Map<string, string>();
  return {
    getItem: (k: string) => kept.get(k) ?? null,
    setItem: (k: string, v: string) => void kept.set(k, v),
  };
}

it("reloads once, not in a loop, and again for a later update", () => {
  const s = store();
  const t = 1_800_000_000_000;
  expect(shouldReload(t, s)).toBe(true);
  expect(shouldReload(t + 5_000, s)).toBe(false);
  expect(shouldReload(t + 3_600_000, s)).toBe(true);
});

it("does not reload when it cannot remember having tried", () => {
  const blocked = {
    getItem: () => null,
    setItem: () => {
      throw new Error("blocked");
    },
  };
  expect(shouldReload(1_800_000_000_000, blocked)).toBe(false);
});
