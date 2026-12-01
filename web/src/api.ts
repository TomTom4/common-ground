export type ConceptNode = {
  id: string;
  kind: "service" | "database";
  name: string;
  props: Record<string, unknown>;
  source_refs: { path: string; address: string }[];
};
export type ConceptRelation = { kind: "link"; source: string; target: string; props: Record<string, unknown> };
export type Graph = { level: number; nodes: ConceptNode[]; relations: ConceptRelation[] };
export type ProjectConfig = { repo: string; provider: string; region: string };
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
