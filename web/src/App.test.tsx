import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import App from "./App";

let responses: Record<string, unknown>;
const EMPTY: Record<string, unknown> = {
  "/api/config": { repo: "demo", provider: "gcp", region: "europe-west1" },
  "/api/graph?level=1": { level: 1, nodes: [], relations: [] },
};

beforeEach(() => {
  responses = { ...EMPTY };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      const body = responses[url] as { status?: number } & Record<string, unknown>;
      return new Response(JSON.stringify(body), { status: body?.status ?? 200 });
    }),
  );
  document.documentElement.classList.remove("dark");
  localStorage.clear();
});

afterEach(() => vi.unstubAllGlobals());

test("empty repo shows the empty state with an add button", async () => {
  render(<App />);
  expect(await screen.findByText("Nothing here yet")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /add a service or a database/i })).toBeEnabled();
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

test("extracted nodes are drawn with their stack, and the empty state is gone", async () => {
  responses["/api/graph?level=1"] = {
    level: 1,
    nodes: [
      { id: "database:main", kind: "database", name: "main", props: { engine: "postgres", size: "medium" }, source_refs: [] },
      { id: "service:orders", kind: "service", name: "orders", props: { framework: "fastapi", exposure: "public" }, source_refs: [] },
    ],
    relations: [{ kind: "link", source: "service:orders", target: "database:main", props: { access: "rw" } }],
  };
  render(<App />);
  expect(await screen.findByText("orders")).toBeInTheDocument();
  expect(screen.getByText("FastAPI · public")).toBeInTheDocument();
  expect(screen.getByText("main")).toBeInTheDocument();
  expect(screen.getByText("Postgres · medium")).toBeInTheDocument();
  expect(screen.queryByText("Nothing here yet")).not.toBeInTheDocument();
});

test("public apps carry a public tag: sites and public services, not internal ones", async () => {
  responses["/api/graph?level=1"] = {
    level: 1,
    nodes: [
      { id: "service:orders", kind: "service", name: "orders", props: { framework: "fastapi", exposure: "public" }, source_refs: [] },
      { id: "service:billing", kind: "service", name: "billing", props: { framework: "django", exposure: "internal" }, source_refs: [] },
      { id: "static_site:web", kind: "static_site", name: "web", props: { framework: "react" }, source_refs: [] },
    ],
    relations: [],
  };
  render(<App />);
  const cardOf = async (name: string) => (await screen.findByText(name)).closest("[role=button]") as HTMLElement;
  for (const name of ["orders", "web"]) expect(within(await cardOf(name)).getByText("public", { exact: true })).toBeInTheDocument();
  expect(within(await cardOf("billing")).queryByText("public", { exact: true })).toBeNull();
});

test("an extraction error is shown with its code", async () => {
  responses["/api/graph?level=1"] = {
    status: 422,
    error: "TERRAFORM_PARSE_ERROR",
    message: "infra/broken.tf: unexpected end of file",
  };
  render(<App />);
  expect(await screen.findByText("TERRAFORM_PARSE_ERROR")).toBeInTheDocument();
  expect(screen.getByText("infra/broken.tf: unexpected end of file")).toBeInTheDocument();
});

class FakeSocket {
  static last: FakeSocket | null = null;
  onmessage: ((e: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  constructor(public url: string) {
    FakeSocket.last = this;
  }
  close() {}
  emit(data: unknown) {
    this.onmessage?.({ data: JSON.stringify(data) });
  }
}

test("a graph_changed event reloads the canvas and clears an old error", async () => {
  vi.stubGlobal("WebSocket", FakeSocket);
  responses["/api/graph?level=1"] = { status: 422, error: "TERRAFORM_PARSE_ERROR", message: "infra/x.tf: oops" };
  render(<App />);
  expect(await screen.findByText("TERRAFORM_PARSE_ERROR")).toBeInTheDocument();
  expect(FakeSocket.last?.url).toMatch(/^ws:\/\/.*\/api\/events$/);

  responses["/api/graph?level=1"] = {
    level: 1,
    nodes: [{ id: "database:main", kind: "database", name: "main", props: { engine: "postgres", size: "small" }, source_refs: [] }],
    relations: [],
  };
  FakeSocket.last!.emit({ type: "graph_changed" });

  expect(await screen.findByText("Postgres · small")).toBeInTheDocument();
  expect(screen.queryByText("TERRAFORM_PARSE_ERROR")).not.toBeInTheDocument();
});
