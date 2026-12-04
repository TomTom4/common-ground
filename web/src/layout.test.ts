import { describe, expect, test } from "vitest";
import type { ConceptNode, ConceptRelation, Graph } from "@/api";
import { CARD, ZONE_LABELS, edgeLabel, layoutGraph, zoneOf } from "@/layout";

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
  test("users reach: static sites and public services; apps: internal services and workers", () => {
    const zone = (id: string) => zoneOf(GRAPH.nodes.find((n) => n.id === id)!);
    expect(zone("static_site:web")).toBe("users");
    expect(zone("service:orders")).toBe("users"); // public
    expect(zone("service:api")).toBe("apps"); // internal
    expect(zone("service:billing")).toBe("apps"); // serves UI, but internal: nobody reaches it
    expect(zoneOf(node("worker", "mailer"))).toBe("apps");
  });

  test("data on the right; files & messages on top; third parties at the bottom", () => {
    expect(zoneOf(node("database", "main"))).toBe("data");
    expect(zoneOf(node("cache", "sessions"))).toBe("data");
    expect(zoneOf(node("bucket", "uploads"))).toBe("files");
    expect(zoneOf(node("queue", "jobs"))).toBe("files");
    expect(zoneOf(node("topic", "orders"))).toBe("files");
    expect(zoneOf(node("gateway", "front"))).toBe("edge");
    expect(zoneOf(node("domain", "shop"))).toBe("edge");
    expect(zoneOf(node("api_gateway", "public"))).toBe("edge");
    expect(zoneOf(node("third_party", "stripe"))).toBe("outside");
  });

  test("exposure alone decides: public is in users reach even behind a web app", () => {
    expect(zoneOf(node("service", "orders", { exposure: "public", ui: "none" }))).toBe("users");
    expect(zoneOf(node("service", "shop", { exposure: "public", ui: "ssr" }))).toBe("users");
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
  test("a queue link names its env var and whether the app sends or receives", () => {
    expect(edgeLabel(rel("link", "service:api", "queue:jobs", { mode: "send", env: ["JOBS_TOPIC"] }))).toBe("JOBS_TOPIC · send");
  });

  test("a bucket link names its env var and access", () => {
    expect(edgeLabel(rel("link", "service:orders", "bucket:uploads", { access: "ro", env: ["UPLOADS_BUCKET"] }))).toBe("UPLOADS_BUCKET · ro");
  });

  test("a cache link names its env var", () => {
    expect(edgeLabel(rel("link", "service:orders", "cache:sessions", { env: ["SESSIONS_URL"] }))).toBe("SESSIONS_URL");
  });
});


// A bigger app: 2 sites, 2 public APIs, 3 internal apps, 4 data, 4 files & messages, 3 third parties.
const BIG: Graph = {
  level: 1,
  nodes: [
    node("static_site", "web"), node("static_site", "admin"),
    node("service", "orders", { exposure: "public" }), node("service", "users", { exposure: "public" }),
    node("service", "billing", { exposure: "internal" }), node("service", "search", { exposure: "internal" }),
    node("worker", "mailer"),
    node("database", "main"), node("database", "analytics"), node("database", "events"), node("cache", "sessions"),
    node("bucket", "assets"), node("bucket", "uploads"), node("queue", "jobs"), node("queue", "emails"),
    node("third_party", "stripe"), node("third_party", "sendgrid"), node("third_party", "openai"),
  ],
  relations: [
    rel("call", "static_site:web", "service:orders", { env: ["ORDERS_URL"] }),
    rel("call", "static_site:web", "service:users", { env: ["USERS_URL"] }),
    rel("call", "static_site:admin", "service:users", { env: ["USERS_URL"] }),
    rel("call", "service:orders", "service:billing", { env: ["BILLING_URL"] }),
    rel("call", "service:orders", "service:search", { env: ["SEARCH_URL"] }),
    rel("link", "service:orders", "database:main", { access: "rw" }),
    rel("link", "service:orders", "cache:sessions", { env: ["SESSIONS_URL"] }),
    rel("link", "service:orders", "bucket:assets", { access: "ro", env: ["ASSETS_BUCKET"] }),
    rel("link", "service:orders", "queue:jobs", { mode: "send", env: ["JOBS_TOPIC"] }),
    rel("link", "service:users", "database:main", { access: "rw" }),
    rel("link", "service:users", "cache:sessions", { env: ["SESSIONS_URL"] }),
    rel("link", "service:users", "bucket:uploads", { access: "rw", env: ["UPLOADS_BUCKET"] }),
    rel("link", "service:billing", "database:main", { access: "rw" }),
    rel("link", "service:billing", "database:events", { access: "rw", env: ["EVENTS_MONGO_URI"] }),
    rel("link", "service:billing", "queue:jobs", { mode: "receive", env: ["JOBS_SUBSCRIPTION"] }),
    rel("link", "service:billing", "queue:emails", { mode: "send", env: ["EMAILS_TOPIC"] }),
    rel("use", "service:billing", "third_party:stripe", { env: ["STRIPE_API_KEY"], secret: true }),
    rel("link", "service:search", "database:analytics", { access: "ro" }),
    rel("use", "service:search", "third_party:openai", { env: ["OPENAI_API_KEY"], secret: true }),
    rel("link", "worker:mailer", "queue:emails", { mode: "receive", env: ["EMAILS_SUBSCRIPTION"] }),
    rel("use", "worker:mailer", "third_party:sendgrid", { env: ["SENDGRID_API_KEY"], secret: true }),
  ],
};

