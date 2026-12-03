/**
 * Left-to-right layout: users reach -> apps (in call order) -> data, with third parties under it.
 *
 * ELK's layered algorithm places the cards (one partition per zone) and routes
 * every link orthogonally through the gaps, so no link runs over or under a card.
 * The canvas draws exactly the points ELK returns.
 */
import ELK, { type ElkExtendedEdge, type ElkNode } from "elkjs/lib/elk.bundled.js";
import type { Edge, Node } from "@xyflow/react";
import type { ConceptNode, ConceptRelation, Graph } from "@/api";

export const CARD = { width: 200, height: 80 }; // name, stack, product
export const ZONES = ["Users reach", "Apps", "Data", "Third parties"] as const;
const ZONE_PAD = { x: 24, top: 44, bottom: 24 };

export type Point = { x: number; y: number };
export type LabelBox = { x: number; y: number; width: number; height: number; text: string };
export type ConceptData = { concept: ConceptNode; selected?: boolean; onSelect?: (id: string) => void; placeholderImage?: string };
export type ZoneData = { label: string; width: number; height: number };
export type RoutedData = { points: Point[]; label?: LabelBox; relation: ConceptRelation };
export type LaidOut = { nodes: Node<ConceptData | ZoneData>[]; edges: Edge<RoutedData>[] };

/** Users reach = what is exposed to users: static sites, and public services (one column,
 *  sites on top). Internal services are apps. Exposure alone decides. Data (databases and
 *  caches, buckets) and third parties share the last column, as two panels: third parties under. */
export function zoneOf(c: ConceptNode, _graph?: Graph): number {
  if (c.kind === "static_site") return 0;
  if (c.kind === "service") return c.props.exposure === "public" ? 0 : 1;
  if (c.kind === "worker") return 1; // no URL: never in users reach
  return c.kind === "third_party" ? 3 : 2;
}

/** ELK column groups, left to right: users reach, apps, then data and third parties together. */
const partitionOf = (c: ConceptNode, graph: Graph) => Math.min(zoneOf(c, graph), 2);

// An invisible card between the data and the third parties, so their two panels don't touch.
const SPACER = { id: "spacer", width: CARD.width, height: ZONE_PAD.top + ZONE_PAD.bottom };

// Sites first, so they sit on top of the public services in the users column.
const ORDER: Record<ConceptNode["kind"], number> = { static_site: 0, service: 1, worker: 1, database: 2, cache: 3, bucket: 4, queue: 5, third_party: 6 };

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

const elk = new ELK();

const OPTIONS: Record<string, string> = {
  "elk.algorithm": "layered",
  "elk.direction": "RIGHT",
  "elk.edgeRouting": "ORTHOGONAL",
  "elk.partitioning.activate": "true",
  // one layout for everything, so unlinked concepts still respect the zones
  "elk.separateConnectedComponents": "false",
  "elk.layered.spacing.nodeNodeBetweenLayers": "110",
  "elk.layered.spacing.edgeNodeBetweenLayers": "24",
  "elk.layered.spacing.edgeEdgeBetweenLayers": "14",
  "elk.spacing.nodeNode": "48",
  "elk.spacing.edgeNode": "20",
  "elk.spacing.edgeEdge": "14",
  "elk.spacing.edgeLabel": "4",
  "elk.edgeLabels.placement": "CENTER",
  "elk.layered.edgeLabels.sideSelection": "ALWAYS_UP",
  "elk.layered.nodePlacement.strategy": "NETWORK_SIMPLEX",
  "elk.layered.considerModelOrder.strategy": "NODES_AND_EDGES",
  "elk.layered.crossingMinimization.strategy": "LAYER_SWEEP",
  "elk.layered.crossingMinimization.forceNodeModelOrder": "true", // sites stay above public services
  "elk.padding": "[top=56,left=40,bottom=40,right=40]",
};

