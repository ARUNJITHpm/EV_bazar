import { expect, it } from "vitest";

import { assessmentLines } from "./Details";

it("writes the public answers in words and leaves out what was skipped", () => {
  expect(
    assessmentLines({
      space: "small",
      transformer_kva: 250,
      transformer_distance_m: 120,
      intent: "serve my own fleet",
    }),
  ).toEqual([
    "A couple of car parks",
    "Transformer 250 kVA, 120 m away",
    "Aim: serve my own fleet",
  ]);
  expect(
    assessmentLines({
      space: null,
      transformer_kva: null,
      transformer_distance_m: 40,
      intent: null,
    }),
  ).toEqual(["Transformer 40 m away"]);
  expect(assessmentLines(null)).toEqual([]);
});
