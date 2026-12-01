import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import App from "./App";

const responses: Record<string, unknown> = {
  "/api/config": { repo: "demo", provider: "gcp", region: "europe-west1" },
  "/api/graph?level=1": { level: 1, nodes: [], relations: [] },
};

beforeEach(() => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => new Response(JSON.stringify(responses[url]))),
  );
  document.documentElement.classList.remove("dark");
  localStorage.clear();
});

afterEach(() => vi.unstubAllGlobals());

test("empty repo shows the empty state with a disabled add button", async () => {
  render(<App />);
  expect(await screen.findByText("Nothing here yet")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /add a service or a database/i })).toBeDisabled();
});

test("top bar shows repo, level and provider from the config", async () => {
  render(<App />);
  expect(await screen.findByText("demo")).toBeInTheDocument();
  expect(screen.getByText("Level 1 · Infra")).toBeInTheDocument();
  expect(screen.getByText("gcp · europe-west1")).toBeInTheDocument();
});

test("theme toggle switches the dark class and remembers it", async () => {
  render(<App />);
  const toggle = await screen.findByRole("button", { name: /switch to dark theme/i });
  await userEvent.click(toggle);
  expect(document.documentElement).toHaveClass("dark");
  expect(localStorage.getItem("cg-theme")).toBe("dark");

  await userEvent.click(screen.getByRole("button", { name: /switch to light theme/i }));
  expect(document.documentElement).not.toHaveClass("dark");
});
