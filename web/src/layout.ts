/**
 * Left-to-right layout: users reach -> apps (in call order) -> data & third parties.
 *
 * ELK's layered algorithm places the cards (one partition per zone) and routes
 * every link orthogonally through the gaps, so no link runs over or under a card.
 * The canvas draws exactly the points ELK returns.
 */
import ELK, { type ElkExtendedEdge, type ElkNode } from "elkjs/lib/elk.bundled.js";
import type { Edge, Node } from "@xyflow/react";
import type { ConceptNode, ConceptRelation, Graph } from "@/api";

export const CARD = { width: 200, height: 64 };
export const ZONES = ["Users reach", "Apps", "Data & third parties"] as const;
const ZONE_PAD = { x: 24, top: 44, bottom: 24 };

export type Point = { x: number; y: number };
export type LabelBox = { x: number; y: number; width: number; height: number; text: string };
export type ConceptData = { concept: ConceptNode; selected?: boolean; onSelect?: (id: string) => void };
export type ZoneData = { label: string; width: number; height: number };
export type RoutedData = { points: Point[]; label?: LabelBox; relation: ConceptRelation };
export type LaidOut = { nodes: Node<ConceptData | ZoneData>[]; edges: Edge<RoutedData>[] };

/** Users reach = what renders UI for a person: static sites, and public services that serve HTML.
 *  Every other service is an app, public APIs included (browsers reach them through a UI). */
export function zoneOf(c: ConceptNode): number {
  if (c.kind === "static_site") return 0;
  if (c.kind === "service") return c.props.exposure === "public" && c.props.ui === "ssr" ? 0 : 1;
  return 2;
}

const prefix = (id: string) => id.split(":")[1].toUpperCase().replaceAll("-", "_");

/** What the link is made of in the code: the env var(s) carrying it. */
export function edgeLabel(r: ConceptRelation): string {
  if (r.kind === "link") return `${prefix(r.target)}_DB_* · ${r.props.access}`;
  const env = ((r.props.env as string[]) ?? []).join(", ");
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
  "elk.padding": "[top=56,left=40,bottom=40,right=40]",
};

export async function layoutGraph(graph: Graph): Promise<LaidOut> {
  const byId = new Map(graph.nodes.map((n) => [n.id, n]));
  const relations = graph.relations.filter((r) => byId.has(r.source) && byId.has(r.target));
  const root: ElkNode = {
    id: "root",
    layoutOptions: OPTIONS,
    children: graph.nodes.map((n) => ({
      id: n.id,
      ...CARD,
      layoutOptions: {
        "elk.partitioning.partition": String(zoneOf(n)),
        "elk.portConstraints": "FIXED_SIDE",
        // data & third parties form one final column, whatever links them
        ...(zoneOf(n) === 2 ? { "elk.layered.layering.layerConstraint": "LAST" } : {}),
      },
      ports: [
        { id: `${n.id}>in`, layoutOptions: { "elk.port.side": "WEST" } },
        { id: `${n.id}>out`, layoutOptions: { "elk.port.side": "EAST" } },
      ],
    })),
    edges: relations.map((r, i) => {
      const text = edgeLabel(r);
      return {
        id: `e${i}`,
        sources: [`${r.source}>out`],
        targets: [`${r.target}>in`],
        labels: [{ text, ...labelSize(text) }],
      };
    }),
  };
  const out = await elk.layout(root);

  const nodes: Node<ConceptData | ZoneData>[] = (out.children ?? []).map((c) => ({
    id: c.id,
    type: "concept",
    position: { x: c.x ?? 0, y: c.y ?? 0 },
    style: { width: CARD.width, height: CARD.height },
    data: { concept: byId.get(c.id)! },
  }));

  const edges: Edge<RoutedData>[] = (out.edges ?? []).map((e: ElkExtendedEdge, i) => {
    const r = relations[i];
    const s = e.sections?.[0];
    const points = s ? [s.startPoint, ...(s.bendPoints ?? []), s.endPoint] : [];
    const l = e.labels?.[0];
    return {
      id: `${r.kind}:${r.source}->${r.target}`,
      source: r.source,
      target: r.target,
      type: "routed",
      data: {
        points,
        relation: r,
        label: l ? { x: l.x ?? 0, y: l.y ?? 0, width: l.width ?? 0, height: l.height ?? 0, text: l.text ?? "" } : undefined,
      },
    };
  });

  return { nodes: [...zoneNodes(nodes, graph), ...nodes], edges };
}

/** One background panel per zone, spanning its cards' columns and the full height. */
function zoneNodes(cards: Node<ConceptData | ZoneData>[], graph: Graph): Node<ZoneData>[] {
  if (cards.length === 0) return [];
  const zoneOfId = new Map(graph.nodes.map((n) => [n.id, zoneOf(n)]));
  const top = Math.min(...cards.map((c) => c.position.y)) - ZONE_PAD.top;
  const bottom = Math.max(...cards.map((c) => c.position.y + CARD.height)) + ZONE_PAD.bottom;
  const out: Node<ZoneData>[] = [];
  ZONES.forEach((label, z) => {
    const inZone = cards.filter((c) => zoneOfId.get(c.id) === z);
    if (inZone.length === 0) return;
    const left = Math.min(...inZone.map((c) => c.position.x)) - ZONE_PAD.x;
    const right = Math.max(...inZone.map((c) => c.position.x + CARD.width)) + ZONE_PAD.x;
    out.push({
      id: `zone:${z}`,
      type: "zone",
      position: { x: left, y: top },
      style: { width: right - left, height: bottom - top },
      data: { label, width: right - left, height: bottom - top },
      draggable: false,
      selectable: false,
      zIndex: -1,
    });
  });
  return out;
}
