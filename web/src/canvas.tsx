import { BaseEdge, EdgeLabelRenderer, Handle, MarkerType, Position, type EdgeProps, type Edge, type Node, type NodeProps } from "@xyflow/react";
import { Globe, Lock, Monitor } from "lucide-react";
import type { ConceptNode } from "@/api";
import type { ConceptData, Point, RoutedData, ZoneData } from "@/layout";
import { cn } from "@/lib/utils";

const LABELS: Record<string, string> = {
  fastapi: "FastAPI",
  django: "Django",
  unknown: "?",
  postgres: "Postgres",
  mysql: "MySQL",
  mongodb: "MongoDB",
  redis: "Redis",
  vanilla: "Vanilla",
  react: "React",
  vue: "Vue",
  svelte: "Svelte",
  angular: "Angular",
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
    case "cache":
      return `${label(c.props.engine)} · ${c.props.size}`;
    case "bucket":
      return "Bucket · private";
    case "queue":
      return "Queue";
    case "topic":
      return "Topic · fan-out";
    case "gateway":
      return `Gateway · CDN ${c.props.cdn ? "on" : "off"}`;
    case "domain":
      return `Domain · ${c.props.dns_name}`;
    case "api_gateway":
      return ["API gateway", c.props.keys ? "keys" : "open", ...(Number(c.props.quota) > 0 ? [`${c.props.quota}/min`] : [])].join(" · ");
    case "worker":
      return `Worker · ${c.props.instances} instance${c.props.instances === 1 ? "" : "s"}`;
    case "job":
      return `Job · ${describeSchedule(String(c.props.schedule ?? ""))}`;
  }
}

const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const hhmm = (h: string, m: string) => `${h.padStart(2, "0")}:${m.padStart(2, "0")}`;

/** A cron (UTC) in words, for the common ones; the cron itself otherwise. */
export function describeSchedule(cron: string): string {
  if (cron === "") return "on demand";
  if (cron === "0 * * * *") return "hourly";
  let m = cron.match(/^(\d+) (\d+) \* \* \*$/);
  if (m) return `daily ${hhmm(m[2], m[1])} UTC`;
  m = cron.match(/^(\d+) (\d+) \* \* ([0-6])$/);
  if (m) return `${DAYS[Number(m[3])]} ${hhmm(m[2], m[1])} UTC`;
  return `cron ${cron}`;
}

// The real product behind a card, from the Terraform resource it is read from.
const PRODUCTS: Record<string, string> = {
  google_cloud_run_v2_service: "Cloud Run",
  google_cloud_run_v2_worker_pool: "Cloud Run worker pool",
  google_cloud_run_v2_job: "Cloud Run job",
  aws_ecs_task_definition: "ECS task",
  google_sql_database_instance: "Cloud SQL",
  google_redis_instance: "Memorystore",
  google_storage_bucket: "Cloud Storage",
  google_secret_manager_secret: "key in Secret Manager",
  aws_ecs_service: "ECS",
  aws_db_instance: "RDS",
  aws_elasticache_cluster: "ElastiCache",
  aws_s3_bucket: "S3",
  google_pubsub_topic: "Pub/Sub",
  aws_sqs_queue: "SQS",
  aws_sns_topic: "SNS",
  google_compute_global_address: "HTTPS load balancer",
  google_dns_managed_zone: "Cloud DNS",
  google_api_gateway_api: "API Gateway",
  aws_secretsmanager_secret: "key in Secrets Manager",
  mongodbatlas_advanced_cluster: "Atlas",
};

export function product(c: ConceptNode): string {
  const type = c.source_refs[0]?.address.split(".")[0] ?? "";
  const name = PRODUCTS[type];
  if (!name) return "";
  return c.kind === "static_site" ? `${name} website` : name;
}

const KIND_STYLE: Record<ConceptNode["kind"], { card: string; dot: string }> = {
  service: { card: "rounded-[var(--radius)] border-service/60", dot: "bg-service" },
  database: { card: "rounded-full border-database/60 px-5", dot: "bg-database" },
  static_site: { card: "rounded-md border-site/70", dot: "bg-site" },
  third_party: { card: "rounded-md border-dashed border-ext", dot: "bg-ext" },
  cache: { card: "rounded-md border-cache/60", dot: "bg-cache" },
  bucket: { card: "rounded-md border-bucket/60", dot: "bg-bucket" },
  queue: { card: "rounded-md border-queue/60", dot: "bg-queue" },
  topic: { card: "rounded-md border-double border-[3px] border-topic/60", dot: "bg-topic" },
  gateway: { card: "rounded-[var(--radius)] border-2 border-gateway/70", dot: "bg-gateway" },
  domain: { card: "rounded-md border-domain/70", dot: "bg-domain" },
  api_gateway: { card: "rounded-[var(--radius)] border-2 border-dashed border-api/70", dot: "bg-api" },
  worker: { card: "rounded-[var(--radius)] border-dashed border-service/60", dot: "bg-service" },
  job: { card: "rounded-[var(--radius)] border-dotted border-service/70", dot: "bg-service" },
};

export const dotClass = (kind: ConceptNode["kind"]) => KIND_STYLE[kind].dot;

// Links go left to right: out of a card's right side, into the next card's left side.
const handle = "!size-2.5 !border-2 !border-card";
const canCall = (k: ConceptNode["kind"]) =>
  k === "service" || k === "worker" || k === "job" || k === "static_site" || k === "gateway" || k === "domain" || k === "api_gateway";
// nothing reaches a worker or a job (no URL), nor a domain; a static site is reached through a gateway
const canBeTarget = (k: ConceptNode["kind"]) => k !== "worker" && k !== "job" && k !== "domain" && k !== "api_gateway";

