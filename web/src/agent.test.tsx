import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import App from "./App";

const CONFIG = { repo: "demo", provider: "gcp", region: "europe-west1", placeholder_image: "hello" };
const GRAPH = {
  level: 1,
  nodes: [
    {
      id: "service:orders", kind: "service", name: "orders",
      props: { framework: "fastapi", exposure: "public", min_instances: 1, max_instances: 3, image: "x/orders:1" },
      source_refs: [],
    },
  ],
  relations: [],
};

let board: { requests: unknown[]; agents_listening: number };
let posted: unknown[];

beforeEach(() => {
  board = { requests: [], agents_listening: 0 };
  posted = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/requests" && init?.method === "POST") {
        posted.push(JSON.parse(String(init.body)));
        return new Response(JSON.stringify({ id: "r1" }));
      }
      const body = url === "/api/config" ? CONFIG : url === "/api/requests" ? board : GRAPH;
      return new Response(JSON.stringify(body));
    }),
  );
});

afterEach(() => vi.unstubAllGlobals());

async function openAgent() {
  render(<App />);
  const u = userEvent.setup();
  await u.click(await screen.findByRole("button", { name: "Agent" }));
  return { u, drawer: screen.getByRole("complementary", { name: "Agent" }) };
}

test("without a listening agent, the drawer says how to start one", async () => {
  const { drawer } = await openAgent();
  expect(await within(drawer).findByText("No agent listening")).toBeInTheDocument();
  expect(within(drawer).getByText("common-ground poll")).toBeInTheDocument();
});

test("a listening agent is shown in the top bar and the drawer", async () => {
  board.agents_listening = 1;
  const { drawer } = await openAgent();
  expect(await within(drawer).findByText("Agent listening")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Agent" })).toHaveAttribute("data-listening", "true");
});

test("send a request; the selected card goes with it", async () => {
  const { u, drawer } = await openAgent();
  await u.click(await screen.findByText("orders"));
  expect(within(drawer).getByText("about orders")).toBeInTheDocument();
  await u.type(within(drawer).getByLabelText("Ask an agent"), "add a redis cache");
  await u.click(within(drawer).getByRole("button", { name: "Send" }));
  expect(posted).toEqual([{ text: "add a redis cache", node_id: "service:orders" }]);
  expect(within(drawer).getByLabelText("Ask an agent")).toHaveValue("");
});

test("Enter sends, Shift+Enter makes a new line", async () => {
  const { u, drawer } = await openAgent();
  const box = within(drawer).getByLabelText("Ask an agent");
  await u.type(box, "line one{Shift>}{Enter}{/Shift}line two{Enter}");
  expect(posted).toEqual([{ text: "line one\nline two", node_id: null }]);
});

test("requests are listed with their status and the agent's replies", async () => {
  board.requests = [
    { id: "r1", text: "add a redis cache", node_id: "service:orders", status: "answered", replies: ["Added infra/cache.tf"] },
    { id: "r2", text: "rename billing", node_id: null, status: "waiting", replies: [] },
  ];
  const { drawer } = await openAgent();
  const list = await within(drawer).findByRole("list", { name: "Requests" });
  const [first, second] = within(list).getAllByRole("listitem");
  expect(within(first).getByText("add a redis cache")).toBeInTheDocument();
  expect(within(first).getByText("answered")).toBeInTheDocument();
  expect(within(first).getByText("Added infra/cache.tf")).toBeInTheDocument();
  expect(within(second).getByText("waiting")).toBeInTheDocument();
});

class FakeSocket {
  static last: FakeSocket | null = null;
  onmessage: ((e: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  constructor() {
    FakeSocket.last = this;
  }
  close() {}
  emit(data: unknown) {
    this.onmessage?.({ data: JSON.stringify(data) });
  }
}

test("a reply pushed by the server shows up without a reload", async () => {
  vi.stubGlobal("WebSocket", FakeSocket);
  board.requests = [{ id: "r1", text: "add a redis cache", node_id: null, status: "working", replies: [] }];
  const { drawer } = await openAgent();
  expect(await within(drawer).findByText("working")).toBeInTheDocument();

  board.requests = [{ id: "r1", text: "add a redis cache", node_id: null, status: "answered", replies: ["Done"] }];
  FakeSocket.last!.emit({ type: "requests_changed" });
  expect(await within(drawer).findByText("Done")).toBeInTheDocument();
});