type Laid = Awaited<ReturnType<typeof layoutGraph>>;
const cardsOf = (laid: Laid) => laid.nodes.filter((n) => n.type === "concept");
const boxOf = (laid: Laid, id: string) => laid.nodes.find((n) => n.id === id)!.position;
const panel = (laid: Laid, label: string) => {
  const z = laid.nodes.find((n) => n.type === "zone" && (n.data as { label: string }).label === label)!;
  const { width, height } = z.data as { width: number; height: number };
  return { x: z.position.x, y: z.position.y, width, height };
};
const inside = (laid: Laid, id: string, label: string) => {
  const p = panel(laid, label);
  const b = boxOf(laid, id);
  return b.x >= p.x && b.x + CARD.width <= p.x + p.width && b.y >= p.y && b.y + CARD.height <= p.y + p.height;
};
const segments = (laid: Laid) =>
  laid.edges.flatMap((e) => e.data!.points.slice(1).map((b, i) => ({ edge: e.id, a: e.data!.points[i], b })));

/** Every link and label is tidy: orthogonal, around cards, never on top of another link or label. */
/** Pairs of links that cross: a vertical stretch of one cuts a horizontal stretch of the other. */
function crossings(laid: Laid): string[] {
  const segs = segments(laid);
  const out = new Set<string>();
  for (const v of segs) for (const h of segs) {
    if (v.edge === h.edge || v.a.x !== v.b.x || h.a.y !== h.b.y || v.a.y === v.b.y) continue;
    const x = v.a.x, y = h.a.y;
    const inside = (p: number, q: number, r: number) => Math.min(q, r) < p && p < Math.max(q, r);
    if (inside(x, h.a.x, h.b.x) && inside(y, v.a.y, v.b.y)) out.add([v.edge, h.edge].sort().join(" x "));
  }
  return [...out];
}

function expectTidy(laid: Laid) {
  const cards = cardsOf(laid);
  for (const { edge, a, b } of segments(laid)) {
    expect(a.x === b.x || a.y === b.y, `${edge} is orthogonal`).toBe(true);
    for (const c of cards) {
      const { x, y } = c.position;
      const crosses = Math.max(a.x, b.x) > x && Math.min(a.x, b.x) < x + CARD.width &&
        Math.max(a.y, b.y) > y && Math.min(a.y, b.y) < y + CARD.height;
      expect(crosses, `${edge} crosses ${c.id}`).toBe(false);
    }
  }
  // two links never run on, next to, or end to end with each other: parallel stretches stay 8px apart
  const segs = segments(laid);
  const overlap = (p: number, q: number, r: number, u: number) => Math.min(Math.max(p, q), Math.max(r, u)) - Math.max(Math.min(p, q), Math.min(r, u)) > -8;
  for (const s of segs) for (const t of segs) {
    if (s.edge >= t.edge) continue;
    const close = (s.a.x === s.b.x && t.a.x === t.b.x && Math.abs(s.a.x - t.a.x) < 8 && overlap(s.a.y, s.b.y, t.a.y, t.b.y)) ||
      (s.a.y === s.b.y && t.a.y === t.b.y && Math.abs(s.a.y - t.a.y) < 8 && overlap(s.a.x, s.b.x, t.a.x, t.b.x));
    expect(close, `${s.edge} runs next to ${t.edge}`).toBe(false);
  }
  const labels = laid.edges.map((e) => ({ id: e.id, l: e.data!.label!, pts: e.data!.points }));
  for (const { id, l, pts } of labels) {
    expect(l, `${id} has a label`).toBeDefined();
    for (const c of cards) {
      const { x, y } = c.position;
      expect(l.x < x + CARD.width && l.x + l.width > x && l.y < y + CARD.height && l.y + l.height > y, `label of ${id} on ${c.id}`).toBe(false);
    }
    // the label sits on its own link
    const [cx, cy] = [l.x + l.width / 2, l.y + l.height / 2];
    const on = pts.slice(1).some((b, i) => {
      const a = pts[i];
      return Math.min(a.x, b.x) - 1 <= cx && cx <= Math.max(a.x, b.x) + 1 && Math.min(a.y, b.y) - 1 <= cy && cy <= Math.max(a.y, b.y) + 1;
    });
    expect(on, `label of ${id} on its link`).toBe(true);
  }
  for (const s of labels) for (const t of labels) {
    if (s.id >= t.id) continue;
    const [a, b] = [s.l, t.l];
    expect(a.x < b.x + b.width && a.x + a.width > b.x && a.y < b.y + b.height && a.y + a.height > b.y, `labels of ${s.id} and ${t.id}`).toBe(false);
  }
}

