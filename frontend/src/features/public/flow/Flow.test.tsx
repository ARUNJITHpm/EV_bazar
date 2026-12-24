import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { Flow } from "./Flow";
import { loadState, saveState } from "./state";

vi.mock("./BackgroundMap", () => ({ BackgroundMap: () => null }));
vi.mock("./Locate", () => ({ Locate: () => null }));
beforeEach(() => saveState({ pin: { lat: 9.98, lng: 76.28 }, answers: {} }));
afterEach(() => {
  cleanup();
  sessionStorage.clear();
});

const open = () =>
  render(
    <MemoryRouter initialEntries={["/assess/distance"]}>
      <Routes>
        <Route path="/assess/:step" element={<Flow />} />
      </Routes>
    </MemoryRouter>,
  );
const next = () => screen.getByRole<HTMLButtonElement>("button", { name: "Continue" });

it("never saves a slider nobody moved as the customer's answer", () => {
  open();
  expect(document.body.textContent).toContain("Not set");
  expect(next().disabled).toBe(true);
  fireEvent.click(next());
  expect(loadState().answers.transformerDistanceM).toBeUndefined();

  fireEvent.change(screen.getByLabelText("Distance from the site"), { target: { value: "40" } });
  fireEvent.click(next());
  expect(screen.getByText("How big is it?")).toBeTruthy();
  expect(next().disabled).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: /skip this one/ }));
  expect(loadState().answers).toMatchObject({ transformerDistanceM: 40, transformerKva: "skip" });
});

it("takes the resting position when the customer taps it", () => {
  open();
  fireEvent.pointerUp(screen.getByLabelText("Distance from the site"));
  expect(next().disabled).toBe(false);
  expect(loadState().answers.transformerDistanceM).toBe(120);
});
