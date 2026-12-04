/**
 * The canvas layout, six panels:
 *
 *                         Files & messages (buckets, queues, topics)
 *   Entry (domains, gateways)  ->  Apps (sites first, then in call order)  ->  Data (databases, caches)
 *                         Third parties
 *
 * Whether an app is public is a tag on its card, not a place: a public app behind a gateway still
 * sits with the apps, right of the gateway that routes to it.
 * Each direction means one thing: right = the way a request goes, then the data the app
 * stores, up = files and messages passed between apps, down = the outside world.
 *
 * Cards sit on a grid: columns of at most 4 cards, rows aligned across columns.
 * Links never cross a card: they run in lanes, the gaps between columns and the
 * channels between rows, and each link gets its own lane where it would run on
 * (or next to) another one. Lanes are ordered so that links cross as little as
 * possible, and some ways are choices (the channel a link takes, the side a band
 * link leaves by, going round the middle, the order of a column): the layout
 * keeps the choices that make fewer links cross. The canvas draws exactly the
 * points computed here.
 */
import type { Edge, Node } from "@xyflow/react";
import type { ConceptNode, ConceptRelation, Graph } from "@/api";

export const CARD = { width: 200, height: 80 }; // name, stack, product
export const MAX_PER_COLUMN = 4;

export type Zone = "files" | "edge" | "apps" | "data" | "outside";
export const ZONE_LABELS: Record<Zone, string> = {
  files: "Files & messages",
  edge: "Entry",
  apps: "Apps",
  data: "Data",
  outside: "Third parties",
};
const PANELS: Zone[] = ["files", "edge", "apps", "data", "outside"];
const MIDDLE: Zone[] = ["edge", "apps", "data"];

const PAD = { x: 24, top: 44, bottom: 24 }; // panel around its cards
const TRACK = 12; // between two parallel links
const MARGIN = 14; // between a card and the first lane
const ROW_GAP = 44; // least space between two rows
const COLUMN_GAP = 64; // least space between two columns of a panel
const PANEL_GAP = 40; // between two panels
const BAND_GAP = 40; // between two cards of a band
const ARROW = 16; // room for the arrow head, before a label
const LABEL_ROW = 20;
const GAP_SEP = 0.3; // two stretches on one gap lane stay this far apart (in card heights): ~24px
const CHANNEL_SEP = 24; // the same in a channel, in px
const EXIT_SHIFT = 3; // links leave a card 3px under where others arrive, so they never run on each other

export type Point = { x: number; y: number };
export type LabelBox = { x: number; y: number; width: number; height: number; text: string };
export type ConceptData = { concept: ConceptNode; selected?: boolean; onSelect?: (id: string) => void; placeholderImage?: string };
export type ZoneData = { label: string; width: number; height: number };
export type RoutedData = { points: Point[]; label?: LabelBox; relation: ConceptRelation };
export type LaidOut = { nodes: Node<ConceptData | ZoneData>[]; edges: Edge<RoutedData>[] };

/** The entry is what the internet hits first; every app, public or not, sits with the apps. */
export function zoneOf(c: ConceptNode): Zone {
  switch (c.kind) {
    case "domain":
    case "gateway":
    case "api_gateway":
      return "edge";
    case "static_site":
    case "service":
    case "worker":
    case "job":
      return "apps";
    case "bucket":
    case "queue":
    case "topic":
      return "files";
    case "third_party":
      return "outside";
    default:
      return "data";
  }
}

const prefix = (id: string) => id.split(":")[1].toUpperCase().replaceAll("-", "_");

/** What the link is made of in the code: the env var(s) carrying it. */
export function edgeLabel(r: ConceptRelation): string {
  const env = ((r.props.env as string[]) ?? []).join(", ");
  if (r.kind === "link" && r.props.access) return `${env || `${prefix(r.target)}_DB_*`} · ${r.props.access}`;
  if (r.kind === "link" && r.props.mode) return `${env} · ${r.props.mode}`;
  if (r.kind === "route") return String(r.props.path);
  if (r.kind === "record") return String(r.props.host);
  return r.kind === "use" && r.props.secret ? `🔒 ${env}` : env;
}

// Monospace 10px label: ~6.1px per character, plus padding.
const labelSize = (text: string) => ({ width: Math.ceil([...text].length * 6.1) + 10, height: 16 });

export async function layoutGraph(graph: Graph): Promise<LaidOut> {
  return untangle(graph);
}