describe("layout: files & messages on top, users reach → apps → data in the middle, third parties at the bottom", async () => {
  const laid = await layoutGraph(BIG);
  const box = (id: string) => boxOf(laid, id);
  const ids = (kind: string) => BIG.nodes.filter((n) => n.kind === kind).map((n) => n.id);
  const middle = BIG.nodes.filter((n) => ["users", "apps", "data"].includes(zoneOf(n))).map((n) => n.id);

  test("every concept is placed, at card size", () => {
    expect(cardsOf(laid)).toHaveLength(BIG.nodes.length);
    expect(CARD).toEqual({ width: 200, height: 80 }); // name, stack, product
  });

  test("the panels, in reading order", () => {
    const zones = laid.nodes.filter((n) => n.type === "zone").map((n) => (n.data as { label: string }).label);
    expect(zones).toEqual(["Files & messages", "Users reach", "Apps", "Data", "Third parties"]);
    for (const n of BIG.nodes) expect(inside(laid, n.id, ZONE_LABELS[zoneOf(n)]), n.id).toBe(true);
  });

  test("the middle row reads left to right: users reach, apps, data", () => {
    const right = (label: string) => panel(laid, label).x + panel(laid, label).width;
    expect(right("Users reach")).toBeLessThan(panel(laid, "Apps").x);
    expect(right("Apps")).toBeLessThan(panel(laid, "Data").x);
  });

  test("files & messages above the middle row, third parties under it, both full width", () => {
    const top = Math.min(...middle.map((id) => box(id).y));
    const bottom = Math.max(...middle.map((id) => box(id).y + CARD.height));
    for (const id of [...ids("bucket"), ...ids("queue")]) expect(box(id).y + CARD.height, id).toBeLessThan(top);
    for (const id of ids("third_party")) expect(box(id).y, id).toBeGreaterThan(bottom);
    const [files, users, data, outside] = ["Files & messages", "Users reach", "Data", "Third parties"].map((l) => panel(laid, l));
    for (const band of [files, outside]) {
      expect(band.x).toBe(users.x);
      expect(band.x + band.width).toBe(data.x + data.width);
    }
  });

  test("sites first, then the public APIs they call, in users reach", () => {
    expect(box("static_site:web").x + CARD.width).toBeLessThan(box("service:orders").x);
    expect(box("service:orders").x).toBe(box("service:users").x);
  });

  test("a link to a file or a queue enters it from below; a third party, from above", () => {
    for (const e of laid.edges) {
      const pts = e.data!.points;
      const end = pts[pts.length - 1];
      const t = box(e.target);
      const zone = zoneOf(BIG.nodes.find((n) => n.id === e.target)!);
      if (zone === "files") expect(end.y, e.id).toBe(t.y + CARD.height);
      else if (zone === "outside") expect(end.y, e.id).toBe(t.y);
      else expect(end.x, e.id).toBe(t.x); // from the left
    }
  });

  test("links and labels are tidy", () => expectTidy(laid));

  test("a link between two cards side by side is a straight line when one of their sides holds only it", () => {
    for (const id of ["call:static_site:web->service:orders", "call:static_site:admin->service:users", "call:service:orders->service:billing"]) {
      expect(laid.edges.find((e) => e.id === id)!.data!.points, id).toHaveLength(2);
    }
  });
});

