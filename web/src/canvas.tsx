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
export const label = (v: unknown) => LABELS[String(v)] ?? String(v);

export function subtitle(c: ConceptNode): string {
  switch (c.kind) {
    case "service":
      return `${label(c.props.framework)} · ${c.props.exposure}`;
    case "database":
      return `${label(c.props.engine)} · ${c.props.size}`;
    case "static_site":
      return `Static site · ${label(c.props.framework)}`;
    case "third_party":
      return "Third party · not managed";
  }
}

type Data = { concept: ConceptNode; selected?: boolean; onSelect?: (id: string) => void };

// Links go from a service (bottom handle) to a database (top handle).
const handle = "!size-2.5 !border-2 !border-card";

export function ConceptCard({ data }: NodeProps<Node<Data>>) {
  const c = data.concept;
  const isDb = c.kind === "database";
  return (
    <div
      role="button"
      tabIndex={0}
      aria-pressed={data.selected}
      onClick={() => data.onSelect?.(c.id)}
      onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && data.onSelect?.(c.id)}
      className={cn(
        "nopan min-w-40 cursor-pointer border bg-card px-3 py-2 shadow-sm hover:shadow-md",
        isDb ? "rounded-full border-database/60 px-5" : "rounded-[var(--radius)] border-service/60",
        data.selected && "ring-2 ring-ring ring-offset-2 ring-offset-background",
      )}
      title={c.source_refs.map((r) => `${r.path} · ${r.address}`).join("\n")}
    >
      {c.kind !== "static_site" && <Handle type="target" position={Position.Top} className={cn(handle, isDb ? "!bg-database" : "!bg-service")} />}
      <div className="flex items-center gap-2">
        <span className={cn("size-2 rounded-full", isDb ? "bg-database" : "bg-service")} />
        <span className="font-semibold">{c.name}</span>
      </div>
      <div className="mt-0.5 text-xs text-muted-foreground">{subtitle(c)}</div>
      {(c.kind === "service" || c.kind === "static_site") && <Handle type="source" position={Position.Bottom} className={cn(handle, "!bg-service")} title="Drag to a database to link" />}
    </div>
  );
}

export const nodeTypes = { concept: ConceptCard };

/** Services on top, databases below: links read top-down. */
export function layout(
  graph: Graph,
  selected: string | null = null,
  onSelect?: (id: string) => void,
): { nodes: Node<Data>[]; edges: Edge[] } {
  // Stopgap until the left-to-right layout: one row per kind.
  const rows = { static_site: 0, service: 1, database: 2, third_party: 3 } as const;
  const counters = { static_site: 0, service: 0, database: 0, third_party: 0 };
  const nodes = graph.nodes.map((concept) => ({
    id: concept.id,
    type: "concept",
    position: { x: counters[concept.kind]++ * 240, y: rows[concept.kind] * 200 },
    data: { concept, selected: concept.id === selected, onSelect },
  }));
  const edges = graph.relations.map((r) => ({
    id: `${r.source}->${r.target}`,
    source: r.source,
    target: r.target,
    label: String(r.props.access ?? (r.props.env as string[] | undefined)?.join(", ") ?? ""),
    interactionWidth: 16,
    style: { stroke: "var(--muted-foreground)" },
    labelStyle: { fill: "var(--muted-foreground)", fontSize: 11 },
    labelBgStyle: { fill: "var(--background)" },
  }));
  return { nodes, edges };
}