/** Links that cross: a vertical stretch of one cuts a horizontal stretch of the other. */
export function crossingCount(laid: LaidOut): number {
  type Seg = { edge: string; a: Point; b: Point };
  const segs: Seg[] = laid.edges.flatMap((e) => e.data!.points.slice(1).map((b, i) => ({ edge: e.id, a: e.data!.points[i], b })));
  const inside = (v: number, p: number, q: number) => Math.min(p, q) < v && v < Math.max(p, q);
  let n = 0;
  for (const v of segs) {
    if (v.a.x !== v.b.x || v.a.y === v.b.y) continue;
    for (const h of segs) {
      if (h.edge !== v.edge && h.a.y === h.b.y && inside(v.a.x, h.a.x, h.b.x) && inside(h.a.y, v.a.y, v.b.y)) n++;
    }
  }
  return n;
}

const length = (laid: LaidOut) =>
  laid.edges.reduce((sum, e) => sum + e.data!.points.slice(1).reduce((s, b, i) => {
    const a = e.data!.points[i];
    return s + Math.abs(a.x - b.x) + Math.abs(a.y - b.y);
  }, 0), 0);

/** Some ways a link goes are choices (the row channel it crosses columns in, the side a band link
 *  leaves its card by): try the others, one link at a time, and keep any that makes fewer links cross
 *  (or, as many, shorter ones). */
function untangle(graph: Graph): LaidOut {
  const choices = new Map<string, Choice>();
  let { laid, options } = layout(graph, choices);
  const score = (l: LaidOut) => crossingCount(l) * 1e6 + length(l);
  let best = score(laid);
  for (let round = 0; round < 4 && best >= 1e6; round++) {
    let improved = false;
    for (const { id, options: ways } of options) {
      let keep = choices.get(id);
      for (const way of ways) {
        choices.set(id, way);
        const tried = layout(graph, choices).laid;
        const s = score(tried);
        if (s < best) [best, laid, keep, improved] = [s, tried, way, true];
      }
      if (keep === undefined) choices.delete(id);
      else choices.set(id, keep);
    }
    if (!improved) break;
    options = layout(graph, choices).options;
  }
  return laid;
}

// ---------------------------------------------------------------- columns

type Column = { zone: Zone; ids: string[] };
type Spot = { col: number; row: number };

const avg = (xs: number[]) => xs.reduce((a, b) => a + b, 0) / xs.length;
const chunks = <T,>(xs: T[], n: number) => Array.from({ length: Math.ceil(xs.length / n) }, (_, i) => xs.slice(i * n, i * n + n));

/** Call depth inside a group: 0 if no one in the group calls it. A call cycle is cut where it loops back:
 *  walking the calls from the apps nobody calls, the call that returns to an app on the way is dropped. */
function depths(ids: string[], relations: ConceptRelation[]): Map<string, number> {
  const inGroup = new Set(ids);
  const calls = relations.filter((r) => r.kind === "call" && inGroup.has(r.source) && inGroup.has(r.target) && r.source !== r.target);
  const callees = new Map<string, string[]>();
  for (const r of calls) callees.set(r.source, [...(callees.get(r.source) ?? []), r.target].sort());
  const back = new Set<string>();
  const [onPath, seen] = [new Set<string>(), new Set<string>()];
  const walk = (id: string) => {
    seen.add(id);
    onPath.add(id);
    for (const c of callees.get(id) ?? []) {
      if (onPath.has(c)) back.add(`${id}>${c}`);
      else if (!seen.has(c)) walk(c);
    }
    onPath.delete(id);
  };
  const called = new Set(calls.map((r) => r.target));
  [...ids.filter((id) => !called.has(id)), ...ids].forEach((id) => seen.has(id) || walk(id));
  const callers = new Map<string, string[]>();
  for (const r of calls) if (!back.has(`${r.source}>${r.target}`)) callers.set(r.target, [...(callers.get(r.target) ?? []), r.source]);
  const depth = new Map<string, number>();
  const of = (id: string): number => {
    if (!depth.has(id)) depth.set(id, Math.max(0, ...(callers.get(id) ?? []).map((c) => of(c) + 1)));
    return depth.get(id)!;
  };
  ids.forEach(of);
  return depth;
}

const byDepth = (zone: Zone, ids: string[], relations: ConceptRelation[]): Column[] => {
  const depth = depths(ids, relations);
  const max = Math.max(-1, ...depth.values());
  return Array.from({ length: max + 1 }, (_, d) => ({ zone, ids: ids.filter((id) => depth.get(id) === d) }));
};

/** The entry (domains, then gateways), apps (sites, then the others in call order), data. Ordered to cut crossings,
 *  then cut into columns of at most 4. */