test("no column holds more than 4 cards: a fifth one starts a new column, in the same panel", async () => {
  const dbs = ["a", "b", "c", "d", "e", "f"].map((n) => node("database", n));
  const g: Graph = {
    level: 1,
    nodes: [node("service", "api", { exposure: "internal" }), ...dbs],
    relations: dbs.map((d) => rel("link", "service:api", d.id, { access: "rw" })),
  };
  const laid = await layoutGraph(g);
  const xs = new Map<number, number>();
  for (const d of dbs) xs.set(boxOf(laid, d.id).x, (xs.get(boxOf(laid, d.id).x) ?? 0) + 1);
  expect([...xs.values()].sort()).toEqual([2, 4]);
  for (const d of dbs) expect(inside(laid, d.id, "Data"), d.id).toBe(true);
  expectTidy(laid);
});

test("an app sits right of the app that calls it", async () => {
  const laid = await layoutGraph(GRAPH);
  expect(boxOf(laid, "service:api").x + CARD.width).toBeLessThan(boxOf(laid, "service:pricing").x);
  expectTidy(laid);
});

test("a concept with no link still lands in its panel", async () => {
  const g: Graph = {
    level: 1,
    nodes: [node("static_site", "web"), node("service", "api", { exposure: "internal" }), node("database", "analytics"), node("queue", "jobs")],
    relations: [rel("call", "static_site:web", "service:api", { env: ["API_URL"] })],
  };
  const laid = await layoutGraph(g);
  expect(boxOf(laid, "service:api").x + CARD.width).toBeLessThan(boxOf(laid, "database:analytics").x);
  expect(inside(laid, "queue:jobs", "Files & messages")).toBe(true);
});

test("public APIs calling each other, and a call cycle, stay tidy", async () => {
  const g: Graph = {
    level: 1,
    nodes: [
      node("service", "gateway", { exposure: "public" }), node("service", "middle", { exposure: "public" }),
      node("service", "zeta", { exposure: "public" }), node("service", "billing", { exposure: "internal" }),
      node("service", "ledger", { exposure: "internal" }), node("third_party", "stripe"),
    ],
    relations: [
      rel("call", "service:gateway", "service:zeta", { env: ["ZETA_URL"] }),
      rel("call", "service:middle", "service:zeta", { env: ["ZETA_URL"] }),
      rel("call", "service:zeta", "service:billing", { env: ["BILLING_URL"] }),
      rel("call", "service:billing", "service:ledger", { env: ["LEDGER_URL"] }),
      rel("call", "service:ledger", "service:billing", { env: ["BILLING_URL"] }), // a cycle
      rel("use", "service:billing", "third_party:stripe", { env: ["STRIPE_API_KEY"], secret: true }),
    ],
  };
  const laid = await layoutGraph(g);
  expect(laid.edges).toHaveLength(6);
  expect(boxOf(laid, "service:gateway").x).toBeLessThan(boxOf(laid, "service:zeta").x);
  expectTidy(laid);
});

test("an empty graph lays out to nothing", async () => {
  expect(await layoutGraph({ level: 1, nodes: [], relations: [] })).toEqual({ nodes: [], edges: [] });
});

test("a job sits with the apps", () => {
  expect(zoneOf(node("job", "report"))).toBe("apps");
});

// A real repo (test_archi): a crossing-free drawing exists, so the canvas must find it.
const ARCHI: Graph = {
  level: 1,
  nodes: [
    node("static_site", "landing"), node("service", "todolist", { exposure: "public" }),
    node("service", "billings", { exposure: "internal" }), node("cache", "cache"), node("database", "main"),
    node("third_party", "tantor"),
  ],
  relations: [
    rel("call", "static_site:landing", "service:todolist", { env: ["TODOLIST_URL"] }),
    rel("call", "service:todolist", "service:billings", { env: ["BILLINGS_URL"] }),
    rel("link", "service:todolist", "cache:cache", { env: ["REDIS_URL"] }),
    rel("link", "service:todolist", "database:main", { access: "rw" }),
    rel("link", "service:billings", "database:main", { access: "rw" }),
    rel("use", "service:todolist", "third_party:tantor", { env: ["TANTOR_API_KEY"], secret: true }),
  ],
};

test("no link crosses another when a drawing without crossings exists", async () => {
  const laid = await layoutGraph(ARCHI);
  expectTidy(laid);
  expect(crossings(laid)).toEqual([]);
});

test("the big graph: tidy, and no more crossings than the grid forces", async () => {
  const laid = await layoutGraph(BIG);
  expectTidy(laid);
  expect(crossings(laid).length).toBeLessThanOrEqual(11); // was 16 before links looked for paths around
});

