import { describe, expect, test } from "vitest";
import type { ConceptNode, ConceptRelation, Graph } from "@/api";
import { CARD, edgeLabel, layoutGraph, zoneOf } from "@/layout";

const node = (kind: ConceptNode["kind"], name: string, props: Record<string, unknown> = {}): ConceptNode => ({
  id: `${kind}:${name}`, kind, name, props, source_refs: [],
});
const rel = (kind: ConceptRelation["kind"], source: string, target: string, props: Record<string, unknown>): ConceptRelation => ({
  kind, source, target, props,
});

// The golden fixture's shape, plus a second-level call (api -> pricing).
const GRAPH: Graph = {
  level: 1,
  nodes: [
    node("static_site", "web", { framework: "react" }),
    node("service", "orders", { framework: "fastapi", exposure: "public" }),
    node("service", "billing", { framework: "django", exposure: "internal", ui: "ssr" }),
    node("service", "api", { framework: "fastapi", exposure: "internal" }),
    node("service", "pricing", { framework: "fastapi", exposure: "internal" }),
    node("database", "main", { engine: "postgres", size: "medium" }),
    node("database", "analytics", { engine: "mysql", size: "small" }),
    node("third_party", "stripe"),
    node("third_party", "sendgrid"),
    node("cache", "sessions", { engine: "redis", size: "small" }),
  ],
  relations: [
    rel("call", "static_site:web", "service:api", { env: ["API_URL"] }),
    rel("call", "service:orders", "service:billing", { env: ["BILLING_URL"] }),
    rel("call", "service:api", "service:pricing", { env: ["PRICING_URL"] }),
    rel("link", "service:orders", "database:main", { access: "rw" }),
    rel("link", "service:pricing", "database:main", { access: "rw" }),
    rel("use", "service:billing", "third_party:stripe", { env: ["STRIPE_API_KEY"], secret: true }),
    rel("use", "service:billing", "third_party:sendgrid", { env: ["SENDGRID_URL"], secret: false }),
    rel("link", "service:orders", "cache:sessions", { env: ["SESSIONS_URL"] }),
  ],
};

describe("zones", () => {
  test("users reach: static sites and public services; apps: internal services", () => {
    const zone = (id: string) => zoneOf(GRAPH.nodes.find((n) => n.id === id)!, GRAPH);
    expect(zone("static_site:web")).toBe(0);
    expect(zone("service:orders")).toBe(0); // public
    expect(zone("service:api")).toBe(1); // internal
    expect(zone("service:billing")).toBe(1); // serves UI, but internal: nobody reaches it
    expect(zone("database:main")).toBe(2);
    expect(zoneOf(node("cache", "sessions"))).toBe(2); // data
    expect(zone("third_party:stripe")).toBe(3);
  });

  test("exposure alone decides: public is in users reach even behind a web app", () => {
    const g: Graph = {
      level: 1,
      nodes: [
        node("static_site", "web"),
        node("service", "orders", { exposure: "public", ui: "none" }),
        node("service", "shop", { exposure: "public", ui: "ssr" }),
        node("service", "catalog", { exposure: "public", ui: "none" }),
      ],
      relations: [
        rel("call", "static_site:web", "service:orders", { env: ["ORDERS_URL"] }),
        rel("call", "service:shop", "service:catalog", { env: ["CATALOG_URL"] }),
      ],
    };
    const zone = (id: string) => zoneOf(g.nodes.find((n) => n.id === id)!, g);
    expect(zone("service:orders")).toBe(0);
    expect(zone("service:shop")).toBe(0);
    expect(zone("service:catalog")).toBe(0);
  });
});