function columns(nodes: ConceptNode[], relations: ConceptRelation[], zone: (id: string) => Zone): Column[] {
  const ids = (z: Zone, kind?: (n: ConceptNode) => boolean) =>
    nodes.filter((n) => zoneOf(n) === z && (!kind || kind(n))).map((n) => n.id).sort();
  const logical: Column[] = [
    { zone: "edge" as Zone, ids: ids("edge", (n) => n.kind === "domain") }, // a domain points at a gateway
    { zone: "edge" as Zone, ids: ids("edge", (n) => n.kind === "gateway" || n.kind === "api_gateway") },
    { zone: "apps" as Zone, ids: ids("apps", (n) => n.kind === "static_site") },
    ...byDepth("apps", ids("apps", (n) => n.kind !== "static_site"), relations),
    { zone: "data" as Zone, ids: ids("data") },
  ].filter((c) => c.ids.length > 0);

  const rank = new Map<string, number>();
  const colOf = new Map<string, number>();
  logical.forEach((c, ci) => c.ids.forEach((id, i) => (rank.set(id, i), colOf.set(id, ci))));
  const neighbours = new Map<string, string[]>();
  const bias = new Map<string, number>(); // links up pull a card to the top of its column, links down to the bottom
  for (const r of relations) {
    const tz = zone(r.target);
    if (tz === "files" || tz === "outside") bias.set(r.source, (bias.get(r.source) ?? 0) + (tz === "files" ? -0.9 : 0.9));
    else {
      neighbours.set(r.source, [...(neighbours.get(r.source) ?? []), r.target]);
      neighbours.set(r.target, [...(neighbours.get(r.target) ?? []), r.source]);
    }
  }
  for (let sweep = 0; sweep < 8; sweep++) {
    const order = [...logical.keys()];
    if (sweep % 2) order.reverse();
    for (const ci of order) {
      const key = new Map(logical[ci].ids.map((id) => {
        const ns = (neighbours.get(id) ?? []).filter((m) => colOf.get(m) !== ci);
        return [id, (ns.length ? avg(ns.map((m) => rank.get(m)!)) : rank.get(id)!) + (bias.get(id) ?? 0)];
      }));
      logical[ci].ids.sort((a, b) => key.get(a)! - key.get(b)! || rank.get(a)! - rank.get(b)! || a.localeCompare(b));
      logical[ci].ids.forEach((id, i) => rank.set(id, i));
    }
  }
  return logical.flatMap((c) => chunks(c.ids, MAX_PER_COLUMN).map((ids) => ({ zone: c.zone, ids })));
}

/** Every order of 0..n-1. */
function permutations(n: number): number[][] {
  if (n <= 1) return [[0]];
  return permutations(n - 1).flatMap((o) => Array.from({ length: n }, (_, i) => [...o.slice(0, i), n - 1, ...o.slice(i)]));
}

// a topic link is one per mode: an app may publish and subscribe to one topic
const edgeId = (r: ConceptRelation) => `${r.kind}:${r.source}->${r.target}${r.target.startsWith("topic:") ? `:${r.props.mode}` : ""}`;
/** Messages come out of a topic to its subscribers: that link is drawn from the topic to the app. */
const fromTarget = (r: ConceptRelation) => r.target.startsWith("topic:") && r.props.mode === "subscribe";

// ---------------------------------------------------------------- lanes

type Side = "N" | "S" | "E" | "W";
type End = { card: string; side: Side; f: number; key: number };
type Plan = {
  r: ConceptRelation;
  dir: "side" | "up" | "down";
  src: End;
  dst: End;
  gapA?: number; // gap the link drops into after leaving its card (E side)
  gapB?: number; // gap it arrives from (W side), when it crosses columns
  channel?: number; // row channel it crosses columns in
  laneA?: number;
  laneB?: number;
  laneC?: number; // lane in the channel
  around?: "L" | "R"; // a band link going round the middle, on its left (right): far channel, outer gap, near channel
  laneO?: number; // lane in the outer gap
  laneF?: number; // lane in the far channel
};
/** A stretch of link running along a gap (or a channel), from `lo` to `hi`. Each of its ends turns
 *  off to one side: -1 towards lane 0 (left, or up), +1 away from it. */
type Interval = { lo: number; hi: number; ends: { at: number; to: -1 | 1 }[]; set: (lane: number) => void };

/** Lanes for the stretches of one gap or channel:
 *  1. order them so that as few as possible cross: a stretch's turn crosses every stretch it passes on that side;
 *  2. then pack them in that order: two stretches share a lane only when `sep` apart, so they never look like one line. */
