import { useCallback, useEffect, useMemo, useState } from "react";
import { Background, BackgroundVariant, Controls, ReactFlow, type Connection } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { AlertTriangle, Moon, Plus, Sun, X } from "lucide-react";
import { ApiFailure, fetchConfig, fetchGraph, fetchRequests, type ApiError, type Graph, type ProjectConfig, type RequestBoard } from "@/api";
import { AgentButton, AgentDrawer } from "@/agent";
import { defaultEdgeOptions, edgeTypes, nodeTypes } from "@/canvas";
import { layoutGraph, type LaidOut } from "@/layout";
import { AddDialog, ConceptPanel, useEdit } from "@/editor";
import { useGraphEvents } from "@/events";
import { useTheme } from "@/theme";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";

const LEVEL_NAMES: Record<number, string> = { 1: "Infra", 2: "Application", 3: "Core concepts", 4: "Object" };

export default function App() {
  const { theme, toggle } = useTheme();
  const [config, setConfig] = useState<ProjectConfig | null>(null);
  const [graph, setGraph] = useState<Graph | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [agentOpen, setAgentOpen] = useState(false);
  const [board, setBoard] = useState<RequestBoard>({ requests: [], agents_listening: 0 });
  const loadBoard = useCallback(() => {
    fetchRequests().then(setBoard).catch(() => {});
  }, []);
  const level = 1;

  const loadGraph = useCallback(() => {
    fetchGraph(level)
      .then((g) => {
        setGraph(g);
        setError(null);
      })
      .catch((e) => setError(e instanceof ApiFailure ? e.body : { error: "NETWORK", message: String(e) }));
  }, [level]);

  useEffect(() => {
    fetchConfig().then(setConfig);
    loadGraph();
    loadBoard();
  }, [loadGraph, loadBoard]);

  useGraphEvents(loadGraph, loadBoard);

  const canvasEdit = useEdit(loadGraph);
  const [laid, setLaid] = useState<LaidOut>({ nodes: [], edges: [] });
  useEffect(() => {
    if (!graph) return;
    let current = true;
    layoutGraph(graph).then((l) => current && setLaid(l));
    return () => {
      current = false;
    };
  }, [graph]);
  const nodes = useMemo(
    () =>
      laid.nodes.map((n) =>
        n.type === "concept"
          ? { ...n, data: { ...n.data, selected: n.id === selected, onSelect: setSelected, placeholderImage: config?.placeholder_image } }
          : n,
      ),
    [laid, selected, config],
  );
  const edges = useMemo(() => laid.edges.map((e) => ({ ...e, selected: e.source === selected })), [laid, selected]);
  const concept = graph?.nodes.find((n) => n.id === selected) ?? null;
  const nodeOf = (id: string | null) => graph?.nodes.find((n) => n.id === id);
  const kindOf = (id: string | null) => nodeOf(id)?.kind;
  // service -> database: a DB link; service or static site -> another service: a call
  const connectionKind = (c: Connection | { source: string | null; target: string | null }) => {
    const [k, t] = [kindOf(c.source), kindOf(c.target)];
    const s = k === "worker" || k === "job" ? "service" : k; // workers and jobs connect like a service, but have no URL to be called
    if (s === "service" && t === "database") return "link";
    if (s === "service" && t === "cache") return "cache";
    if (s === "service" && t === "bucket") return "bucket";
    if (s === "service" && t === "queue") return "queue";
    if (s === "service" && t === "topic") return "topic";
    if ((s === "service" || s === "static_site") && t === "service" && c.source !== c.target) return "call";
    if (k === "gateway" && (t === "service" || t === "static_site")) return "route";
    if (k === "api_gateway" && t === "service") return "route";
    if (k === "domain" && t === "gateway") return "record";
    return null;
  };
  const canLink = (c: Connection | { source: string | null; target: string | null }) => connectionKind(c) !== null;
  const connect = (c: Connection) => {
    const kind = connectionKind(c);
    if (kind === "link") canvasEdit.run({ op: "link", service: nodeOf(c.source)!.name, database: nodeOf(c.target)!.name, access: "rw" });
    if (kind === "call") canvasEdit.run({ op: "call", source: c.source, target: c.target });
    if (kind === "cache") canvasEdit.run({ op: "link_cache", service: nodeOf(c.source)!.name, cache: nodeOf(c.target)!.name });
    // a worker usually consumes its queue; a service usually feeds it
    const mode = kindOf(c.source) === "worker" ? "receive" : "send";
    if (kind === "queue") canvasEdit.run({ op: "link_queue", service: nodeOf(c.source)!.name, queue: nodeOf(c.target)!.name, mode });
    if (kind === "topic") // the topic's left drop point publishes, its right one subscribes
      canvasEdit.run({ op: "link_topic", service: nodeOf(c.source)!.name, topic: nodeOf(c.target)!.name, mode: c.targetHandle === "subscribe" ? "subscribe" : "publish" });
    if (kind === "route") {
      // the first route takes every path; the next ones get a path named after their target
      const routed = graph!.relations.some((r) => r.kind === "route" && r.source === c.source);
      const target = nodeOf(c.target)!;
      // an API gateway has no catch-all: every route gets a path
      const first = !routed && kindOf(c.source) === "gateway";
      canvasEdit.run({ op: "route", gateway: nodeOf(c.source)!.name, target: target.id, path: first ? "/" : `/${target.name}` });
    }
    if (kind === "record") {
      // the domain itself first, then a name after the gateway
      const pointed = graph!.relations.some((r) => r.kind === "record" && r.source === c.source);
      canvasEdit.run({ op: "point_domain", domain: nodeOf(c.source)!.name, gateway: nodeOf(c.target)!.name, subdomain: pointed ? nodeOf(c.target)!.name : "" });
    }
    if (kind === "bucket") canvasEdit.run({ op: "link_bucket", service: nodeOf(c.source)!.name, bucket: nodeOf(c.target)!.name, access: "rw" });
  };
  const closeAdd = useCallback(() => setAdding(false), []);
  const shownError = error ?? canvasEdit.error;

  const next = theme === "dark" ? "light" : "dark";

  return (
    <div className="flex h-screen flex-col bg-background text-foreground">
      <header className="flex h-12 items-center gap-3 border-b border-border bg-card px-4">
        <span className="font-semibold">{config?.repo ?? "…"}</span>
        <span className="text-sm text-muted-foreground">›</span>
        <span className="text-sm text-muted-foreground">{`Level ${level} · ${LEVEL_NAMES[level]}`}</span>
        <div className="ml-auto flex items-center gap-2">
          <AgentButton listening={board.agents_listening > 0} onClick={() => setAgentOpen((o) => !o)} />
          <Button size="sm" onClick={() => setAdding(true)}>
            <Plus />
            Add
          </Button>
          {config && (
            <Badge>
              <span className="size-2 rounded-full bg-primary" />
              {`${config.provider} · ${config.region}`}
            </Badge>
          )}
          <Button variant="ghost" size="icon" aria-label={`Switch to ${next} theme`} onClick={toggle}>
            {theme === "dark" ? <Sun /> : <Moon />}
          </Button>
        </div>
      </header>

      <main className="relative flex-1">
        <ReactFlow
          key={laid.nodes.length}
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          edgeTypes={edgeTypes}
          defaultEdgeOptions={defaultEdgeOptions}
          nodesConnectable
          nodesDraggable={false}
          isValidConnection={canLink}
          onConnect={connect}
          onEdgeClick={(_, e) => setSelected(e.source)}
          onNodeClick={(_, n) => n.type === "zone" && setSelected(null)}
          onPaneClick={() => setSelected(null)}
          fitView fitViewOptions={{ maxZoom: 1, padding: 0.3 }} proOptions={{ hideAttribution: true }}>
          <Background variant={BackgroundVariant.Lines} gap={20} color="var(--grid)" />
          <Controls showInteractive={false} />
        </ReactFlow>

        {shownError && (
          <div role="alert" className="absolute left-1/2 top-4 z-10 flex -translate-x-1/2 items-start gap-3 rounded-[var(--radius)] border border-border bg-card px-4 py-3 shadow-sm">
            <AlertTriangle className="mt-0.5 size-4 text-primary" />
            <div className="text-sm">
              <div className="font-mono font-semibold">{shownError.error}</div>
              <div className="text-muted-foreground">{shownError.message}</div>
            </div>
            {!error && (
              <Button variant="ghost" size="icon" className="-mr-2 -mt-1" aria-label="Dismiss" onClick={canvasEdit.clearError}>
                <X />
              </Button>
            )}
          </div>
        )}

        {agentOpen && (
          <AgentDrawer board={board} about={concept} onClose={() => setAgentOpen(false)} onSent={loadBoard} />
        )}

        {concept && graph && (
          <ConceptPanel
            key={`${concept.id}:${JSON.stringify(concept.props)}`}
            concept={concept}
            graph={graph}
            placeholderImage={config?.placeholder_image}
            onClose={() => setSelected(null)}
            onDone={loadGraph}
          />
        )}

        {graph && graph.nodes.length === 0 && (
          <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
            <div className="pointer-events-auto flex flex-col items-center gap-4 rounded-2xl border-2 border-dashed border-border bg-card/80 px-10 py-8 backdrop-blur">
              <p className="text-sm text-muted-foreground">Nothing here yet</p>
              <Button onClick={() => setAdding(true)}>
                <Plus />
                Add a service or a database
              </Button>
            </div>
          </div>
        )}
      </main>

      {adding && <AddDialog onClose={closeAdd} onDone={loadGraph} kinds={config?.kinds} />}

      <footer className="flex h-8 items-center gap-4 border-t border-border bg-card px-4 text-xs text-muted-foreground">
        <span className="flex items-center gap-1.5"><span className="size-2 rounded-full bg-service" />service</span>
        <span className="flex items-center gap-1.5"><span className="size-2 rounded-full bg-database" />database</span>
        <span className="flex items-center gap-1.5"><span className="size-2 rounded-full bg-cache" />cache</span>
        <span className="flex items-center gap-1.5"><span className="size-2 rounded-full bg-bucket" />bucket</span>
        <span className="flex items-center gap-1.5"><span className="size-2 rounded-full bg-queue" />queue</span>
        <span className="flex items-center gap-1.5"><span className="size-2 rounded-full bg-topic" />topic</span>
        {(!config?.kinds || config.kinds.includes("gateway")) && (
          <>
            <span className="flex items-center gap-1.5"><span className="size-2 rounded-full bg-gateway" />gateway</span>
            <span className="flex items-center gap-1.5"><span className="size-2 rounded-full bg-domain" />domain</span>
            <span className="flex items-center gap-1.5"><span className="size-2 rounded-full bg-api" />API gateway</span>
          </>
        )}
        <span className="flex items-center gap-1.5"><span className="size-2 rounded-full border border-dashed border-service" />worker</span>
        <span className="flex items-center gap-1.5"><span className="size-2 rounded-full border border-dotted border-service" />job</span>
        <span className="flex items-center gap-1.5"><span className="size-2 rounded-full bg-site" />static site</span>
        <span className="flex items-center gap-1.5"><span className="size-2 rounded-full bg-ext" />third party</span>
        <span className="ml-auto">Click to edit · drag from an app to what it calls or uses to connect</span>
      </footer>
    </div>
  );
}
