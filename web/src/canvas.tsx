import { Handle, Position, type Edge, type Node, type NodeProps } from "@xyflow/react";
import type { ConceptNode, Graph } from "@/api";
import { cn } from "@/lib/utils";

const LABELS: Record<string, string> = {
  fastapi: "FastAPI",
  django: "Django",
  unknown: "?",
  postgres: "Postgres",
  mysql: "MySQL",
};
const label = (v: unknown) => LABELS[String(v)] ?? String(v);

export function subtitle(c: ConceptNode): string {
  return c.kind === "service"
    ? `${label(c.props.framework)} · ${c.props.exposure}`
    : `${label(c.props.engine)} · ${c.props.size}`;
}

type Data = { concept: ConceptNode };

export function ConceptCard({ data }: NodeProps<Node<Data>>) {
  const c = data.concept;
  const isDb = c.kind === "database";
  return (
    <div
      className={cn(
        "min-w-40 border bg-card px-3 py-2 shadow-sm",
        isDb ? "rounded-full border-database/60 px-5" : "rounded-[var(--radius)] border-service/60",
      )}
      title={c.source_refs.map((r) => `${r.path} · ${r.address}`).join("\n")}
    >
      <Handle type="target" position={Position.Top} className="!opacity-0" />
      <div className="flex items-center gap-2">
        <span className={cn("size-2 rounded-full", isDb ? "bg-database" : "bg-service")} />
        <span className="font-semibold">{c.name}</span>
      </div>
      <div className="mt-0.5 text-xs text-muted-foreground">{subtitle(c)}</div>
      <Handle type="source" position={Position.Bottom} className="!opacity-0" />
    </div>
  );
}

export const nodeTypes = { concept: ConceptCard };

/** Services on top, databases below: links read top-down. */
export function layout(graph: Graph): { nodes: Node<Data>[]; edges: Edge[] } {
  const rows = { service: 0, database: 1 } as const;
  const counters = { service: 0, database: 0 };
  const nodes = graph.nodes.map((concept) => ({
    id: concept.id,
    type: "concept",
    position: { x: counters[concept.kind]++ * 240, y: rows[concept.kind] * 200 },
    data: { concept },
  }));
  const edges = graph.relations.map((r) => ({
    id: `${r.source}->${r.target}`,
    source: r.source,
    target: r.target,
    label: String(r.props.access ?? ""),
    style: { stroke: "var(--muted-foreground)" },
    labelStyle: { fill: "var(--muted-foreground)", fontSize: 11 },
    labelBgStyle: { fill: "var(--background)" },
  }));
  return { nodes, edges };
}