describe("edge labels name the env vars", () => {
  const to = (target: string) => GRAPH.relations.find((r) => r.target === target)!;
  test.each([
    ["service:billing", "BILLING_URL"],
    ["database:main", "MAIN_DB_* · rw"],
    ["third_party:stripe", "🔒 STRIPE_API_KEY"],
    ["third_party:sendgrid", "SENDGRID_URL"],
  ])("%s", (target, text) => expect(edgeLabel(to(target))).toBe(text));
  test("a worker sits with the apps", () => {
    expect(zoneOf(node("worker", "mailer"))).toBe(1);
  });

  test("a queue link names its env var and whether the app sends or receives", () => {
    expect(edgeLabel(rel("link", "service:api", "queue:jobs", { mode: "send", env: ["JOBS_TOPIC"] }))).toBe("JOBS_TOPIC · send");
    expect(zoneOf(node("queue", "jobs"))).toBe(2); // data
  });

  test("a bucket link names its env var and access", () => {
    expect(edgeLabel(rel("link", "service:orders", "bucket:uploads", { access: "ro", env: ["UPLOADS_BUCKET"] }))).toBe("UPLOADS_BUCKET · ro");
    expect(zoneOf(node("bucket", "uploads"))).toBe(2); // data
  });

  test("a cache link names its env var", () => {
    expect(edgeLabel(rel("link", "service:orders", "cache:sessions", { env: ["SESSIONS_URL"] }))).toBe("SESSIONS_URL");
  });
});

test("a concept with no link still lands in its zone", async () => {
  const lonely: Graph = {
    level: 1,
    nodes: [node("static_site", "web"), node("service", "api", { exposure: "internal" }), node("database", "analytics")],
    relations: [rel("call", "static_site:web", "service:api", { env: ["API_URL"] })],
  };
  const laid = await layoutGraph(lonely);
  const x = (id: string) => laid.nodes.find((n) => n.id === id)!.position.x;
  expect(x("service:api") + CARD.width).toBeLessThan(x("database:analytics"));
});

test("a public API calling another one users also hit: a straight drop down the users column", async () => {
  const g: Graph = {
    level: 1,
    nodes: [node("service", "gateway", { exposure: "public" }), node("service", "orders", { exposure: "public" })],
    relations: [rel("call", "service:gateway", "service:orders", { env: ["ORDERS_URL"] })],
  };
  const laid = await layoutGraph(g);
  const pts = laid.edges[0].data!.points;
  expect(pts).toHaveLength(2);
  expect(pts[0].x).toBe(pts[1].x);
  expect(pts[1].y).toBeGreaterThan(pts[0].y);
});

test("calls inside the users column next to calls out of it (crashed ELK)", async () => {
  const g: Graph = {
    level: 1,
    nodes: [
      node("service", "gateway", { exposure: "public" }),
      node("service", "middle", { exposure: "public" }),
      node("service", "zeta", { exposure: "public" }),
      node("service", "billing", { exposure: "internal" }),
      node("third_party", "stripe"),
    ],
    relations: [
      rel("call", "service:gateway", "service:zeta", { env: ["ZETA_URL"] }), // middle sits in between
      rel("call", "service:middle", "service:zeta", { env: ["ZETA_URL"] }),
      rel("call", "service:zeta", "service:billing", { env: ["BILLING_URL"] }),
      rel("use", "service:billing", "third_party:stripe", { env: ["STRIPE_API_KEY"], secret: true }),
    ],
  };
  const laid = await layoutGraph(g);
  expect(laid.edges).toHaveLength(4);
  const cards = laid.nodes.filter((n) => n.type === "concept");
  for (const e of laid.edges) {
    const pts = e.data!.points;
    for (let i = 0; i < pts.length - 1; i++) {
      const [a, b] = [pts[i], pts[i + 1]];
      expect(a.x === b.x || a.y === b.y).toBe(true);
      for (const c of cards) {
        if (c.id === e.source || c.id === e.target) continue;
        const { x, y } = c.position;
        const crosses = Math.max(a.x, b.x) > x && Math.min(a.x, b.x) < x + CARD.width &&
          Math.max(a.y, b.y) > y && Math.min(a.y, b.y) < y + CARD.height;
        expect(crosses, `${e.id} crosses ${c.id}`).toBe(false);
      }
    }
    const l = e.data!.label!;
    for (const c of cards) {
      const { x, y } = c.position;
      expect(l.x < x + CARD.width && l.x + l.width > x && l.y < y + CARD.height && l.y + l.height > y, `label of ${e.id} on ${c.id}`).toBe(false);
    }
  }
});

