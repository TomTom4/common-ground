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
  ],
  relations: [
    rel("call", "static_site:web", "service:api", { env: ["API_URL"] }),
    rel("call", "service:orders", "service:billing", { env: ["BILLING_URL"] }),
    rel("call", "service:api", "service:pricing", { env: ["PRICING_URL"] }),
    rel("link", "service:orders", "database:main", { access: "rw" }),
    rel("link", "service:pricing", "database:main", { access: "rw" }),
    rel("use", "service:billing", "third_party:stripe", { env: ["STRIPE_API_KEY"], secret: true }),
    rel("use", "service:billing", "third_party:sendgrid", { env: ["SENDGRID_URL"], secret: false }),
  ],
};

describe("zones", () => {
  test("users reach: what renders UI for a person; every other service is an app", () => {
    const zone = (id: string) => zoneOf(GRAPH.nodes.find((n) => n.id === id)!);
    expect(zone("static_site:web")).toBe(0);
    expect(zone("service:orders")).toBe(1); // public, but an API: browsers call it through the site
    expect(zone("service:billing")).toBe(1); // serves UI, but internal: nobody reaches it
    expect(zoneOf(node("service", "shop", { exposure: "public", ui: "ssr" }))).toBe(0);
    expect(zone("database:main")).toBe(2);
    expect(zone("third_party:stripe")).toBe(2);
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

describe("layout", async () => {
  const laid = await layoutGraph(GRAPH);
  const box = (id: string) => laid.nodes.find((n) => n.id === id)!.position;

  test("every concept is placed, at card size", () => {
    expect(laid.nodes.filter((n) => n.type === "concept")).toHaveLength(GRAPH.nodes.length);
    expect(CARD).toEqual({ width: 200, height: 64 });
  });

  test("left to right: each zone starts right of the previous one", () => {
    const right = (ids: string[]) => Math.max(...ids.map((id) => box(id).x + CARD.width));
    const left = (ids: string[]) => Math.min(...ids.map((id) => box(id).x));
    expect(right(["static_site:web"])).toBeLessThan(left(["service:orders", "service:billing", "service:api", "service:pricing"]));
    expect(right(["service:orders", "service:billing", "service:api", "service:pricing"])).toBeLessThan(
      left(["database:main", "database:analytics", "third_party:stripe", "third_party:sendgrid"]),
    );
  });

  test("data and third parties share one column, linked or not", () => {
    const xs = ["database:main", "database:analytics", "third_party:stripe", "third_party:sendgrid"].map((id) => box(id).x);
    expect(new Set(xs).size).toBe(1);
  });

  test("an app sits right of the app that calls it", () => {
    expect(box("service:api").x + CARD.width).toBeLessThan(box("service:pricing").x);
  });

  test("zones are drawn behind the cards, with their names", () => {
    const zones = laid.nodes.filter((n) => n.type === "zone").map((n) => (n.data as { label: string }).label);
    expect(zones).toEqual(["Users reach", "Apps", "Data & third parties"]);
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