export async function layoutGraph(graph: Graph): Promise<LaidOut> {
  const byId = new Map(graph.nodes.map((n) => [n.id, n]));
  const relations = graph.relations.filter((r) => byId.has(r.source) && byId.has(r.target));
  const ordered = [...graph.nodes].sort((a, b) => ORDER[a.kind] - ORDER[b.kind] || a.id.localeCompare(b.id));
  // Calls inside the users column (site -> public API) are drawn by us, not ELK: it crashes on them.
  const inUsersColumn = (r: ConceptRelation) => zoneOf(byId.get(r.source)!, graph) === 0 && zoneOf(byId.get(r.target)!, graph) === 0;
  const routed = relations.filter((r) => !inUsersColumn(r));
  const root: ElkNode = {
    id: "root",
    layoutOptions: OPTIONS,
    children: ordered.map((n) => ({
      id: n.id,
      ...CARD,
      layoutOptions: {
        "elk.partitioning.partition": String(partitionOf(n, graph)),
        "elk.portConstraints": "FIXED_SIDE",
        // users reach is the first column; databases & third parties the last, whatever links them
        ...(zoneOf(n, graph) === 0 ? { "elk.layered.layering.layerConstraint": "FIRST" } : {}),
        ...(partitionOf(n, graph) === 2 ? { "elk.layered.layering.layerConstraint": "LAST" } : {}),
      },
      ports: [
        { id: `${n.id}>in`, layoutOptions: { "elk.port.side": "WEST" } },
        { id: `${n.id}>out`, layoutOptions: { "elk.port.side": "EAST" } },
      ],
    })),
    edges: routed.map((r, i) => {
      const text = edgeLabel(r);
      return { id: `e${i}`, sources: [`${r.source}>out`], targets: [`${r.target}>in`], labels: [{ text, ...labelSize(text) }] };
    }),
  };
  const zones = new Set(ordered.map((n) => zoneOf(n, graph)));
  if (zones.has(2) && zones.has(3)) {
    const firstThirdParty = root.children!.findIndex((c) => c.id.startsWith("third_party:"));
    root.children!.splice(firstThirdParty, 0, {
      ...SPACER,
      layoutOptions: { "elk.partitioning.partition": "2", "elk.layered.layering.layerConstraint": "LAST" },
    });
  }
  const out = await elk.layout(root);

  const nodes: Node<ConceptData | ZoneData>[] = (out.children ?? []).filter((c) => c.id !== SPACER.id).map((c) => ({
    id: c.id,
    type: "concept",
    position: { x: c.x ?? 0, y: c.y ?? 0 },
    style: { width: CARD.width, height: CARD.height },
    data: { concept: byId.get(c.id)! },
  }));

  const edge = (r: ConceptRelation, points: Point[], label?: LabelBox): Edge<RoutedData> => ({
    id: `${r.kind}:${r.source}->${r.target}`,
    source: r.source,
    target: r.target,
    type: "routed",
    data: { points, relation: r, label },
  });

  const edges = (out.edges ?? []).map((e: ElkExtendedEdge, i) => {
    const s = e.sections?.[0];
    const l = e.labels?.[0];
    return edge(
      routed[i],
      s ? [s.startPoint, ...(s.bendPoints ?? []), s.endPoint] : [],
      l ? { x: l.x ?? 0, y: l.y ?? 0, width: l.width ?? 0, height: l.height ?? 0, text: l.text ?? "" } : undefined,
    );
  });

  const pos = new Map(nodes.map((n) => [n.id, n.position]));
  const columnLeft = Math.min(...nodes.filter((n) => zoneOf(byId.get(n.id)!, graph) === 0).map((n) => n.position.x));
  relations.filter(inUsersColumn).forEach((r, k) => {
    const [from, to] = [pos.get(r.source)!, pos.get(r.target)!];
    edges.push(edge(r, ...columnRoute(r, from, to, nodes, columnLeft - 10 - 8 * k)));
  });

  return { nodes: [...zoneNodes(nodes, graph), ...nodes], edges };
}

/**
 * A call between two cards of the users column: a straight drop when nothing is in the
 * way, otherwise down the empty gutter on the column's left (no other link arrives there).
 */
function columnRoute(r: ConceptRelation, from: Point, to: Point, cards: Node[], gutter: number): [Point[], LabelBox] {
  const text = edgeLabel(r);
  const size = labelSize(text);
  const midX = from.x + CARD.width / 2;
  const [top, bottom] = from.y < to.y ? [from.y + CARD.height, to.y] : [to.y + CARD.height, from.y];
  const blocked = cards.some(
    (c) => c.id !== r.source && c.id !== r.target && c.position.x < midX && c.position.x + CARD.width > midX &&
      c.position.y < bottom && c.position.y + CARD.height > top,
  );
  if (!blocked && from.y < to.y) {
    const a = { x: midX, y: from.y + CARD.height };
    const b = { x: midX, y: to.y };
    return [[a, b], { x: midX + 6, y: (a.y + b.y) / 2 - size.height / 2, ...size, text }];
  }
  const [y1, y2] = [from.y + CARD.height / 2, to.y + CARD.height / 2];
  const points = [{ x: from.x, y: y1 }, { x: gutter, y: y1 }, { x: gutter, y: y2 }, { x: to.x, y: y2 }];
  return [points, { x: gutter - 6 - size.width, y: (y1 + y2) / 2 - size.height / 2, ...size, text }];
}

/** One background panel per zone, spanning its cards' columns and the full height. Data and
 *  third parties share a column, so they split it: data on top, third parties under. */
function zoneNodes(cards: Node<ConceptData | ZoneData>[], graph: Graph): Node<ZoneData>[] {
  if (cards.length === 0) return [];
  const zoneOfId = new Map(graph.nodes.map((n) => [n.id, zoneOf(n, graph)]));
  const top = Math.min(...cards.map((c) => c.position.y)) - ZONE_PAD.top;
  const bottom = Math.max(...cards.map((c) => c.position.y + CARD.height)) + ZONE_PAD.bottom;
  const out: Node<ZoneData>[] = [];
  ZONES.forEach((label, z) => {
    const inZone = cards.filter((c) => zoneOfId.get(c.id) === z);
    if (inZone.length === 0) return;
    const left = Math.min(...inZone.map((c) => c.position.x)) - ZONE_PAD.x;
    const right = Math.max(...inZone.map((c) => c.position.x + CARD.width)) + ZONE_PAD.x;
    const shared = cards.some((c) => zoneOfId.get(c.id) === (z === 2 ? 3 : 2));
    const y0 = z === 3 && shared ? Math.min(...inZone.map((c) => c.position.y)) - ZONE_PAD.top : top;
    const y1 = z === 2 && shared ? Math.max(...inZone.map((c) => c.position.y + CARD.height)) + ZONE_PAD.bottom : bottom;
    out.push({
      id: `zone:${z}`,
      type: "zone",
      position: { x: left, y: y0 },
      style: { width: right - left, height: y1 - y0 },
      data: { label, width: right - left, height: y1 - y0 },
      draggable: false,
      selectable: false,
      zIndex: -1,
    });
  });
  return out;
}
