import { useEffect, useState } from "react";
import { Background, BackgroundVariant, Controls, ReactFlow } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { Moon, Plus, Sun } from "lucide-react";
import { fetchConfig, fetchGraph, type Graph, type ProjectConfig } from "@/api";
import { useTheme } from "@/theme";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";

const LEVEL_NAMES: Record<number, string> = { 1: "Infra", 2: "Application", 3: "Core concepts", 4: "Object" };

export default function App() {
  const { theme, toggle } = useTheme();
  const [config, setConfig] = useState<ProjectConfig | null>(null);
  const [graph, setGraph] = useState<Graph | null>(null);
  const level = 1;

  useEffect(() => {
    fetchConfig().then(setConfig);
    fetchGraph(level).then(setGraph);
  }, []);

  const next = theme === "dark" ? "light" : "dark";

  return (
    <div className="flex h-screen flex-col bg-background text-foreground">
      <header className="flex h-12 items-center gap-3 border-b border-border bg-card px-4">
        <span className="font-semibold">{config?.repo ?? "…"}</span>
        <span className="text-sm text-muted-foreground">›</span>
        <span className="text-sm text-muted-foreground">{`Level ${level} · ${LEVEL_NAMES[level]}`}</span>
        <div className="ml-auto flex items-center gap-2">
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
        <ReactFlow nodes={[]} edges={[]} fitView proOptions={{ hideAttribution: true }}>
          <Background variant={BackgroundVariant.Lines} gap={20} color="var(--grid)" />
          <Controls showInteractive={false} />
        </ReactFlow>

        {graph && graph.nodes.length === 0 && (
          <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
            <div className="pointer-events-auto flex flex-col items-center gap-4 rounded-2xl border-2 border-dashed border-border bg-card/80 px-10 py-8 backdrop-blur">
              <p className="text-sm text-muted-foreground">Nothing here yet</p>
              <Button disabled title="Coming in step 5">
                <Plus />
                Add a service or a database
              </Button>
            </div>
          </div>
        )}
      </main>

      <footer className="flex h-8 items-center gap-4 border-t border-border bg-card px-4 text-xs text-muted-foreground">
        <span className="flex items-center gap-1.5"><span className="size-2 rounded-full bg-service" />service</span>
        <span className="flex items-center gap-1.5"><span className="size-2 rounded-full bg-database" />database</span>
      </footer>
    </div>
  );
}
