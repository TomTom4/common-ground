export type ConceptNode = {
  id: string;
  kind: "service" | "database" | "static_site" | "third_party" | "cache" | "bucket" | "queue" | "worker" | "job" | "topic" | "gateway" | "domain" | "api_gateway";
  name: string;
  props: Record<string, unknown>;
  source_refs: { path: string; address: string }[];
};
export type ConceptRelation = { kind: "link" | "call" | "use" | "route" | "record"; source: string; target: string; props: Record<string, unknown> };
export type Graph = { level: number; nodes: ConceptNode[]; relations: ConceptRelation[] };
// kinds: the concepts this cloud supports (older servers leave it out: then everything is offered)
export type ProjectConfig = { repo: string; provider: string; region: string; placeholder_image: string; kinds?: string[] };
export type ApiError = { error: string; message: string };

export class ApiFailure extends Error {
  constructor(public readonly body: ApiError) {
    super(body.message);
  }
}

async function get<T>(url: string): Promise<T> {
  const r = await fetch(url);
  const body = await r.json();
  if (!r.ok) throw new ApiFailure(body as ApiError);
  return body as T;
}

export const fetchConfig = () => get<ProjectConfig>("/api/config");
export const fetchGraph = (level: number) => get<Graph>(`/api/graph?level=${level}`);

export type Edit =
  | { op: "add_service"; name: string; framework: string; exposure: string; min_instances: number; max_instances: number; image?: string }
  | { op: "add_database"; name: string; engine: string; size: string }
  // link/unlink take concept names ("orders"), the others take node ids ("service:orders")
  | { op: "link"; service: string; database: string; access: string }
  | { op: "unlink"; service: string; database: string }
  | { op: "set_stack"; node_id: string; props: Record<string, unknown> }
  | { op: "remove"; node_id: string }
  | { op: "add_static_site"; name: string; framework: string }
  // call/uncall take node ids; use/drop take names, like link
  | { op: "call"; source: string; target: string }
  | { op: "uncall"; source: string; target: string }
  | { op: "use_third_party"; service: string; third_party: string }
  | { op: "drop_third_party"; service: string; third_party: string }
  | { op: "add_cache"; name: string; size: string }
  | { op: "link_cache"; service: string; cache: string }
  | { op: "unlink_cache"; service: string; cache: string }
  | { op: "add_bucket"; name: string }
  | { op: "link_bucket"; service: string; bucket: string; access: string }
  | { op: "unlink_bucket"; service: string; bucket: string }
  | { op: "add_queue"; name: string }
  | { op: "add_worker"; name: string; instances: number; image?: string }
  | { op: "add_job"; name: string; schedule: string; image?: string }
  | { op: "link_queue"; service: string; queue: string; mode: string }
  | { op: "unlink_queue"; service: string; queue: string }
  | { op: "add_topic"; name: string }
  | { op: "link_topic"; service: string; topic: string; mode: string }
  | { op: "unlink_topic"; service: string; topic: string; mode?: string }
  | { op: "add_gateway"; name: string; cdn: boolean }
  | { op: "route"; gateway: string; target: string; path: string }
  | { op: "unroute"; gateway: string; target: string }
  | { op: "add_domain"; name: string; dns_name: string }
  | { op: "point_domain"; domain: string; gateway: string; subdomain: string }
  | { op: "unpoint_domain"; domain: string; gateway: string }
  | { op: "add_api_gateway"; name: string; keys: boolean; quota: number };
export type EditResult = { created: string[]; changed: string[]; deleted: string[]; notes: string[] };

export async function postEdit(edit: Edit): Promise<EditResult> {
  const r = await fetch("/api/edits", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(edit),
  });
  const body = await r.json();
  if (!r.ok) throw new ApiFailure(body as ApiError);
  return body as EditResult;
}

export type AgentRequest = {
  id: string;
  text: string;
  node_id: string | null;
  status: "waiting" | "working" | "answered";
  replies: string[];
};
export type RequestBoard = { requests: AgentRequest[]; agents_listening: number };

export const fetchRequests = () => get<RequestBoard>("/api/requests");

export async function postRequest(text: string, node_id: string | null): Promise<{ id: string }> {
  const r = await fetch("/api/requests", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, node_id }),
  });
  const body = await r.json();
  if (!r.ok) throw new ApiFailure(body as ApiError);
  return body;
}