describe("layout", async () => {
  const laid = await layoutGraph(GRAPH);
  const box = (id: string) => laid.nodes.find((n) => n.id === id)!.position;

  test("every concept is placed, at card size", () => {
    expect(laid.nodes.filter((n) => n.type === "concept")).toHaveLength(GRAPH.nodes.length);
    expect(CARD).toEqual({ width: 200, height: 80 }); // name, stack, product
  });

  test("left to right: each zone starts right of the previous one", () => {
    const right = (ids: string[]) => Math.max(...ids.map((id) => box(id).x + CARD.width));
    const left = (ids: string[]) => Math.min(...ids.map((id) => box(id).x));
    expect(right(["static_site:web", "service:orders"])).toBeLessThan(left(["service:billing", "service:api", "service:pricing"]));
    expect(right(["service:billing", "service:api", "service:pricing"])).toBeLessThan(
      left(["database:main", "database:analytics", "cache:sessions", "third_party:stripe", "third_party:sendgrid"]),
    );
  });

  test("data (databases and caches) and third parties share the last column, linked or not", () => {
    const xs = ["database:main", "database:analytics", "cache:sessions", "third_party:stripe", "third_party:sendgrid"].map((id) => box(id).x);
    expect(new Set(xs).size).toBe(1);
  });

  test("data and third parties are two panels, third parties under data", () => {
    const zone = (label: string) => laid.nodes.find((n) => n.type === "zone" && (n.data as { label: string }).label === label)!;
    const [data, tp] = [zone("Data"), zone("Third parties")];
    expect(data.position.x).toBe(tp.position.x);
    const dataBottom = data.position.y + (data.data as { height: number }).height;
    expect(tp.position.y).toBeGreaterThan(dataBottom);
    const inside = (id: string, z: typeof data) => {
      const { width, height } = z.data as { width: number; height: number };
      const b = box(id);
      return b.x >= z.position.x && b.x + CARD.width <= z.position.x + width && b.y >= z.position.y && b.y + CARD.height <= z.position.y + height;
    };
    for (const id of ["database:main", "database:analytics", "cache:sessions"]) expect(inside(id, data), id).toBe(true);
    for (const id of ["third_party:stripe", "third_party:sendgrid"]) expect(inside(id, tp), id).toBe(true);
  });

  test("users reach is one column: sites on top, public services under them", () => {
    expect(box("service:orders").x).toBe(box("static_site:web").x);
    expect(box("service:orders").y).toBeGreaterThan(box("static_site:web").y + CARD.height);
  });

  test("an app sits right of the app that calls it", () => {
    expect(box("service:api").x + CARD.width).toBeLessThan(box("service:pricing").x);
  });

  test("zones are drawn behind the cards, with their names", () => {
    const zones = laid.nodes.filter((n) => n.type === "zone").map((n) => (n.data as { label: string }).label);
    expect(zones).toEqual(["Users reach", "Apps", "Data", "Third parties"]);
  });

  test("links never run over or under a card", () => {
    const cards = laid.nodes.filter((n) => n.type === "concept");
    for (const e of laid.edges) {
      const pts = e.data!.points;
      expect(pts.length).toBeGreaterThanOrEqual(2);
      for (let i = 0; i < pts.length - 1; i++) {
        const [a, b] = [pts[i], pts[i + 1]];
        expect(a.x === b.x || a.y === b.y).toBe(true); // orthogonal
        for (const c of cards) {
          if (c.id === e.source || c.id === e.target) continue;
          const { x, y } = c.position;
          const crosses =
            Math.max(a.x, b.x) > x && Math.min(a.x, b.x) < x + CARD.width &&
            Math.max(a.y, b.y) > y && Math.min(a.y, b.y) < y + CARD.height;
          expect(crosses, `${e.id} crosses ${c.id}`).toBe(false);
        }
      }
    }
  });

  test("labels sit on their edge and never on a card", () => {
    const cards = laid.nodes.filter((n) => n.type === "concept");
    for (const e of laid.edges) {
      const l = e.data!.label!;
      for (const c of cards) {
        const { x, y } = c.position;
        const overlaps = l.x < x + CARD.width && l.x + l.width > x && l.y < y + CARD.height && l.y + l.height > y;
        expect(overlaps, `label of ${e.id} on ${c.id}`).toBe(false);
      }
    }
  });
});
