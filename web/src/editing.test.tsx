import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import App from "./App";

const CONFIG = { repo: "demo", provider: "gcp", region: "europe-west1" };
const EMPTY = { level: 1, nodes: [], relations: [] };
const FULL = {
  level: 1,
  nodes: [
    { id: "database:analytics", kind: "database", name: "analytics", props: { engine: "mysql", size: "small" }, source_refs: [] },
    { id: "database:main", kind: "database", name: "main", props: { engine: "postgres", size: "medium" }, source_refs: [] },
    {
      id: "service:orders",
      kind: "service",
      name: "orders",
      props: { framework: "fastapi", exposure: "public", min_instances: 1, max_instances: 10 },
      source_refs: [],
    },
  ],
  relations: [{ kind: "link", source: "service:orders", target: "database:main", props: { access: "rw" } }],
};
const OK = { created: [], changed: [], deleted: [], notes: [] };

let graph: unknown;
let editReply: { status: number; body: unknown };
let edits: unknown[];

beforeEach(() => {
  graph = EMPTY;
  editReply = { status: 200, body: OK };
  edits = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/edits") {
        edits.push(JSON.parse(String(init?.body)));
        return new Response(JSON.stringify(editReply.body), { status: editReply.status });
      }
      const body = url === "/api/config" ? CONFIG : graph;
      return new Response(JSON.stringify(body), { status: 200 });
    }),
  );
});

afterEach(() => vi.unstubAllGlobals());

const user = () => userEvent.setup();

async function openAddDialog() {
  const u = user();
  await u.click(await screen.findByRole("button", { name: /add a service or a database/i }));
  return { u, dialog: screen.getByRole("dialog", { name: "New concept" }) };
}

// --- adding ---------------------------------------------------------------