function assignLanes(items: Interval[], sep: number, touch = sep / 4): number {
  const near = (a: Interval, b: Interval) => a.lo < b.hi + sep && b.lo < a.hi + sep;
  const within = (at: number, s: Interval) => s.lo - touch <= at && at <= s.hi + touch; // closer than `touch` looks like a crossing
  // crossings if a is left of (above) b
  const cost = (a: Interval, b: Interval) =>
    !near(a, b) ? 0 :
      a.ends.filter((e) => e.to === 1 && within(e.at, b)).length + b.ends.filter((e) => e.to === -1 && within(e.at, a)).length;
  const total = (order: Interval[]) => order.reduce((sum, a, i) => sum + order.slice(i + 1).reduce((s, b) => s + cost(a, b), 0), 0);
  const insert = (order: Interval[], it: Interval) => {
    let best = order.length;
    let bestCost = Infinity;
    for (let i = 0; i <= order.length; i++) {
      const c = order.slice(0, i).reduce((s, a) => s + cost(a, it), 0) + order.slice(i).reduce((s, b) => s + cost(it, b), 0);
      if (c < bestCost) [best, bestCost] = [i, c];
    }
    order.splice(best, 0, it);
  };
  let order: Interval[] = [];
  for (const it of [...items].sort((a, b) => a.lo - b.lo || a.hi - b.hi)) insert(order, it);
  for (let round = 0; round < 8; round++) {
    const before = total(order);
    for (const it of [...order]) {
      order = order.filter((o) => o !== it);
      insert(order, it);
    }
    if (total(order) >= before) break;
  }
  const lanes: number[] = [];
  order.forEach((it, i) => {
    lanes[i] = 1 + Math.max(-1, ...order.slice(0, i).map((o, j) => (near(o, it) ? lanes[j] : -1)));
    it.set(lanes[i]);
  });
  return lanes.length ? Math.max(...lanes) + 1 : 0;
}

/** Spread the ends on each card side, in the order of where their links go. */
function spread(ends: End[]) {
  const sides = new Map<string, End[]>();
  for (const e of ends) sides.set(`${e.card}|${e.side}`, [...(sides.get(`${e.card}|${e.side}`) ?? []), e]);
  for (const list of sides.values()) {
    list.sort((a, b) => a.key - b.key);
    list.forEach((e, i) => (e.f = (i + 1) / (list.length + 1)));
  }
}

// ---------------------------------------------------------------- layout

type Choice = number | string; // a link's row channel, or how a band link goes: its side ("E"), and maybe round the middle ("E>R")
type Options = { id: string; options: Choice[] }[];

