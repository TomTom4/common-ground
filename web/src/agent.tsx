import { useState } from "react";
import { Bot, Send, X } from "lucide-react";
import { ApiFailure, postRequest, type ApiError, type ConceptNode, type RequestBoard } from "@/api";
import { ErrorNote } from "@/editor";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

const STATUS_STYLE: Record<string, string> = {
  waiting: "bg-muted text-muted-foreground",
  working: "bg-site/15 text-foreground",
  answered: "bg-database/15 text-foreground",
};

export function AgentButton({ listening, onClick }: { listening: boolean; onClick: () => void }) {
  return (
    <Button variant="outline" size="sm" data-listening={listening} onClick={onClick} title={listening ? "Agent listening" : "No agent listening"}>
      <Bot />
      Agent
      <span className={cn("size-2 rounded-full", listening ? "bg-database" : "bg-muted-foreground/40")} />
    </Button>
  );
}

/** Ask an agent for open-ended changes. The agent runs `common-ground poll`, edits the code, then replies. */
export function AgentDrawer({ board, about, onClose, onSent }: {
  board: RequestBoard; about: ConceptNode | null; onClose: () => void; onSent: () => void;
}) {
  const [text, setText] = useState("");
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const listening = board.agents_listening > 0;

  const send = async () => {
    if (!text.trim()) return;
    setBusy(true);
    try {
      await postRequest(text, about?.id ?? null);
      setText("");
      setError(null);
      onSent();
    } catch (e) {
      setError(e instanceof ApiFailure ? e.body : { error: "NETWORK", message: String(e) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <aside
      role="complementary"
      aria-label="Agent"
      className="absolute left-0 top-0 z-10 flex h-full w-96 flex-col border-r border-border bg-card shadow-sm"
    >
      <div className="flex items-center gap-2 border-b border-border p-4">
        <Bot className="size-4" />
        <h2 className="font-semibold">Agent</h2>
        <span className="ml-2 flex items-center gap-1.5 text-xs text-muted-foreground">
          <span className={cn("size-2 rounded-full", listening ? "bg-database" : "bg-muted-foreground/40")} />
          {listening ? "Agent listening" : "No agent listening"}
        </span>
        <Button variant="ghost" size="icon" className="ml-auto" aria-label="Close agent" onClick={onClose}>
          <X />
        </Button>
      </div>

      <div className="flex flex-1 flex-col gap-3 overflow-y-auto p-4">
        {!listening && (
          <div className="rounded-md border border-dashed border-border p-3 text-sm text-muted-foreground">
            Ask your coding agent to run <code className="rounded bg-muted px-1 font-mono text-xs text-foreground">common-ground poll</code>{" "}
            in this repo. It gets your requests, changes the code, and answers here.
          </div>
        )}
        <ul aria-label="Requests" className="flex flex-col gap-3">
          {board.requests.map((r) => (
            <li key={r.id} className="flex flex-col gap-2">
              <div className="self-end rounded-lg bg-primary/10 px-3 py-2 text-sm whitespace-pre-wrap">
                {r.text}
                <div className="mt-1 flex items-center justify-end gap-2 text-[11px] text-muted-foreground">
                  {r.node_id && <span>about {r.node_id.split(":")[1]}</span>}
                  <span className={cn("rounded-full px-2 py-0.5 font-medium", STATUS_STYLE[r.status])}>{r.status}</span>
                </div>
              </div>
              {r.replies.map((reply, i) => (
                <div key={i} className="flex gap-2 self-start rounded-lg bg-muted px-3 py-2 text-sm whitespace-pre-wrap">
                  <Bot className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" />
                  <span>{reply}</span>
                </div>
              ))}
            </li>
          ))}
        </ul>
      </div>

      <form
        className="flex flex-col gap-2 border-t border-border p-4"
        onSubmit={(e) => {
          e.preventDefault();
          void send();
        }}
      >
        {about && <span className="self-start rounded-full bg-muted px-2 py-0.5 text-xs text-muted-foreground">about {about.name}</span>}
        <textarea
          aria-label="Ask an agent"
          rows={3}
          placeholder="ex: add a Redis cache in front of orders"
          className="w-full resize-none rounded-md border border-border bg-background px-3 py-2 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              void send();
            }
          }}
        />
        <ErrorNote error={error} />
        <Button type="submit" size="sm" className="self-end" disabled={busy || !text.trim()}>
          <Send />
          Send
        </Button>
      </form>
    </aside>
  );
}