test("empty repo: add a database", async () => {
  render(<App />);
  const { u, dialog } = await openAddDialog();
  await u.click(within(dialog).getByRole("radio", { name: "Database" }));
  await u.type(within(dialog).getByLabelText("Name"), "cache");
  await u.selectOptions(within(dialog).getByLabelText("Engine"), "postgres");
  await u.selectOptions(within(dialog).getByLabelText("Size"), "small");

  graph = { ...EMPTY, nodes: [{ id: "database:cache", kind: "database", name: "cache", props: { engine: "postgres", size: "small" }, source_refs: [] }] };
  await u.click(within(dialog).getByRole("button", { name: "Create" }));

  expect(edits).toEqual([{ op: "add_database", name: "cache", engine: "postgres", size: "small" }]);
  expect(await screen.findByText("Postgres · small")).toBeInTheDocument();
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

test("add a service with its stack and scaling", async () => {
  render(<App />);
  const { u, dialog } = await openAddDialog();
  // Service is the default kind
  await u.type(within(dialog).getByLabelText("Name"), "billing");
  await u.selectOptions(within(dialog).getByLabelText("Framework"), "django");
  await u.selectOptions(within(dialog).getByLabelText("Exposure"), "public");
  await u.clear(within(dialog).getByLabelText("Max instances"));
  await u.type(within(dialog).getByLabelText("Max instances"), "5");
  await u.click(within(dialog).getByRole("button", { name: "Create" }));

  expect(edits).toEqual([
    { op: "add_service", name: "billing", framework: "django", exposure: "public", min_instances: 0, max_instances: 5 },
  ]);
});

test("a refused add keeps the dialog open and shows the typed error", async () => {
  render(<App />);
  const { u, dialog } = await openAddDialog();
  await u.type(within(dialog).getByLabelText("Name"), "Bad Name");
  editReply = { status: 422, body: { error: "INVALID_NAME", message: "'Bad Name': use lowercase letters, digits and -" } };
  await u.click(within(dialog).getByRole("button", { name: "Create" }));

  expect(await within(dialog).findByText("INVALID_NAME")).toBeInTheDocument();
  expect(within(dialog).getByText(/use lowercase letters/)).toBeInTheDocument();
  expect(screen.getByRole("dialog", { name: "New concept" })).toBeInTheDocument();
});

test("the add button is also in the top bar when the canvas is not empty", async () => {
  graph = FULL;
  render(<App />);
  await screen.findByText("orders");
  await user().click(screen.getByRole("button", { name: "Add" }));
  expect(screen.getByRole("dialog", { name: "New concept" })).toBeInTheDocument();
});

// --- editing a service ----------------------------------------------------

async function openPanel(name: string) {
  graph = FULL;
  render(<App />);
  const u = user();
  await u.click(await screen.findByText(name));
  return { u, panel: screen.getByRole("complementary", { name: `Edit ${name}` }) };
}

test("clicking a service opens its panel; the framework is read-only", async () => {
  const { panel } = await openPanel("orders");
  expect(within(panel).getByText("FastAPI")).toBeInTheDocument();
  expect(within(panel).queryByLabelText("Framework")).not.toBeInTheDocument();
  expect(within(panel).getByLabelText("Exposure")).toHaveValue("public");
  expect(within(panel).getByLabelText("Min instances")).toHaveValue(1);
  expect(within(panel).getByLabelText("Max instances")).toHaveValue(10);
});

test("saving a service sends only the changed stack props", async () => {
  const { u, panel } = await openPanel("orders");
  const save = within(panel).getByRole("button", { name: "Save" });
  expect(save).toBeDisabled();

  await u.selectOptions(within(panel).getByLabelText("Exposure"), "internal");
  await u.clear(within(panel).getByLabelText("Max instances"));
  await u.type(within(panel).getByLabelText("Max instances"), "4");
  await u.click(save);

  expect(edits).toEqual([{ op: "set_stack", node_id: "service:orders", props: { exposure: "internal", max_instances: 4 } }]);
});

test("a link's access can be changed, and it can be unlinked", async () => {
  const { u, panel } = await openPanel("orders");
  const links = within(panel).getByRole("list", { name: "Links" });
  await u.selectOptions(within(links).getByLabelText("Access to main"), "ro");
  await u.click(within(links).getByRole("button", { name: "Unlink main" }));

  expect(edits).toEqual([
    { op: "link", service: "orders", database: "main", access: "ro" },
    { op: "unlink", service: "orders", database: "main" },
  ]);
});

test("a service can be linked to a database it does not use yet", async () => {
  const { u, panel } = await openPanel("orders");
  const pick = within(panel).getByLabelText("Link a database");
  expect(within(pick).queryByRole("option", { name: "main" })).not.toBeInTheDocument();
  await u.selectOptions(pick, "analytics");
  await u.selectOptions(within(panel).getByLabelText("New link access"), "ro");
  await u.click(within(panel).getByRole("button", { name: "Link" }));

  expect(edits).toEqual([{ op: "link", service: "orders", database: "analytics", access: "ro" }]);
});

test("remove sends the edit and closes the panel", async () => {
  const { u, panel } = await openPanel("orders");
  graph = { ...FULL, nodes: FULL.nodes.filter((n) => n.id !== "service:orders"), relations: [] };
  await u.click(within(panel).getByRole("button", { name: "Remove orders" }));

  expect(edits).toEqual([{ op: "remove", node_id: "service:orders" }]);
  await vi.waitFor(() => expect(screen.queryByRole("complementary")).not.toBeInTheDocument());
});

// --- editing a database ---------------------------------------------------

test("a database panel edits the size; the engine is read-only", async () => {
  const { u, panel } = await openPanel("main");
  expect(within(panel).getByText("Postgres")).toBeInTheDocument();
  expect(within(panel).queryByLabelText("Engine")).not.toBeInTheDocument();
  await u.selectOptions(within(panel).getByLabelText("Size"), "large");
  await u.click(within(panel).getByRole("button", { name: "Save" }));

  expect(edits).toEqual([{ op: "set_stack", node_id: "database:main", props: { size: "large" } }]);
});

test("a refused edit shows its code in the panel", async () => {
  const { u, panel } = await openPanel("main");
  editReply = { status: 422, body: { error: "IN_USE", message: "database:main is used by service:orders; unlink it first" } };
  await u.click(within(panel).getByRole("button", { name: "Remove main" }));

  expect(await within(panel).findByText("IN_USE")).toBeInTheDocument();
  expect(within(panel).getByText(/unlink it first/)).toBeInTheDocument();
});

test("closing the panel deselects", async () => {
  const { u, panel } = await openPanel("main");
  await u.click(within(panel).getByRole("button", { name: "Close" }));
  expect(screen.queryByRole("complementary")).not.toBeInTheDocument();
});