test("a link to a third party goes round the middle rather than cross the links under its card", async () => {
  const g: Graph = {
    level: 1,
    nodes: [
      node("service", "api", { exposure: "public" }), node("service", "billing", { exposure: "internal" }),
      node("service", "ledger", { exposure: "internal" }), node("database", "main"), node("database", "audit"),
      node("third_party", "stripe"),
    ],
    relations: [
      rel("call", "service:api", "service:billing", { env: ["BILLING_URL"] }),
      rel("call", "service:api", "service:ledger", { env: ["LEDGER_URL"] }),
      rel("link", "service:api", "database:audit", { access: "rw" }),
      rel("link", "service:ledger", "database:main", { access: "rw" }),
      rel("link", "service:ledger", "database:audit", { access: "rw" }),
      rel("use", "service:billing", "third_party:stripe", { env: ["STRIPE_API_KEY"], secret: true }),
      rel("link", "service:billing", "database:main", { access: "rw" }),
    ],
  };
  const laid = await layoutGraph(g);
  expectTidy(laid);
  expect(crossings(laid)).toEqual([]);
});

test("domains and gateways: their own panel, left of users reach; a domain left of its gateway; labels name the path and the host", async () => {
  const g: Graph = {
    level: 1,
    nodes: [
      node("domain", "shop", { dns_name: "example.com" }), node("gateway", "front", { cdn: false }),
      node("static_site", "web"), node("service", "api", { exposure: "internal" }), node("database", "main"),
    ],
    relations: [
      rel("record", "domain:shop", "gateway:front", { host: "www.example.com" }),
      rel("route", "gateway:front", "static_site:web", { path: "/" }),
      rel("route", "gateway:front", "service:api", { path: "/api" }),
      rel("link", "service:api", "database:main", { access: "rw" }),
    ],
  };
  const laid = await layoutGraph(g);
  const zones = laid.nodes.filter((n) => n.type === "zone").map((n) => (n.data as { label: string }).label);
  expect(zones).toEqual(["Domains & gateways", "Users reach", "Apps", "Data"]);
  expect(inside(laid, "domain:shop", "Domains & gateways") && inside(laid, "gateway:front", "Domains & gateways")).toBe(true);
  const right = (label: string) => panel(laid, label).x + panel(laid, label).width;
  expect(right("Domains & gateways")).toBeLessThan(panel(laid, "Users reach").x);
  expect(boxOf(laid, "domain:shop").x + CARD.width).toBeLessThan(boxOf(laid, "gateway:front").x);
  expect(edgeLabel(g.relations[0])).toBe("www.example.com");
  expect(edgeLabel(g.relations[2])).toBe("/api");
  expectTidy(laid);
  expect(crossings(laid)).toEqual([]);
});

test("a topic: publishers arrive on the left of its bottom, subscribers leave from the right, arrows the way messages go", async () => {
  const g: Graph = {
    level: 1,
    nodes: [node("service", "api", { exposure: "internal" }), node("worker", "mailer"), node("service", "report", { exposure: "internal" }), node("topic", "orders")],
    relations: [
      rel("link", "service:api", "topic:orders", { mode: "publish", env: ["ORDERS_TOPIC"] }),
      rel("link", "service:api", "topic:orders", { mode: "subscribe", env: ["ORDERS_SUBSCRIPTION"] }), // both: two links
      rel("link", "worker:mailer", "topic:orders", { mode: "subscribe", env: ["ORDERS_SUBSCRIPTION"] }),
      rel("link", "service:report", "topic:orders", { mode: "publish", env: ["ORDERS_TOPIC"] }),
    ],
  };
  const laid = await layoutGraph(g);
  expect(new Set(laid.edges.map((e) => e.id)).size).toBe(4);
  const t = boxOf(laid, "topic:orders");
  const mid = t.x + CARD.width / 2;
  const onCard = (pt: { x: number; y: number }, b: { x: number; y: number }) =>
    pt.x >= b.x && pt.x <= b.x + CARD.width && pt.y >= b.y && pt.y <= b.y + CARD.height &&
    (pt.x === b.x || pt.x === b.x + CARD.width || pt.y === b.y || pt.y === b.y + CARD.height);
  for (const e of laid.edges) {
    const pts = e.data!.points;
    const [first, last] = [pts[0], pts[pts.length - 1]];
    const app = boxOf(laid, e.source);
    if (e.data!.relation.props.mode === "publish") {
      expect(last.y, e.id).toBe(t.y + CARD.height); // the arrow ends on the topic
      expect(last.x, e.id).toBeLessThan(mid);
      expect(onCard(first, app), e.id).toBe(true);
    } else {
      expect(first.y, e.id).toBe(t.y + CARD.height); // it starts on the topic
      expect(first.x, e.id).toBeGreaterThan(mid);
      expect(onCard(last, app), e.id).toBe(true); // the arrow ends on the app
    }
  }
  expectTidy(laid);
  expect(crossings(laid)).toEqual([]);
});
