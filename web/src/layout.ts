/**
 * The canvas layout, five panels:
 *
 *                 Files & messages (buckets, queues, topics)
 *   Users reach  ->  Apps (in call order)  ->  Data (databases, caches)
 *                 Third parties
 *
 * Each direction means one thing: right = data the app stores, up = files and
 * messages passed between apps, down = the outside world.
 *
 * Cards sit on a grid: columns of at most 4 cards, rows aligned across columns.
 * Links never cross a card: they run in lanes, the gaps between columns and the
 * channels between rows, and each link gets its own lane where it would run on
 * another one. The canvas draws exactly the points computed here.
 */
import type { Edge, Node } from "@xyflow/react";
import type { ConceptNode, ConceptRelation, Graph } from "@/api";

export const CARD = { width: 200, height: 80 }; // name, stack, product
export const MAX_PER_COLUMN = 4;

export type Zone = "files" | "users" | "apps" | "data" | "outside";
export const ZONE_LABELS: Record<Zone, string> = {
  files: "Files & messages",
  users: "Users reach",
  apps: "Apps",
  data: "Data",
  outside: "Third parties",
};
const PANELS: Zone[] = ["files", "users", "apps", "data", "outside"];
const MIDDLE: Zone[] = ["users", "apps", "data"];

const PAD = { x: 24, top: 44, bottom: 24 }; // panel around its cards
const TRACK = 12; // between two parallel links
const MARGIN = 14; // between a card and the first lane
const ROW_GAP = 44; // least space between two rows
const COLUMN_GAP = 64; // least space between two columns of a panel
const PANEL_GAP = 40; // between two panels
const BAND_GAP = 40; // between two cards of a band
const ARROW = 16; // room for the arrow head, before a label
const LABEL_ROW = 20;
const EXIT_SHIFT = 3; // links leave a card 3px under where others arrive, so they never run on each other

export type Point = { x: number; y: number };
export type LabelBox = { x: number; y: number; width: number; height: number; text: string };
export type ConceptData = { concept: ConceptNode; selected?: boolean; onSelect?: (id: string) => void; placeholderImage?: string };
export type ZoneData = { label: string; width: number; height: number };
export type RoutedData = { points: Point[]; label?: LabelBox; relation: ConceptRelation };
export type LaidOut = { nodes: Node<ConceptData | ZoneData>[]; edges: Edge<RoutedData>[] };