function layout(graph: Graph, choices: Map<string, Choice>): { laid: LaidOut; options: Options } {
  if (graph.nodes.length === 0) return { laid: { nodes: [], edges: [] }, options: [] };
  const options: Options = [];
  const { width: W, height: H } = CARD;
  const byId = new Map(graph.nodes.map((n) => [n.id, n]));
  const zone = (id: string) => zoneOf(byId.get(id)!);
  const relations = graph.relations.filter(
    (r) => byId.has(r.source) && byId.has(r.target) && r.source !== r.target && MIDDLE.includes(zone(r.source)),
  );

  // 1. the middle grid
  const cols = columns(graph.nodes, relations, zone).map((c, i) => {
    // the order of a column's cards is a choice too
    if (c.ids.length > 1) options.push({ id: `order:${i}`, options: permutations(c.ids.length).map((o) => o.join(",")) });
    const chosen = choices.get(`order:${i}`);
    return typeof chosen === "string" ? { ...c, ids: chosen.split(",").map((j) => c.ids[Number(j)]) } : c;
  });
  const C = cols.length;
  const R = Math.max(0, ...cols.map((c) => c.ids.length));
  const at = new Map<string, Spot>();
  cols.forEach((c, col) => c.ids.forEach((id, row) => at.set(id, { col, row })));
  const isLast = (s: Spot) => s.row === cols[s.col].ids.length - 1;
  const absY = (s: Spot, e: End) => 2 * s.row + 0.5 + e.f + (e.side === "E" ? EXIT_SHIFT / H : 0); // card spans one unit
  const channelY = (k: number) => 2 * k;

  // 2. which way each link goes
  const plans: Plan[] = relations.map((r) => {
    const s = at.get(r.source)!;
    const tz = zone(r.target);
    // to a band: straight out of the top (bottom) when nothing is in the way, else up (down) a gap,
    // right of the card or left of it; which one is a choice
    if (tz === "files" || tz === "outside") {
      const up = tz === "files";
      const edge = up ? s.row === 0 : isLast(s);
      const chosen = choices.get(edgeId(r));
      const [way, around] = typeof chosen === "string" ? chosen.split(">") : [];
      const side: Side = way === "E" || way === "W" ? way : edge ? (up ? "N" : "S") : "E";
      const ways = ["E", "W", "E>L", "E>R", "W>L", "W>R"];
      options.push({ id: edgeId(r), options: edge ? [up ? "N" : "S", ...ways] : ways });
      // round the middle, it leaves its card towards the far channel
      const key = side === "E" || side === "W" ? ((up && !around) || (!up && around) ? -1 : 2 * R + 1) : 0;
      return {
        r, dir: up ? "up" : "down", src: { card: r.source, side, f: 0, key }, dst: { card: r.target, side: up ? "S" : "N", f: 0, key: 0 },
        around: around as Plan["around"],
      };
    }
    const t = at.get(r.target)!;
    const plan: Plan = { r, dir: "side", src: { card: r.source, side: "E", f: 0, key: 0 }, dst: { card: r.target, side: "W", f: 0, key: 0 }, gapA: s.col + 1, gapB: t.col };
    if (plan.gapA !== plan.gapB) {
      const cost = (k: number) => Math.abs(channelY(k) - (2 * s.row + 1)) + Math.abs(channelY(k) - (2 * t.row + 1));
      const chosen = choices.get(edgeId(r));
      plan.channel = typeof chosen === "number" ? chosen : [...Array(R + 1).keys()].reduce((best, k) => (cost(k) < cost(best) ? k : best), 0);
      options.push({ id: edgeId(r), options: [...Array(R + 1).keys()] });
      plan.src.key = plan.dst.key = channelY(plan.channel);
    } else {
      plan.src.key = 2 * t.row + 1;
      plan.dst.key = 2 * s.row + 1;
    }
    return plan;
  });
  // tie-break ends going the same way by where the other end sits
  plans.forEach((p) => {
    const other = (id: string) => (at.has(id) ? at.get(id)!.row / (R + 1) : 0);
    p.src.key += other(p.r.target) * 0.01;
    p.dst.key += other(p.r.source) * 0.01;
  });
  const sideEnds = plans.flatMap((p) => [p.src, p.dst]).filter((e) => e.side === "E" || e.side === "W");
  spread(sideEnds);
  straighten(plans.filter((p) => p.dir === "side" && p.channel === undefined), sideEnds, at, H);

  // 3. lanes in the gaps between columns (in grid units, before anything has a size)
  const gapItems: Interval[][] = Array.from({ length: C + 1 }, () => []);
  // a stretch in a gap comes in at `from` (from the left unless said otherwise) and leaves at `to` (rightwards unless said otherwise)
  const gapStretch = (from: number, to: number, set: (l: number) => void, leaves: -1 | 1 = 1, comes: -1 | 1 = -1): Interval => ({
    lo: Math.min(from, to), hi: Math.max(from, to), ends: [{ at: from, to: comes }, { at: to, to: leaves }], set,
  });
  for (const p of plans) {
    const s = at.get(p.r.source)!;
    const yS = absY(s, p.src);
    if (p.dir === "side") {
      const yT = absY(at.get(p.r.target)!, p.dst);
      if (p.channel === undefined) {
        gapItems[p.gapA!].push(gapStretch(yS, yT, (l) => (p.laneA = l)));
      } else {
        const yC = channelY(p.channel);
        const back = p.gapB! < p.gapA!; // a call cycle: the channel runs right to left
        gapItems[p.gapA!].push(gapStretch(yS, yC, (l) => (p.laneA = l), back ? -1 : 1));
        gapItems[p.gapB!].push(gapStretch(yC, yT, (l) => (p.laneB = l), 1, back ? 1 : -1));
      }
    } else if (p.src.side === "E" || p.src.side === "W") {
      const right = p.src.side === "E";
      p.gapA = right ? s.col + 1 : s.col;
      const [near, far] = p.dir === "up" ? [channelY(0), channelY(R)] : [channelY(R), channelY(0)];
      const comes = right ? -1 : 1;
      if (!p.around) {
        // it turns back over its card, to the band card
        gapItems[p.gapA].push(gapStretch(yS, near, (l) => (p.laneA = l), comes, comes));
      } else {
        const out = p.around === "R" ? 1 : -1;
        gapItems[p.gapA].push(gapStretch(yS, far, (l) => (p.laneA = l), out, comes));
        // the outer gap: in from the far channel, out to the near one, both on the middle's side
        gapItems[p.around === "R" ? C : 0].push(gapStretch(far, near, (l) => (p.laneO = l), -out as -1 | 1, -out as -1 | 1));
      }
    }
  }
  const gapLanes = gapItems.map((items) => assignLanes(items, GAP_SEP));

  // 4. column positions: each gap holds its lanes, then the labels of the links arriving through it
  const labelOf = (p: Plan) => ({ text: edgeLabel(p.r), ...labelSize(edgeLabel(p.r)) });
  const gapLabel = Array.from({ length: C + 1 }, (_, g) =>
    Math.max(0, ...plans.filter((p) => p.dir === "side" && (p.gapB === g)).map((p) => labelOf(p).width)),
  );
  const gapWidth = gapLanes.map((lanes, g) => {
    const lanesWidth = lanes ? 2 * MARGIN + (lanes - 1) * TRACK : 0;
    if (g === 0 || g === C) return PAD.x + lanesWidth; // the outer gaps' lanes run outside the panels
    const base = cols[g - 1].zone === cols[g].zone ? COLUMN_GAP : 2 * PAD.x + PANEL_GAP;
    const labels = gapLabel[g] ? gapLabel[g] + ARROW + 4 + (lanes ? 0 : MARGIN) : 0;
    return Math.max(base, lanesWidth + labels);
  });
  const colX: number[] = [];
  for (let c = 0, x = gapWidth[0]; c < C; c++) {
    colX.push(x);
    x += W + gapWidth[c + 1];
  }
  const gapStart = (g: number) => (g === 0 ? 0 : colX[g - 1] + W);
  const laneX = (g: number, lane: number) => gapStart(g) + (g === C && C > 0 ? PAD.x : 0) + MARGIN + lane * TRACK;
  const middleLeft = C ? colX[0] - PAD.x : 0;
  const middleRight = C ? colX[C - 1] + W + PAD.x : 0;

  // 5. bands: each card above (or under) the apps that link to it
  const bandX = new Map<string, number>();
  const placeBand = (z: Zone) => {
    const want = new Map<string, number>();
    for (const n of graph.nodes) {
      if (zoneOf(n) !== z) continue;
      const xs = plans.filter((p) => p.r.target === n.id).map((p) => colX[at.get(p.r.source)!.col] + W / 2);
      want.set(n.id, xs.length ? avg(xs) - W / 2 : Infinity);
    }
    const ids = [...want.keys()].sort((a, b) => want.get(a)! - want.get(b)! || a.localeCompare(b));
    let prev = -Infinity;
    for (const id of ids) {
      const w = want.get(id)!;
      const x = Math.max(Number.isFinite(w) ? w : -Infinity, prev + W + BAND_GAP, middleLeft + PAD.x);
      bandX.set(id, x);
      prev = x;
    }
    // pull back in from the right edge as far as the left edge allows
    let next = Infinity;
    for (const id of [...ids].reverse()) {
      const x = Math.max(middleLeft + PAD.x, Math.min(bandX.get(id)!, next - W - BAND_GAP, middleRight - PAD.x - W));
      bandX.set(id, x);
      next = x;
    }
    for (let i = 1; i < ids.length; i++) bandX.set(ids[i], Math.max(bandX.get(ids[i])!, bandX.get(ids[i - 1])! + W + BAND_GAP));
    return ids;
  };
  const topIds = placeBand("files");
  const bottomIds = placeBand("outside");

  // 6. ends on the top and bottom sides, in the order of the other end's x
  const inGap = (p: Plan) => p.src.side === "E" || p.src.side === "W"; // a band link going up (down) a gap
  const srcX = (p: Plan) =>
    inGap(p) ? laneX(p.gapA!, p.laneA!) : colX[at.get(p.r.source)!.col] + p.src.f * W;
  for (const p of plans) if (p.dir !== "side" && !inGap(p)) p.src.key = bandX.get(p.r.target)!;
  spread(plans.filter((p) => p.dir !== "side" && !inGap(p)).map((p) => p.src));
  // where a band link reaches its channel to the band: out of its card, or up (down) the outer gap
  const riseX = (p: Plan) => (p.around ? laneX(p.around === "R" ? C : 0, p.laneO!) : srcX(p));
  // on a topic, publishers arrive on the left half, subscribers leave from the right one
  for (const p of plans) if (p.dir !== "side") p.dst.key = riseX(p) + (p.r.target.startsWith("topic:") ? (fromTarget(p.r) ? 1e6 : -1e6) : 0);
  spread(plans.filter((p) => p.dir !== "side").map((p) => p.dst));
  const exits = new Set(plans.filter((p) => p.dir !== "side" && !inGap(p)).map((p) => Math.round(srcX(p))));
  const dstX = (p: Plan) => {
    const x = bandX.get(p.r.target)! + p.dst.f * W;
    return exits.has(Math.round(x)) && Math.round(riseX(p)) !== Math.round(x) ? x + 5 : x; // never on another link's way up
  };

  // 7. lanes in the channels between rows (real x now)
  const channelItems: Interval[][] = Array.from({ length: R + 1 }, () => []);
  // a stretch in a channel turns up (-1) or down (+1) at each end
  const channelStretch = (a: number, ta: -1 | 1, b: number, tb: -1 | 1, set: (l: number) => void): Interval => ({
    lo: Math.min(a, b), hi: Math.max(a, b), ends: [{ at: a, to: ta }, { at: b, to: tb }], set,
  });
  const way = (y: number, k: number): -1 | 1 => (y < channelY(k) ? -1 : 1);
  for (const p of plans) {
    if (p.dir === "side" && p.channel !== undefined) {
      const [a, b] = [laneX(p.gapA!, p.laneA!), laneX(p.gapB!, p.laneB!)];
      const yS = absY(at.get(p.r.source)!, p.src);
      const yT = absY(at.get(p.r.target)!, p.dst);
      channelItems[p.channel].push(channelStretch(a, way(yS, p.channel), b, way(yT, p.channel), (l) => (p.laneC = l)));
    } else if (p.dir !== "side") {
      const up = p.dir === "up";
      channelItems[up ? 0 : R].push(channelStretch(riseX(p), up ? 1 : -1, dstX(p), up ? -1 : 1, (l) => (p.laneC = l)));
      if (p.around) {
        // the far channel: from its gap to the outer gap, turning back towards the middle at both ends
        const back = up ? -1 : 1;
        channelItems[up ? R : 0].push(channelStretch(srcX(p), back, riseX(p), back, (l) => (p.laneF = l)));
      }
    }
  }
  const channelLanes = channelItems.map((items) => assignLanes(items, CHANNEL_SEP));

  // labels of links into a band: rows, so that two never overlap
  const bandLabelRows = (dir: "up" | "down") => {
    const items: Interval[] = [];
    const row = new Map<Plan, number>();
    for (const p of plans.filter((q) => q.dir === dir)) {
      const { width } = labelOf(p);
      const x = dstX(p);
      items.push({ lo: x - width / 2 - 6, hi: x + width / 2 + 6, ends: [], set: (l) => row.set(p, l) });
    }
    return { rows: assignLanes(items, 0), row };
  };
  const topLabels = bandLabelRows("up");
  const bottomLabels = bandLabelRows("down");

  // 8. heights, top to bottom
  const lanesHeight = (lanes: number) => (lanes ? 2 * MARGIN + (lanes - 1) * TRACK : 0);
  let y = 0;
  const topY = PAD.top;
  if (topIds.length) y = PAD.top + H + PAD.bottom;
  const topLabelY = y + 6;
  y += topLabels.rows ? 6 + topLabels.rows * LABEL_ROW : 0;
  const channel0 = y;
  y += Math.max(lanesHeight(channelLanes[0]), topIds.length ? 24 : 0);
  const middleTop = y;
  const rowY: number[] = [];
  const channelTop: number[] = [channel0];
  y += PAD.top;
  for (let k = 0; k < R; k++) {
    if (k > 0) {
      const h = Math.max(ROW_GAP, lanesHeight(channelLanes[k]));
      channelTop[k] = y + (h - lanesHeight(channelLanes[k])) / 2;
      y += h;
    }
    rowY.push(y);
    y += H;
  }
  const middleBottom = R ? y + PAD.bottom : middleTop;
  y = middleBottom;
  channelTop[R] = y;
  y += Math.max(lanesHeight(channelLanes[R]), bottomIds.length ? 24 : 0);
  const bottomLabelY = y + 6;
  y += bottomLabels.rows ? 6 + bottomLabels.rows * LABEL_ROW : 0;
  const bottomPanelTop = y;
  const bottomY = y + PAD.top;

  const laneY = (k: number, lane: number) => channelTop[k] + MARGIN + lane * TRACK;
  const pos = new Map<string, Point>();
  for (const [id, s] of at) pos.set(id, { x: colX[s.col], y: rowY[s.row] });
  for (const id of topIds) pos.set(id, { x: bandX.get(id)!, y: topY });
  for (const id of bottomIds) pos.set(id, { x: bandX.get(id)!, y: bottomY });

  // 9. the points of each link, and its label
  const round = (v: number) => Math.round(v * 100) / 100; // so ends meant to be level are exactly level
  const pinY = (_: Plan, e: End) => round(pos.get(e.card)!.y + e.f * H + (e.side === "E" ? EXIT_SHIFT : 0));
  const edges: Edge<RoutedData>[] = plans.map((p) => {
    const s = pos.get(p.r.source)!;
    const t = pos.get(p.r.target)!;
    const label = labelOf(p);
    let pts: Point[];
    let box: Omit<LabelBox, "text">;
    if (p.dir === "side") {
      const [yS, yT] = [pinY(p, p.src), pinY(p, p.dst)];
      const xA = laneX(p.gapA!, p.laneA!);
      if (p.channel === undefined) {
        pts = [{ x: s.x + W, y: yS }, { x: xA, y: yS }, { x: xA, y: yT }, { x: t.x, y: yT }];
      } else {
        const [xB, yC] = [laneX(p.gapB!, p.laneB!), laneY(p.channel, p.laneC!)];
        pts = [{ x: s.x + W, y: yS }, { x: xA, y: yS }, { x: xA, y: yC }, { x: xB, y: yC }, { x: xB, y: yT }, { x: t.x, y: yT }];
      }
      box = { x: t.x - ARROW - label.width, y: yT - label.height / 2, width: label.width, height: label.height };
    } else {
      const up = p.dir === "up";
      const yC = laneY(up ? 0 : R, p.laneC!);
      const xT = dstX(p);
      const yEnd = up ? t.y + H : t.y;
      const start: Point[] = inGap(p)
        ? [{ x: p.src.side === "E" ? s.x + W : s.x, y: pinY(p, p.src) }, { x: srcX(p), y: pinY(p, p.src) }]
        : [{ x: srcX(p), y: up ? s.y : s.y + H }];
      const round: Point[] = p.around
        ? [{ x: srcX(p), y: laneY(up ? R : 0, p.laneF!) }, { x: riseX(p), y: laneY(up ? R : 0, p.laneF!) }]
        : [];
      pts = [...start, ...round, { x: riseX(p), y: yC }, { x: xT, y: yC }, { x: xT, y: yEnd }];
      const labels = up ? topLabels : bottomLabels;
      const rowTop = (up ? topLabelY : bottomLabelY) + labels.row.get(p)! * LABEL_ROW;
      box = { x: xT - label.width / 2, y: rowTop, width: label.width, height: label.height };
    }
    return {
      id: edgeId(p.r),
      source: p.r.source,
      target: p.r.target,
      type: "routed",
      data: { points: fromTarget(p.r) ? simplify(pts).reverse() : simplify(pts), relation: p.r, label: { ...box, text: label.text } },
    };
  });

  // 10. panels
  const nodes: Node<ConceptData | ZoneData>[] = graph.nodes.map((n) => ({
    id: n.id,
    type: "concept",
    position: pos.get(n.id)!,
    style: { width: W, height: H },
    data: { concept: n },
  }));
  const bandRight = Math.max(middleRight, ...[...topIds, ...bottomIds].map((id) => bandX.get(id)! + W + PAD.x));
  const panel = (z: Zone): [number, number, number, number] | null => {
    if (z === "files") return topIds.length ? [middleLeft, 0, bandRight, PAD.top + H + PAD.bottom] : null;
    if (z === "outside") return bottomIds.length ? [middleLeft, bottomPanelTop, bandRight, bottomY + H + PAD.bottom] : null;
    const cs = cols.map((c, i) => (c.zone === z ? i : -1)).filter((i) => i >= 0);
    if (!cs.length) return null;
    return [colX[cs[0]] - PAD.x, middleTop, colX[cs[cs.length - 1]] + W + PAD.x, middleBottom];
  };
  const zones: Node<ZoneData>[] = PANELS.flatMap((z) => {
    const b = panel(z);
    if (!b) return [];
    const [x1, y1, x2, y2] = b;
    return [{
      id: `zone:${z}`,
      type: "zone",
      position: { x: x1, y: y1 },
      style: { width: x2 - x1, height: y2 - y1 },
      data: { label: ZONE_LABELS[z], width: x2 - x1, height: y2 - y1 },
      draggable: false,
      selectable: false,
      zIndex: -1,
    }];
  });
  return { laid: { nodes: [...zones, ...nodes], edges }, options };
}