export function ConceptCard({ data }: NodeProps<Node<ConceptData>>) {
  const c = data.concept;
  const style = KIND_STYLE[c.kind];
  return (
    <div
      role="button"
      tabIndex={0}
      aria-pressed={data.selected}
      onClick={() => data.onSelect?.(c.id)}
      onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && data.onSelect?.(c.id)}
      className={cn(
        "nopan flex h-full w-full cursor-pointer flex-col justify-center border bg-card px-3 shadow-sm hover:shadow-md",
        style.card,
        data.selected && "ring-2 ring-ring ring-offset-2 ring-offset-background",
      )}
      title={c.source_refs.map((r) => `${r.path} · ${r.address}`).join("\n")}
    >
      {c.kind === "topic" ? (
        // drop on the left to publish, on the right to subscribe
        <Handle type="target" id="publish" position={Position.Left} className={cn(handle, style.dot.replace("bg-", "!bg-"))} title="Drop here to publish" />
      ) : (
        canBeTarget(c.kind) && <Handle type="target" position={Position.Left} className={cn(handle, style.dot.replace("bg-", "!bg-"))} />
      )}
      <div className="flex items-center gap-2">
        <span className={cn("size-2 shrink-0 rounded-full", style.dot)} />
        <span className="truncate font-semibold">{c.name}</span>
        <span className="ml-auto flex shrink-0 items-center gap-1">
        {c.kind === "service" && data.placeholderImage && c.props.image === data.placeholderImage && (
          <span className="shrink-0 rounded-full bg-site/15 px-2 py-0.5 text-[10px] font-medium text-foreground" title="Runs the cloud's sample image: set your own in the panel">
            sample image
          </span>
        )}
        {(c.kind === "static_site" || (c.kind === "service" && c.props.exposure === "public")) && (
          <span className="flex shrink-0 items-center gap-1 rounded-full bg-site/15 px-2 py-0.5 text-[10px] font-medium text-foreground" title="Anyone on the internet can reach it">
            <Globe className="size-3" />
            public
          </span>
        )}
        {c.props.ui === "ssr" && (
          <span className="flex shrink-0 items-center gap-1 rounded-full bg-service/10 px-2 py-0.5 text-[10px] font-medium text-service" title="Renders HTML itself (server-side or hybrid)">
            <Monitor className="size-3" />
            serves UI
          </span>
        )}
        </span>
      </div>
      <div className="mt-0.5 truncate text-xs text-muted-foreground">{subtitle(c)}</div>
      <div className="truncate text-[11px] font-medium text-muted-foreground/70">{product(c)}</div>
      {c.kind === "topic" && (
        <Handle type="target" id="subscribe" position={Position.Right} className={cn(handle, style.dot.replace("bg-", "!bg-"))} title="Drop here to subscribe" />
      )}
      {canCall(c.kind) && (
        <Handle type="source" position={Position.Right} className={cn(handle, style.dot.replace("bg-", "!bg-"))} title="Drag to an app or a database to connect" />
      )}
    </div>
  );
}

export function ZoneCard({ data }: NodeProps<Node<ZoneData>>) {
  return (
    <div className="pointer-events-none h-full w-full rounded-2xl border-2 border-dashed border-muted-foreground/25 bg-background/80">
      <div className="px-4 pt-3 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">{data.label}</div>
    </div>
  );
}

/** Orthogonal path through ELK's points, with small rounded corners. */
export function roundedPath(points: Point[], radius = 6): string {
  if (points.length === 0) return "";
  let d = `M ${points[0].x} ${points[0].y}`;
  for (let i = 1; i < points.length - 1; i++) {
    const [p, c, n] = [points[i - 1], points[i], points[i + 1]];
    const r = Math.min(radius, Math.hypot(c.x - p.x, c.y - p.y) / 2, Math.hypot(n.x - c.x, n.y - c.y) / 2);
    const before = { x: c.x - Math.sign(c.x - p.x) * r, y: c.y - Math.sign(c.y - p.y) * r };
    const after = { x: c.x + Math.sign(n.x - c.x) * r, y: c.y + Math.sign(n.y - c.y) * r };
    d += ` L ${before.x} ${before.y} Q ${c.x} ${c.y} ${after.x} ${after.y}`;
  }
  const last = points[points.length - 1];
  return `${d} L ${last.x} ${last.y}`;
}

export function RoutedEdge({ id, data, markerEnd, selected }: EdgeProps<Edge<RoutedData>>) {
  if (!data) return null;
  const l = data.label;
  const dashed = data.relation.kind === "use";
  return (
    <>
      <BaseEdge
        id={id}
        path={roundedPath(data.points)}
        markerEnd={markerEnd}
        style={{
          stroke: selected ? "var(--ring)" : "var(--muted-foreground)",
          strokeWidth: selected ? 2 : 1.25,
          strokeDasharray: dashed ? "5 4" : undefined,
        }}
      />
      {l && (
        <EdgeLabelRenderer>
          <div
            className="edge-label nodrag nopan pointer-events-none absolute flex items-center justify-center gap-1 whitespace-nowrap rounded bg-background px-1 font-mono text-[10px] leading-none text-muted-foreground"
            style={{ left: l.x, top: l.y, width: l.width, height: l.height }}
          >
            {l.text.startsWith("🔒 ") ? (
              <>
                <Lock className="size-2.5" aria-label="from the vault" />
                {l.text.slice(3)}
              </>
            ) : (
              l.text
            )}
          </div>
        </EdgeLabelRenderer>
      )}
    </>
  );
}

export const nodeTypes = { concept: ConceptCard, zone: ZoneCard };
export const edgeTypes = { routed: RoutedEdge };
export const defaultEdgeOptions = { markerEnd: { type: MarkerType.ArrowClosed, width: 14, height: 14, color: "var(--muted-foreground)" } };