/** Users reach = what users hit: static sites and public services. Exposure alone decides. */
export function zoneOf(c: ConceptNode): Zone {
  switch (c.kind) {
    case "static_site":
      return "users";
    case "service":
      return c.props.exposure === "public" ? "users" : "apps";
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
  return r.kind === "use" && r.props.secret ? `🔒 ${env}` : env;
}

// Monospace 10px label: ~6.1px per character, plus padding.
const labelSize = (text: string) => ({ width: Math.ceil([...text].length * 6.1) + 10, height: 16 });

export async function layoutGraph(graph: Graph): Promise<LaidOut> {
  return layout(graph);
}

// ---------------------------------------------------------------- columns

type Column = { zone: Zone; ids: string[] };
type Spot = { col: number; row: number };

const avg = (xs: number[]) => xs.reduce((a, b) => a + b, 0) / xs.length;
const chunks = <T,>(xs: T[], n: number) => Array.from({ length: Math.ceil(xs.length / n) }, (_, i) => xs.slice(i * n, i * n + n));

/** Call depth inside a group: 0 if no one in the group calls it. A call cycle is cut. */
function depths(ids: string[], relations: ConceptRelation[]): Map<string, number> {
  const inGroup = new Set(ids);
  const callers = new Map<string, string[]>();
  for (const r of relations) {
    if (r.kind === "call" && inGroup.has(r.source) && inGroup.has(r.target)) callers.set(r.target, [...(callers.get(r.target) ?? []), r.source]);
  }
  const depth = new Map<string, number>();
  const visiting = new Set<string>();
  const of = (id: string): number => {
    if (depth.has(id)) return depth.get(id)!;
    if (visiting.has(id)) return -1;
    visiting.add(id);
    const d = Math.max(0, ...(callers.get(id) ?? []).map((c) => of(c) + 1));
    visiting.delete(id);
    depth.set(id, d);
    return d;
  };
  ids.forEach(of);
  return depth;
}

const byDepth = (zone: Zone, ids: string[], relations: ConceptRelation[]): Column[] => {
  const depth = depths(ids, relations);
  const max = Math.max(-1, ...depth.values());
  return Array.from({ length: max + 1 }, (_, d) => ({ zone, ids: ids.filter((id) => depth.get(id) === d) }));
};

/** Users reach (sites, then public APIs in call order), apps in call order, data. Ordered to cut crossings,
 *  then cut into columns of at most 4. */
function columns(nodes: ConceptNode[], relations: ConceptRelation[], zone: (id: string) => Zone): Column[] {
  const ids = (z: Zone, kind?: (n: ConceptNode) => boolean) =>
    nodes.filter((n) => zoneOf(n) === z && (!kind || kind(n))).map((n) => n.id).sort();
  const logical: Column[] = [
    { zone: "users" as Zone, ids: ids("users", (n) => n.kind === "static_site") },
    ...byDepth("users", ids("users", (n) => n.kind !== "static_site"), relations),
    ...byDepth("apps", ids("apps"), relations),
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
};
type Interval = { lo: number; hi: number; set: (lane: number) => void };

/** Fewest lanes such that two links on one lane never overlap (touching counts as overlap). */
function assignLanes(items: Interval[]): number {
  const ends: number[] = [];
  for (const it of [...items].sort((a, b) => a.lo - b.lo || a.hi - b.hi)) {
    let lane = ends.findIndex((end) => end < it.lo);
    if (lane < 0) lane = ends.push(it.hi) - 1;
    else ends[lane] = it.hi;
    it.set(lane);
  }
  return ends.length;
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

function layout(graph: Graph): LaidOut {
  if (graph.nodes.length === 0) return { nodes: [], edges: [] };
  const { width: W, height: H } = CARD;
  const byId = new Map(graph.nodes.map((n) => [n.id, n]));
  const zone = (id: string) => zoneOf(byId.get(id)!);
  const relations = graph.relations.filter(
    (r) => byId.has(r.source) && byId.has(r.target) && r.source !== r.target && MIDDLE.includes(zone(r.source)),
  );

  // 1. the middle grid
  const cols = columns(graph.nodes, relations, zone);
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
    if (tz === "files") {
      const side: Side = s.row === 0 ? "N" : "E";
      return { r, dir: "up", src: { card: r.source, side, f: 0, key: side === "E" ? -1 : 0 }, dst: { card: r.target, side: "S", f: 0, key: 0 } };
    }
    if (tz === "outside") {
      const side: Side = isLast(s) ? "S" : "E";
      return { r, dir: "down", src: { card: r.source, side, f: 0, key: side === "E" ? 2 * R + 1 : 0 }, dst: { card: r.target, side: "N", f: 0, key: 0 } };
    }
    const t = at.get(r.target)!;
    const plan: Plan = { r, dir: "side", src: { card: r.source, side: "E", f: 0, key: 0 }, dst: { card: r.target, side: "W", f: 0, key: 0 }, gapA: s.col + 1, gapB: t.col };
    if (plan.gapA !== plan.gapB) {
      const cost = (k: number) => Math.abs(channelY(k) - (2 * s.row + 1)) + Math.abs(channelY(k) - (2 * t.row + 1));
      plan.channel = [...Array(R + 1).keys()].reduce((best, k) => (cost(k) < cost(best) ? k : best), 0);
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
  for (const p of plans) {
    const s = at.get(p.r.source)!;
    const yS = absY(s, p.src);
    if (p.dir === "side") {
      const yT = absY(at.get(p.r.target)!, p.dst);
      if (p.channel === undefined) {
        gapItems[p.gapA!].push({ lo: Math.min(yS, yT), hi: Math.max(yS, yT), set: (l) => (p.laneA = l) });
      } else {
        const yC = channelY(p.channel);
        gapItems[p.gapA!].push({ lo: Math.min(yS, yC), hi: Math.max(yS, yC), set: (l) => (p.laneA = l) });
        gapItems[p.gapB!].push({ lo: Math.min(yT, yC), hi: Math.max(yT, yC), set: (l) => (p.laneB = l) });
      }
    } else if (p.src.side === "E") {
      p.gapA = s.col + 1;
      const yC = p.dir === "up" ? channelY(0) : channelY(R);
      gapItems[p.gapA].push({ lo: Math.min(yS, yC), hi: Math.max(yS, yC), set: (l) => (p.laneA = l) });
    }
  }
  const gapLanes = gapItems.map(assignLanes);

  // 4. column positions: each gap holds its lanes, then the labels of the links arriving through it
  const labelOf = (p: Plan) => ({ text: edgeLabel(p.r), ...labelSize(edgeLabel(p.r)) });
  const gapLabel = Array.from({ length: C + 1 }, (_, g) =>
    Math.max(0, ...plans.filter((p) => p.dir === "side" && (p.gapB === g)).map((p) => labelOf(p).width)),
  );
  const gapWidth = gapLanes.map((lanes, g) => {
    const base = g === 0 || g === C ? PAD.x : cols[g - 1].zone === cols[g].zone ? COLUMN_GAP : 2 * PAD.x + PANEL_GAP;
    const lanesWidth = lanes ? 2 * MARGIN + (lanes - 1) * TRACK : 0;
    const labels = gapLabel[g] ? gapLabel[g] + ARROW + 4 + (lanes ? 0 : MARGIN) : 0;
    return Math.max(base, lanesWidth + labels);
  });
  const colX: number[] = [];
  for (let c = 0, x = gapWidth[0]; c < C; c++) {
    colX.push(x);
    x += W + gapWidth[c + 1];
  }
  const gapStart = (g: number) => (g === 0 ? 0 : colX[g - 1] + W);
  const laneX = (g: number, lane: number) => gapStart(g) + MARGIN + lane * TRACK;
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
  const srcX = (p: Plan) =>
    p.src.side === "E" ? laneX(p.gapA!, p.laneA!) : colX[at.get(p.r.source)!.col] + p.src.f * W;
  for (const p of plans) if (p.dir !== "side" && p.src.side !== "E") p.src.key = bandX.get(p.r.target)!;
  spread(plans.filter((p) => p.dir !== "side" && p.src.side !== "E").map((p) => p.src));
  for (const p of plans) if (p.dir !== "side") p.dst.key = srcX(p);
  spread(plans.filter((p) => p.dir !== "side").map((p) => p.dst));
  const exits = new Set(plans.filter((p) => p.dir !== "side" && p.src.side !== "E").map((p) => Math.round(srcX(p))));
  const dstX = (p: Plan) => {
    const x = bandX.get(p.r.target)! + p.dst.f * W;
    return exits.has(Math.round(x)) && Math.round(srcX(p)) !== Math.round(x) ? x + 5 : x; // never on another link's way up
  };

  // 7. lanes in the channels between rows (real x now)
  const channelItems: Interval[][] = Array.from({ length: R + 1 }, () => []);
  for (const p of plans) {
    if (p.dir === "side" && p.channel !== undefined) {
      const [a, b] = [laneX(p.gapA!, p.laneA!), laneX(p.gapB!, p.laneB!)];
      channelItems[p.channel].push({ lo: Math.min(a, b), hi: Math.max(a, b), set: (l) => (p.laneC = l) });
    } else if (p.dir !== "side") {
      const [a, b] = [srcX(p), dstX(p)];
      channelItems[p.dir === "up" ? 0 : R].push({ lo: Math.min(a, b), hi: Math.max(a, b), set: (l) => (p.laneC = l) });
    }
  }
  const channelLanes = channelItems.map(assignLanes);

  // labels of links into a band: rows, so that two never overlap
  const bandLabelRows = (dir: "up" | "down") => {
    const items: Interval[] = [];
    const row = new Map<Plan, number>();
    for (const p of plans.filter((q) => q.dir === dir)) {
      const { width } = labelOf(p);
      const x = dstX(p);
      items.push({ lo: x - width / 2 - 6, hi: x + width / 2 + 6, set: (l) => row.set(p, l) });
    }
    return { rows: assignLanes(items), row };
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
      const start: Point[] = p.src.side === "E"
        ? [{ x: s.x + W, y: pinY(p, p.src) }, { x: srcX(p), y: pinY(p, p.src) }]
        : [{ x: srcX(p), y: up ? s.y : s.y + H }];
      pts = [...start, { x: srcX(p), y: yC }, { x: xT, y: yC }, { x: xT, y: yEnd }];
      const labels = up ? topLabels : bottomLabels;
      const rowTop = (up ? topLabelY : bottomLabelY) + labels.row.get(p)! * LABEL_ROW;
      box = { x: xT - label.width / 2, y: rowTop, width: label.width, height: label.height };
    }
    return {
      id: `${p.r.kind}:${p.r.source}->${p.r.target}`,
      source: p.r.source,
      target: p.r.target,
      type: "routed",
      data: { points: simplify(pts), relation: p.r, label: { ...box, text: label.text } },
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
  return { nodes: [...zones, ...nodes], edges };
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