/** Two cards side by side, same row: when one end is alone on its side, it moves level with the
 *  other end, and the link is a straight line. */
function straighten(plans: Plan[], ends: End[], at: Map<string, Spot>, H: number) {
  const count = new Map<string, number>();
  for (const e of ends) count.set(`${e.card}|${e.side}`, (count.get(`${e.card}|${e.side}`) ?? 0) + 1);
  const alone = (e: End) => count.get(`${e.card}|${e.side}`) === 1;
  const fits = (f: number) => f >= 0.15 && f <= 0.85;
  for (const p of plans) {
    if (at.get(p.r.source)!.row !== at.get(p.r.target)!.row) continue;
    const level = p.src.f + EXIT_SHIFT / H; // where the exit actually is
    if (alone(p.dst) && fits(level)) p.dst.f = level;
    else if (alone(p.src) && fits(p.dst.f - EXIT_SHIFT / H)) p.src.f = p.dst.f - EXIT_SHIFT / H;
  }
}

/** Drop repeated points and points in the middle of a straight run. */
function simplify(points: Point[]): Point[] {
  const out: Point[] = [];
  for (const p of points) {
    const last = out[out.length - 1];
    if (last && last.x === p.x && last.y === p.y) continue;
    const before = out[out.length - 2];
    if (before && last && ((before.x === last.x && last.x === p.x) || (before.y === last.y && last.y === p.y))) out.pop();
    out.push(p);
  }
  return out;
}
