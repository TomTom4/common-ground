import { useEffect, useId, useState, type ReactNode } from "react";
import { AlertTriangle, Lock, Trash2, X } from "lucide-react";
import { ApiFailure, postEdit, type ApiError, type ConceptNode, type Edit, type Graph } from "@/api";
import { dotClass, label } from "@/canvas";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

// Same choices the engine accepts (src/common_ground/edits.py).
export const FRAMEWORKS = ["fastapi", "django"];
export const ENGINES = ["postgres", "mysql", "mongodb"]; // mongodb: on Atlas, in your cloud
export const SIZES = ["small", "medium", "large"];
export const EXPOSURES = ["internal", "public"];
export const ACCESS = ["rw", "ro"];

/** Send one edit; keep its typed error for display; call onDone when the code changed. */
export function useEdit(onDone: () => void) {
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const run = async (edit: Edit): Promise<boolean> => {
    setBusy(true);
    try {
      await postEdit(edit);
      setError(null);
      onDone();
      return true;
    } catch (e) {
      setError(e instanceof ApiFailure ? e.body : { error: "NETWORK", message: String(e) });
      return false;
    } finally {
      setBusy(false);
    }
  };
  return { run, error, busy, clearError: () => setError(null) };
}

export function ErrorNote({ error }: { error: ApiError | null }) {
  if (!error) return null;
  return (
    <div role="alert" className="flex items-start gap-2 rounded-md border border-border bg-muted px-3 py-2 text-sm">
      <AlertTriangle className="mt-0.5 size-4 shrink-0 text-primary" />
      <div className="min-w-0">
        <div className="font-mono text-xs font-semibold">{error.error}</div>
        <div className="break-words text-muted-foreground">{error.message}</div>
      </div>
    </div>
  );
}

const control =
  "h-9 w-full rounded-md border border-border bg-background px-3 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

function Field({ label: text, children }: { label: string; children: (id: string) => ReactNode }) {
  const id = useId();
  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor={id} className="text-xs font-medium text-muted-foreground">
        {text}
      </label>
      {children(id)}
    </div>
  );
}

function Select({ label: text, value, options, onChange }: { label: string; value: string; options: string[]; onChange: (v: string) => void }) {
  return (
    <Field label={text}>
      {(id) => (
        <select id={id} className={control} value={value} onChange={(e) => onChange(e.target.value)}>
          {options.map((o) => (
            <option key={o} value={o}>
              {label(o)}
            </option>
          ))}
        </select>
      )}
    </Field>
  );
}

// Schedules, in UTC: a few common ones, or any cron both clouds run.
const SCHEDULES: [string, string][] = [
  ["On demand", ""],
  ["Every hour", "0 * * * *"],
  ["Every day at 03:00 UTC", "0 3 * * *"],
  ["Every Monday at 03:00 UTC", "0 3 * * 1"],
];
const CUSTOM = "custom";

function ScheduleField({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const [custom, setCustom] = useState(!SCHEDULES.some(([, cron]) => cron === value));
  return (
    <>
      <Field label="Runs">
        {(id) => (
          <select
            id={id}
            className={control}
            value={custom ? CUSTOM : value}
            onChange={(e) => {
              setCustom(e.target.value === CUSTOM);
              if (e.target.value !== CUSTOM) onChange(e.target.value);
            }}
          >
            {SCHEDULES.map(([text, cron]) => (
              <option key={text} value={cron}>
                {text}
              </option>
            ))}
            <option value={CUSTOM}>Custom cron</option>
          </select>
        )}
      </Field>
      {custom && (
        <Field label="Cron (UTC)">
          {(id) => (
            <input
              id={id}
              className={cn(control, "font-mono text-xs")}
              value={value}
              placeholder="30 2 * * 1"
              spellCheck={false}
              onChange={(e) => onChange(e.target.value)}
            />
          )}
        </Field>
      )}
    </>
  );
}

function NumberField({ label: text, value, onChange }: { label: string; value: number; onChange: (v: number) => void }) {
  return (
    <Field label={text}>
      {(id) => (
        <input
          id={id}
          type="number"
          min={0}
          className={control}
          value={Number.isNaN(value) ? "" : value}
          onChange={(e) => onChange(e.target.valueAsNumber)}
        />
      )}
    </Field>
  );
}

function TextField({ label: text, value, placeholder, onChange }: { label: string; value: string; placeholder?: string; onChange: (v: string) => void }) {
  return (
    <Field label={text}>
      {(id) => (
        <input
          id={id}
          className={cn(control, "font-mono text-xs")}
          value={value}
          placeholder={placeholder}
          spellCheck={false}
          onChange={(e) => onChange(e.target.value.trim())}
        />
      )}
    </Field>
  );
}

const IMAGE_EXAMPLE = "ex: europe-docker.pkg.dev/acme/orders:1.4.2";

function SampleImageNote() {
  return (
    <p className="rounded-md bg-site/10 px-3 py-2 text-xs text-foreground">
      Runs the cloud's sample image, not your app. Set the image your CI pushes.
    </p>
  );
}

function ReadOnly({ label: text, value }: { label: string; value: string }) {
  return (
    <div className="flex flex-col gap-1.5">
      <span className="text-xs font-medium text-muted-foreground">{text}</span>
      <span className="text-sm" title="Changing this means rewriting the code, not the infra">
        {value}
      </span>
    </div>
  );
}

// --- add dialog -------------------------------------------------------------

type Kind = "service" | "worker" | "job" | "database" | "static_site" | "cache" | "bucket" | "queue" | "topic" | "gateway" | "domain" | "api_gateway";
const KINDS: { kind: Kind; label: string }[] = [
  { kind: "service", label: "Service" },
  { kind: "worker", label: "Worker" },
  { kind: "job", label: "Job" },
  { kind: "database", label: "Database" },
  { kind: "cache", label: "Cache" },
  { kind: "bucket", label: "Bucket" },
  { kind: "queue", label: "Queue" },
  { kind: "topic", label: "Topic" },
  { kind: "static_site", label: "Static site" },
  { kind: "gateway", label: "Gateway" },
  { kind: "domain", label: "Domain" },
  { kind: "api_gateway", label: "API gateway" },
];
export const SITE_FRAMEWORKS = ["vanilla", "react", "vue"];

export function AddDialog({ onClose, onDone, kinds }: { onClose: () => void; onDone: () => void; kinds?: string[] }) {
  const offered = KINDS.filter(({ kind: k }) => !kinds || kinds.includes(k)); // only what this cloud supports
  const titleId = useId();
  const { run, error, busy } = useEdit(onDone);
  const [kind, setKind] = useState<Kind>("service");
  const [name, setName] = useState("");
  const [framework, setFramework] = useState(FRAMEWORKS[0]);
  const [siteFramework, setSiteFramework] = useState(SITE_FRAMEWORKS[0]);
  const [exposure, setExposure] = useState("internal");
  const [min, setMin] = useState(0);
  const [max, setMax] = useState(3);
  const [image, setImage] = useState("");
  const [instances, setInstances] = useState(1);
  const [schedule, setSchedule] = useState("");
  const [engine, setEngine] = useState(ENGINES[0]);
  const [size, setSize] = useState(SIZES[0]);
  const [cdn, setCdn] = useState(false);
  const [dnsName, setDnsName] = useState("");
  const [keys, setKeys] = useState(true);
  const [quota, setQuota] = useState(0);

  useEffect(() => {
    const esc = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [onClose]);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const edit: Edit =
      kind === "worker"
        ? { op: "add_worker", name, instances, ...(image ? { image } : {}) }
        : kind === "job"
        ? { op: "add_job", name, schedule, ...(image ? { image } : {}) }
        : kind === "service"
        ? { op: "add_service", name, framework, exposure, min_instances: min, max_instances: max, ...(image ? { image } : {}) }
        : kind === "database"
          ? { op: "add_database", name, engine, size }
          : kind === "cache"
            ? { op: "add_cache", name, size }
            : kind === "bucket"
              ? { op: "add_bucket", name }
              : kind === "queue"
              ? { op: "add_queue", name }
              : kind === "topic"
              ? { op: "add_topic", name }
              : kind === "gateway"
              ? { op: "add_gateway", name, cdn }
              : kind === "domain"
              ? { op: "add_domain", name, dns_name: dnsName }
              : kind === "api_gateway"
              ? { op: "add_api_gateway", name, keys, quota }
              : { op: "add_static_site", name, framework: siteFramework };
    if (await run(edit)) onClose();
  };

  return (
    <div className="fixed inset-0 z-20 flex items-center justify-center bg-black/40 p-4" onMouseDown={onClose}>
      <form
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onSubmit={submit}
        onMouseDown={(e) => e.stopPropagation()}
        className="flex w-full max-w-md flex-col gap-4 rounded-[var(--radius)] border border-border bg-card p-5 shadow-lg"
      >
        <h2 id={titleId} className="font-semibold">
          New concept
        </h2>

        <fieldset className="grid grid-cols-4 gap-1 rounded-md bg-muted p-1">
          <legend className="sr-only">Kind</legend>
          {offered.map(({ kind: k, label: text }) => (
            <label
              key={k}
              className={cn(
                "flex cursor-pointer items-center justify-center gap-1.5 rounded px-1 py-1.5 text-sm whitespace-nowrap",
                kind === k && "bg-card shadow-sm",
              )}
            >
              <input type="radio" name="kind" value={k} className="sr-only" checked={kind === k} onChange={() => setKind(k)} />
              <span className={cn("size-2 rounded-full", dotClass(k))} />
              {text}
            </label>
          ))}
        </fieldset>

        <Field label="Name">
          {(id) => (
            <input
              id={id}
              autoFocus
              className={control}
              value={name}
              placeholder={`ex: ${{ service: "orders", database: "main", static_site: "web", worker: "mailer", job: "report", cache: "sessions", bucket: "uploads", queue: "jobs", topic: "orders", gateway: "front", domain: "shop", api_gateway: "public" }[kind]}`}
              onChange={(e) => setName(e.target.value)}
            />
          )}
        </Field>

        {kind === "service" && (
          <>
            <div className="grid grid-cols-2 gap-3">
              <Select label="Framework" value={framework} options={FRAMEWORKS} onChange={setFramework} />
              <Select label="Exposure" value={exposure} options={EXPOSURES} onChange={setExposure} />
            </div>
            <div className="grid grid-cols-2 gap-3">
              <NumberField label="Min instances" value={min} onChange={setMin} />
              <NumberField label="Max instances" value={max} onChange={setMax} />
            </div>
            <TextField label="Image" value={image} placeholder={IMAGE_EXAMPLE} onChange={setImage} />
            <p className="-mt-2 text-xs text-muted-foreground">Leave empty to start on the cloud's sample image.</p>
          </>
        )}
        {kind === "database" && (
          <div className="grid grid-cols-2 gap-3">
            <Select label="Engine" value={engine} options={ENGINES} onChange={setEngine} />
            <Select label="Size" value={size} options={SIZES} onChange={setSize} />
          </div>
        )}
        {kind === "worker" && (
          <>
            <NumberField label="Instances" value={instances} onChange={setInstances} />
            <TextField label="Image" value={image} placeholder={IMAGE_EXAMPLE} onChange={setImage} />
            <p className="-mt-2 text-xs text-muted-foreground">Runs all the time, has no URL. Link it to a queue to give it work.</p>
          </>
        )}
        {kind === "job" && (
          <>
            <ScheduleField value={schedule} onChange={setSchedule} />
            <TextField label="Image" value={image} placeholder={IMAGE_EXAMPLE} onChange={setImage} />
            <p className="-mt-2 text-xs text-muted-foreground">Runs to completion, then stops. Has no URL.</p>
          </>
        )}
        {kind === "queue" && <p className="text-xs text-muted-foreground">Each message goes to one receiver.</p>}
        {kind === "gateway" && (
          <>
            <Select label="CDN" value={cdn ? "on" : "off"} options={ON_OFF} onChange={(v) => setCdn(v === "on")} />
            <p className="-mt-2 text-xs text-muted-foreground">
              One public address in front of your apps and sites. The CDN caches what they serve, close to users.
            </p>
          </>
        )}
        {kind === "api_gateway" && (
          <>
            <div className="grid grid-cols-2 gap-3">
              <Select label="API keys" value={keys ? "on" : "off"} options={ON_OFF} onChange={(v) => setKeys(v === "on")} />
              <NumberField label="Quota (requests/min per key)" value={quota} onChange={setQuota} />
            </div>
            <p className="-mt-2 text-xs text-muted-foreground">
              The public face of your APIs: callers send an API key, each key gets so many calls a minute (0 = no limit).
            </p>
          </>
        )}
        {kind === "domain" && (
          <>
            <TextField label="DNS name" value={dnsName} placeholder="example.com" onChange={setDnsName} />
            <p className="-mt-2 text-xs text-muted-foreground">Its DNS zone. Point its names at a gateway to serve them over HTTPS.</p>
          </>
        )}
        {kind === "topic" && (
          <p className="text-xs text-muted-foreground">Every subscriber gets its own copy of each message.</p>
        )}
        {kind === "cache" && (
          <>
            <Select label="Size" value={size} options={SIZES} onChange={setSize} />
            <p className="text-xs text-muted-foreground">Redis, reachable only from inside your network. Apps get its address as NAME_URL.</p>
          </>
        )}
        {kind === "static_site" && (
          <>
            <Select label="Framework" value={siteFramework} options={SITE_FRAMEWORKS} onChange={setSiteFramework} />
            <p className="text-xs text-muted-foreground">
              Client-side app in TypeScript (Vite), served from a public bucket. It reads the URLs of the apps it
              calls from /config.json.
            </p>
          </>
        )}

        <ErrorNote error={error} />

        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" disabled={busy || !name}>
            Create
          </Button>
        </div>
      </form>
    </div>
  );
}

// --- side panel -------------------------------------------------------------

const SETTABLE: Record<ConceptNode["kind"], string[]> = {
  service: ["exposure", "min_instances", "max_instances", "image"],
  database: ["size"],
  static_site: [],
  third_party: [],
  cache: ["size"],
  bucket: [],
  queue: [],
  topic: [],
  gateway: ["cdn"],
  domain: [],
  api_gateway: ["keys", "quota"],
  worker: ["instances", "image"],
  job: ["schedule", "image"],
};


const KIND_NAME: Record<ConceptNode["kind"], string> = {
  service: "service",
  database: "database",
  static_site: "static site",
  third_party: "third party",
  cache: "cache",
  bucket: "bucket",
  queue: "queue",
  topic: "topic",
  gateway: "gateway",
  domain: "domain",
  api_gateway: "API gateway",
  worker: "worker",
  job: "job",
};

type Run = (e: Edit) => Promise<boolean>;

function Heading({ children }: { children: ReactNode }) {
  return <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">{children}</h3>;
}

export function ConceptPanel({ concept, graph, placeholderImage, onClose, onDone }: {
  concept: ConceptNode; graph: Graph; placeholderImage?: string; onClose: () => void; onDone: () => void;
}) {
  const { run, error, busy } = useEdit(onDone);
  const initial = Object.fromEntries(SETTABLE[concept.kind].map((k) => [k, concept.props[k]]));
  const [draft, setDraft] = useState<Record<string, unknown>>(initial);
  const set = (k: string) => (v: unknown) => setDraft((d) => ({ ...d, [k]: v }));
  const changed = Object.fromEntries(Object.entries(draft).filter(([k, v]) => v !== initial[k]));
  const kind = concept.kind;
  const isApp = kind === "service" || kind === "worker" || kind === "job";

  return (
    <aside
      role="complementary"
      aria-label={`Edit ${concept.name}`}
      className="absolute right-0 top-0 z-10 flex h-full w-80 flex-col gap-5 overflow-y-auto border-l border-border bg-card p-5 shadow-sm"
    >
      <div className="flex items-center gap-2">
        <span className={cn("size-2.5 rounded-full", dotClass(kind))} />
        <h2 className="font-semibold">{concept.name}</h2>
        <span className="text-xs text-muted-foreground">{KIND_NAME[kind]}</span>
        <Button variant="ghost" size="icon" className="ml-auto" aria-label="Close" onClick={onClose}>
          <X />
        </Button>
      </div>

      {kind === "third_party" ? (
        <p className="text-sm text-muted-foreground">
          Not managed by your infra: only the env vars pointing at it, and their vault secret, are.
        </p>
      ) : (
        <section className="flex flex-col gap-3">
          <Heading>Stack</Heading>
          {kind === "service" && (
            <>
              <ReadOnly label="Framework" value={label(concept.props.framework)} />
              {concept.props.ui === "ssr" && <ReadOnly label="UI" value="Serves HTML itself (server-side or hybrid)" />}
              <Select label="Exposure" value={String(draft.exposure)} options={EXPOSURES} onChange={set("exposure")} />
              <div className="grid grid-cols-2 gap-3">
                <NumberField label="Min instances" value={Number(draft.min_instances)} onChange={set("min_instances")} />
                <NumberField label="Max instances" value={Number(draft.max_instances)} onChange={set("max_instances")} />
              </div>
              <TextField label="Image" value={String(draft.image ?? "")} placeholder={IMAGE_EXAMPLE} onChange={set("image")} />
              {concept.props.image === placeholderImage && <SampleImageNote />}
            </>
          )}
          {kind === "database" && (
            <>
              <ReadOnly label="Engine" value={label(concept.props.engine)} />
              <Select label="Size" value={String(draft.size)} options={SIZES} onChange={set("size")} />
            </>
          )}
          {kind === "static_site" && <ReadOnly label="Framework" value={label(concept.props.framework)} />}
          {kind === "worker" && (
            <>
              <NumberField label="Instances" value={Number(draft.instances)} onChange={set("instances")} />
              <TextField label="Image" value={String(draft.image ?? "")} placeholder={IMAGE_EXAMPLE} onChange={set("image")} />
              {concept.props.image === placeholderImage && <SampleImageNote />}
            </>
          )}
          {kind === "job" && (
            <>
              <ScheduleField value={String(draft.schedule ?? "")} onChange={set("schedule")} />
              <TextField label="Image" value={String(draft.image ?? "")} placeholder={IMAGE_EXAMPLE} onChange={set("image")} />
              {concept.props.image === placeholderImage && <SampleImageNote />}
            </>
          )}
          {kind === "cache" && (
            <>
              <ReadOnly label="Engine" value={label(concept.props.engine)} />
              <Select label="Size" value={String(draft.size)} options={SIZES} onChange={set("size")} />
            </>
          )}
          {kind === "gateway" && (
            <Select label="CDN" value={draft.cdn ? "on" : "off"} options={ON_OFF} onChange={(v) => set("cdn")(v === "on")} />
          )}
          {kind === "domain" && <ReadOnly label="DNS name" value={String(concept.props.dns_name)} />}
          {kind === "api_gateway" && (
            <div className="grid grid-cols-2 gap-3">
              <Select label="API keys" value={draft.keys ? "on" : "off"} options={ON_OFF} onChange={(v) => set("keys")(v === "on")} />
              <NumberField label="Quota (requests/min per key)" value={Number(draft.quota)} onChange={set("quota")} />
            </div>
          )}
          {SETTABLE[concept.kind].length > 0 && (
            <Button
              className="self-start"
              disabled={busy || Object.keys(changed).length === 0}
              onClick={() => run({ op: "set_stack", node_id: concept.id, props: changed })}
            >
              Save
            </Button>
          )}
        </section>
      )}

      {(isApp || kind === "static_site") && <Calls source={concept} graph={graph} run={run} busy={busy} />}
      {isApp && <Links service={concept} graph={graph} run={run} busy={busy} />}
      {isApp && <Links service={concept} graph={graph} run={run} busy={busy} target="bucket" />}
      {isApp && <Links service={concept} graph={graph} run={run} busy={busy} target="queue" />}
      {isApp && <Links service={concept} graph={graph} run={run} busy={busy} target="topic" />}
      {(kind === "gateway" || kind === "api_gateway") && <Routes gateway={concept} graph={graph} run={run} busy={busy} />}
      {kind === "gateway" && <PointedBy gateway={concept} graph={graph} />}
      {kind === "domain" && <Names domain={concept} graph={graph} run={run} busy={busy} />}
      {isApp && <Caches service={concept} graph={graph} run={run} busy={busy} />}
      {isApp && <ThirdParties service={concept} graph={graph} run={run} busy={busy} />}
      {(kind === "third_party" || kind === "cache" || kind === "bucket" || kind === "queue" || kind === "topic") && <UsedBy concept={concept} graph={graph} />}

      <ErrorNote error={error} />

      <section className="mt-auto flex flex-col gap-2 border-t border-border pt-4">
        <SourceRefs concept={concept} />
        <Button
          variant="outline"
          className="self-start"
          aria-label={`Remove ${concept.name}`}
          disabled={busy}
          onClick={() => run({ op: "remove", node_id: concept.id })}
        >
          <Trash2 />
          Remove
        </Button>
      </section>
    </aside>
  );
}

const ON_OFF = ["off", "on"];

/** What a gateway sends where: "/" takes every path not routed elsewhere. */
function Routes({ gateway, graph, run, busy }: { gateway: ConceptNode; graph: Graph; run: Run; busy: boolean }) {
  const routes = graph.relations
    .filter((r) => r.kind === "route" && r.source === gateway.id)
    .sort((a, b) => String(a.props.path).localeCompare(String(b.props.path)));
  const name = (id: string) => graph.nodes.find((n) => n.id === id)?.name ?? id;
  const api = gateway.kind === "api_gateway"; // fronts services only, and has no catch-all "/"
  const free = graph.nodes.filter((n) => (n.kind === "service" || (!api && n.kind === "static_site")) && !routes.some((r) => r.target === n.id));
  const [target, setTarget] = useState("");
  const [path, setPath] = useState(routes.length || api ? "" : "/");
  return (
    <section className="flex flex-col gap-3">
      <Heading>Routes</Heading>
      <ul aria-label="Routes" className="flex flex-col gap-2">
        {routes.length === 0 && (
          <li className="text-sm text-muted-foreground">{api ? "Nothing yet: route a path to a service" : 'Nothing yet: route "/" first'}</li>
        )}
        {routes.map((r) => (
          <li key={r.target} className="flex items-center gap-2">
            <span className="font-mono text-xs">{String(r.props.path)}</span>
            <span className="text-muted-foreground">→</span>
            <span className="flex-1 truncate text-sm">{name(r.target)}</span>
            <Button variant="ghost" size="icon" aria-label={`Unroute ${name(r.target)}`} disabled={busy}
              onClick={() => run({ op: "unroute", gateway: gateway.name, target: r.target })}>
              <X />
            </Button>
          </li>
        ))}
      </ul>
      {free.length > 0 && (
        <div className="flex flex-col gap-2">
          <select aria-label="Route to" className={cn(control, "h-8")} value={target} onChange={(e) => setTarget(e.target.value)}>
            <option value="">{api ? "App…" : "App or site…"}</option>
            {free.map((n) => (
              <option key={n.id} value={n.id}>
                {n.name}
              </option>
            ))}
          </select>
          <div className="flex items-end gap-2">
            <div className="flex-1">
              <TextField label="Path" value={path} placeholder="/api" onChange={setPath} />
            </div>
            <Button size="sm" variant="outline" disabled={busy || !target || !path}
              onClick={async () => {
                if (await run({ op: "route", gateway: gateway.name, target, path })) [setTarget(""), setPath("")];
              }}>
              Route
            </Button>
          </div>
        </div>
      )}
    </section>
  );
}

function PointedBy({ gateway, graph }: { gateway: ConceptNode; graph: Graph }) {
  const records = graph.relations.filter((r) => r.kind === "record" && r.target === gateway.id);
  return (
    <section className="flex flex-col gap-3">
      <Heading>Names</Heading>
      <ul aria-label="Pointed at by" className="flex flex-col gap-1">
        {records.length === 0 && <li className="text-sm text-muted-foreground">No name yet: plain HTTP on its address</li>}
        {records.map((r) => (
          <li key={r.source} className="font-mono text-xs">{String(r.props.host)}</li>
        ))}
      </ul>
    </section>
  );
}

/** The names of a domain, and the gateway each points at. */
function Names({ domain, graph, run, busy }: { domain: ConceptNode; graph: Graph; run: Run; busy: boolean }) {
  const records = graph.relations.filter((r) => r.kind === "record" && r.source === domain.id);
  const name = (id: string) => graph.nodes.find((n) => n.id === id)?.name ?? id;
  const gateways = graph.nodes.filter((n) => n.kind === "gateway"); // pointing again at one changes its name
  const [subdomain, setSubdomain] = useState("");
  const [gateway, setGateway] = useState("");
  return (
    <section className="flex flex-col gap-3">
      <Heading>Names</Heading>
      <ul aria-label="Names" className="flex flex-col gap-2">
        {records.length === 0 && <li className="text-sm text-muted-foreground">No name points anywhere yet</li>}
        {records.map((r) => (
          <li key={r.target} className="flex items-center gap-2">
            <span className="font-mono text-xs">{String(r.props.host)}</span>
            <span className="text-muted-foreground">→</span>
            <span className="flex-1 truncate text-sm">{name(r.target)}</span>
            <Button variant="ghost" size="icon" aria-label={`Unpoint ${String(r.props.host)}`} disabled={busy}
              onClick={() => run({ op: "unpoint_domain", domain: domain.name, gateway: name(r.target) })}>
              <X />
            </Button>
          </li>
        ))}
      </ul>
      {gateways.length > 0 && (
        <div className="flex flex-col gap-2">
          <TextField label="Subdomain" value={subdomain} placeholder={`www, or empty for ${String(domain.props.dns_name)}`} onChange={setSubdomain} />
          <div className="flex items-center gap-2">
            <select aria-label="Point at" className={cn(control, "h-8 flex-1")} value={gateway} onChange={(e) => setGateway(e.target.value)}>
              <option value="">Gateway…</option>
              {gateways.map((n) => (
                <option key={n.id} value={n.name}>
                  {n.name}
                </option>
              ))}
            </select>
            <Button size="sm" variant="outline" disabled={busy || !gateway}
              onClick={async () => {
                if (await run({ op: "point_domain", domain: domain.name, gateway, subdomain })) [setGateway(""), setSubdomain("")];
              }}>
              Point
            </Button>
          </div>
        </div>
      )}
    </section>
  );
}

const envText = (props: Record<string, unknown>) => ((props.env as string[]) ?? []).join(", ");

function Calls({ source, graph, run, busy }: { source: ConceptNode; graph: Graph; run: Run; busy: boolean }) {
  const calls = graph.relations.filter((r) => r.kind === "call" && r.source === source.id);
  const name = (id: string) => graph.nodes.find((n) => n.id === id)?.name ?? id;
  const free = graph.nodes.filter((n) => n.kind === "service" && n.id !== source.id && !calls.some((r) => r.target === n.id));
  const [target, setTarget] = useState("");
  return (
    <section className="flex flex-col gap-3">
      <Heading>Calls</Heading>
      <ul aria-label="Calls" className="flex flex-col gap-2">
        {calls.length === 0 && <li className="text-sm text-muted-foreground">No app yet</li>}
        {calls.map((r) => (
          <li key={r.target} className="flex items-center gap-2">
            <span className="size-2 rounded-full bg-service" />
            <span className="text-sm">{name(r.target)}</span>
            <span className="flex-1 truncate font-mono text-[11px] text-muted-foreground">{envText(r.props)}</span>
            <Button variant="ghost" size="icon" aria-label={`Stop calling ${name(r.target)}`} disabled={busy}
              onClick={() => run({ op: "uncall", source: source.id, target: r.target })}>
              <X />
            </Button>
          </li>
        ))}
      </ul>
      {free.length > 0 && (
        <div className="flex items-center gap-2">
          <select aria-label="Call an app" className={cn(control, "h-8 flex-1")} value={target} onChange={(e) => setTarget(e.target.value)}>
            <option value="">App…</option>
            {free.map((n) => (
              <option key={n.id} value={n.id}>
                {n.name}
              </option>
            ))}
          </select>
          <Button size="sm" variant="outline" disabled={busy || !target}
            onClick={async () => {
              if (await run({ op: "call", source: source.id, target })) setTarget("");
            }}>
            Call
          </Button>
        </div>
      )}
    </section>
  );
}

function Caches({ service, graph, run, busy }: { service: ConceptNode; graph: Graph; run: Run; busy: boolean }) {
  const links = graph.relations.filter((r) => r.kind === "link" && r.source === service.id && r.target.startsWith("cache:"));
  const name = (id: string) => graph.nodes.find((n) => n.id === id)?.name ?? id;
  const free = graph.nodes.filter((n) => n.kind === "cache" && !links.some((r) => r.target === n.id));
  const [target, setTarget] = useState("");
  return (
    <section className="flex flex-col gap-3">
      <Heading>Caches</Heading>
      <ul aria-label="Caches" className="flex flex-col gap-2">
        {links.length === 0 && <li className="text-sm text-muted-foreground">None yet</li>}
        {links.map((r) => (
          <li key={r.target} className="flex items-center gap-2">
            <span className="size-2 rounded-full bg-cache" />
            <span className="text-sm">{name(r.target)}</span>
            <span className="flex-1 truncate font-mono text-[11px] text-muted-foreground">{envText(r.props)}</span>
            <Button variant="ghost" size="icon" aria-label={`Stop using ${name(r.target)}`} disabled={busy}
              onClick={() => run({ op: "unlink_cache", service: service.name, cache: name(r.target) })}>
              <X />
            </Button>
          </li>
        ))}
      </ul>
      {free.length > 0 && (
        <div className="flex items-center gap-2">
          <select aria-label="Link a cache" className={cn(control, "h-8 flex-1")} value={target} onChange={(e) => setTarget(e.target.value)}>
            <option value="">Cache…</option>
            {free.map((n) => (
              <option key={n.id} value={n.name}>
                {n.name}
              </option>
            ))}
          </select>
          <Button size="sm" variant="outline" aria-label="Link cache" disabled={busy || !target}
            onClick={async () => {
              if (await run({ op: "link_cache", service: service.name, cache: target })) setTarget("");
            }}>
            Link
          </Button>
        </div>
      )}
    </section>
  );
}

function ThirdParties({ service, graph, run, busy }: { service: ConceptNode; graph: Graph; run: Run; busy: boolean }) {
  const uses = graph.relations.filter((r) => r.kind === "use" && r.source === service.id);
  const name = (id: string) => graph.nodes.find((n) => n.id === id)?.name ?? id;
  const [draft, setDraft] = useState("");
  return (
    <section className="flex flex-col gap-3">
      <Heading>Third parties</Heading>
      <ul aria-label="Third parties" className="flex flex-col gap-2">
        {uses.length === 0 && <li className="text-sm text-muted-foreground">None yet</li>}
        {uses.map((r) => (
          <li key={r.target} className="flex items-center gap-2">
            <span className="size-2 rounded-full bg-ext" />
            <span className="text-sm">{name(r.target)}</span>
            <span className="flex flex-1 items-center gap-1 truncate font-mono text-[11px] text-muted-foreground">
              {r.props.secret ? <Lock className="size-3 shrink-0" aria-label="from the vault" /> : null}
              {envText(r.props)}
            </span>
            <Button variant="ghost" size="icon" aria-label={`Stop using ${name(r.target)}`} disabled={busy}
              onClick={() => run({ op: "drop_third_party", service: service.name, third_party: name(r.target) })}>
              <X />
            </Button>
          </li>
        ))}
      </ul>
      <form
        className="flex items-center gap-2"
        onSubmit={async (e) => {
          e.preventDefault();
          if (await run({ op: "use_third_party", service: service.name, third_party: draft })) setDraft("");
        }}
      >
        <input aria-label="Third party" placeholder="ex: stripe" className={cn(control, "h-8 flex-1")} value={draft} onChange={(e) => setDraft(e.target.value)} />
        <Button type="submit" size="sm" variant="outline" disabled={busy || !draft}>
          Use
        </Button>
      </form>
      <p className="text-xs text-muted-foreground">Adds NAME_API_KEY, read from a secret in the vault.</p>
    </section>
  );
}

function UsedBy({ concept, graph }: { concept: ConceptNode; graph: Graph }) {
  const uses = graph.relations.filter((r) => r.target === concept.id);
  const name = (id: string) => graph.nodes.find((n) => n.id === id)?.name ?? id;
  return (
    <section className="flex flex-col gap-3">
      <Heading>Used by</Heading>
      <ul aria-label="Used by" className="flex flex-col gap-2">
        {uses.map((r) => (
          <li key={r.source} className="flex items-center gap-2">
            <span className="size-2 rounded-full bg-service" />
            <span className="text-sm">{name(r.source)}</span>
            <span className="flex flex-1 items-center gap-1 truncate font-mono text-[11px] text-muted-foreground">
              {r.props.secret ? <Lock className="size-3 shrink-0" aria-label="from the vault" /> : null}
              {envText(r.props)}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

function SourceRefs({ concept }: { concept: ConceptNode }) {
  if (concept.source_refs.length === 0) return null;
  return (
    <ul className="flex flex-col gap-0.5 font-mono text-xs text-muted-foreground">
      {concept.source_refs.map((r) => (
        <li key={r.address} title={r.address}>
          {r.path}
        </li>
      ))}
    </ul>
  );
}

// What differs between linking a database, a bucket and a queue: each link carries one choice
// (access ro/rw, or for a queue whether the app sends or receives).
const MODES = ["send", "receive"];
const TOPIC_MODES = ["publish", "subscribe"];
const LINKABLE = {
  database: {
    heading: "Databases", one: "database", placeholder: "Database…", dot: "bg-database", newAccess: "New link access", linkLabel: undefined,
    prop: "access", choices: ACCESS, choiceLabel: "Access to", initial: "rw",
    link: (service: string, target: string, access: string): Edit => ({ op: "link", service, database: target, access }),
    unlink: (service: string, target: string): Edit => ({ op: "unlink", service, database: target }),
  },
  bucket: {
    heading: "Buckets", one: "bucket", placeholder: "Bucket…", dot: "bg-bucket", newAccess: "New bucket access", linkLabel: "Link bucket",
    prop: "access", choices: ACCESS, choiceLabel: "Access to", initial: "rw",
    link: (service: string, target: string, access: string): Edit => ({ op: "link_bucket", service, bucket: target, access }),
    unlink: (service: string, target: string): Edit => ({ op: "unlink_bucket", service, bucket: target }),
  },
  queue: {
    heading: "Queues", one: "queue", placeholder: "Queue…", dot: "bg-queue", newAccess: "New queue mode", linkLabel: "Link queue",
    prop: "mode", choices: MODES, choiceLabel: "Mode for", initial: "send",
    link: (service: string, target: string, mode: string): Edit => ({ op: "link_queue", service, queue: target, mode }),
    unlink: (service: string, target: string): Edit => ({ op: "unlink_queue", service, queue: target }),
  },
  topic: {
    heading: "Topics", one: "topic", placeholder: "Topic…", dot: "bg-topic", newAccess: "New topic mode", linkLabel: "Link topic",
    prop: "mode", choices: TOPIC_MODES, choiceLabel: "Mode for", initial: "publish",
    perMode: true, // an app may publish and subscribe: one link per mode
    link: (service: string, target: string, mode: string): Edit => ({ op: "link_topic", service, topic: target, mode }),
    unlink: (service: string, target: string, mode?: string): Edit => ({ op: "unlink_topic", service, topic: target, ...(mode && { mode }) }),
  },
};

function Links({ service, graph, run, busy, target: kind = "database" }: {
  service: ConceptNode; graph: Graph; run: (e: Edit) => Promise<boolean>; busy: boolean; target?: keyof typeof LINKABLE;
}) {
  const t: (typeof LINKABLE)[keyof typeof LINKABLE] & { perMode?: boolean } = LINKABLE[kind];
  const linked = graph.relations.filter((r) => r.kind === "link" && r.source === service.id && r.target.startsWith(`${kind}:`));
  const name = (id: string) => graph.nodes.find((n) => n.id === id)?.name ?? id;
  // the choices still free on a target: every one, or (one link per mode) those it has no link for yet
  const freeChoices = (id: string) =>
    !linked.some((r) => r.target === id) ? t.choices : t.perMode ? t.choices.filter((m) => !linked.some((r) => r.target === id && r.props[t.prop] === m)) : [];
  const free = graph.nodes.filter((n) => n.kind === kind && freeChoices(n.id).length > 0);
  const [target, setTarget] = useState("");
  const [access, setAccess] = useState(t.initial);
  const targetNode = graph.nodes.find((n) => n.kind === kind && n.name === target);
  const offered = targetNode ? freeChoices(targetNode.id) : t.choices;
  const chosen = offered.includes(access) ? access : offered[0];

  return (
    <section className="flex flex-col gap-3">
      <Heading>{t.heading}</Heading>
      <ul aria-label={t.heading} className="flex flex-col gap-2">
        {linked.length === 0 && <li className="text-sm text-muted-foreground">No {t.one} yet</li>}
        {linked.map((r) => (
          <li key={`${r.target}|${r.props[t.prop]}`} className="flex items-center gap-2">
            <span className={cn("size-2 rounded-full", t.dot)} />
            <span className="flex-1 text-sm">{name(r.target)}</span>
            {t.perMode ? (
              <span className="w-24 text-sm text-muted-foreground">{String(r.props[t.prop])}</span>
            ) : (
            <select
              aria-label={`${t.choiceLabel} ${name(r.target)}`}
              className={cn(control, "h-8 w-24")}
              value={String(r.props[t.prop])}
              disabled={busy}
              onChange={(e) => run(t.link(service.name, name(r.target), e.target.value))}
            >
              {t.choices.map((a) => (
                <option key={a}>{a}</option>
              ))}
            </select>
            )}
            <Button
              variant="ghost"
              size="icon"
              aria-label={t.perMode ? `Unlink ${name(r.target)} ${r.props[t.prop]}` : `Unlink ${name(r.target)}`}
              disabled={busy}
              onClick={() => run(t.perMode ? t.unlink(service.name, name(r.target), String(r.props[t.prop])) : t.unlink(service.name, name(r.target)))}
            >
              <X />
            </Button>
          </li>
        ))}
      </ul>

      {free.length > 0 && (
        <div className="flex items-center gap-2">
          <select aria-label={`Link a ${t.one}`} className={cn(control, "h-8 flex-1")} value={target} onChange={(e) => setTarget(e.target.value)}>
            <option value="">{t.placeholder}</option>
            {free.map((n) => (
              <option key={n.id} value={n.name}>
                {n.name}
              </option>
            ))}
          </select>
          <select aria-label={t.newAccess} className={cn(control, "h-8 w-24")} value={chosen} onChange={(e) => setAccess(e.target.value)}>
            {offered.map((a) => (
              <option key={a}>{a}</option>
            ))}
          </select>
          <Button
            size="sm"
            variant="outline"
            aria-label={t.linkLabel}
            disabled={busy || !target}
            onClick={async () => {
              if (await run(t.link(service.name, target, chosen))) setTarget("");
            }}
          >
            Link
          </Button>
        </div>
      )}
    </section>
  );
}
