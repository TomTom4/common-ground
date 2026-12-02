"""Local web server: JSON API for the concept graph + the built React app."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Callable

from fastapi import Body, FastAPI, WebSocket, WebSocketDisconnect
from watchfiles import awatch
from fastapi.responses import FileResponse, JSONResponse

from common_ground.concepts import ConceptGraph, Node, Relation
from common_ground.config import CONFIG_FILE, ConfigError, load
from common_ground import edits, providers
from common_ground.extract import ExtractError, extract

STATIC_DIR = Path(__file__).parent / "static"

ReadGraph = Callable[[Path], ConceptGraph]

EDIT_OPS = {
    "add_service": edits.AddService,
    "add_database": edits.AddDatabase,
    "link": edits.Link,
    "unlink": edits.Unlink,
    "set_stack": edits.SetStack,
    "remove": edits.Remove,
    "add_static_site": edits.AddStaticSite,
    "call": edits.Call,
    "uncall": edits.Uncall,
    "use_third_party": edits.UseThirdParty,
    "drop_third_party": edits.DropThirdParty,
}


def _node_json(node: Node) -> dict[str, Any]:
    return {
        "id": node.id,
        "kind": str(node.kind),
        "name": node.name,
        "props": dict(node.props),
        "source_refs": [{"path": r.path, "address": r.address} for r in node.source_refs],
    }


def _relation_json(rel: Relation) -> dict[str, Any]:
    return {"kind": str(rel.kind), "source": rel.source, "target": rel.target, "props": dict(rel.props)}


def _watch_filter(repo: Path) -> Callable[[Any, str], bool]:
    """Only changes that can change the graph: infra, services, the config."""

    def relevant(_change: Any, path: str) -> bool:
        try:
            paths = load(repo).paths
            dirs = [repo / paths.infra, repo / paths.services, repo / paths.sites]
        except ConfigError:
            dirs = [repo / "infra", repo / "services"]
        p = Path(path).resolve()
        return p == repo / CONFIG_FILE or any(p.is_relative_to(d) for d in dirs)

    return relevant


def create_app(
    repo: Path, static_dir: Path = STATIC_DIR, read_graph: ReadGraph = extract, watch: bool = True
) -> FastAPI:
    repo = repo.resolve()
    clients: set[WebSocket] = set()

    async def broadcast(message: dict[str, str]) -> None:
        for ws in list(clients):
            try:
                await ws.send_json(message)
            except Exception:
                clients.discard(ws)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        stop = asyncio.Event()

        async def watcher() -> None:
            # debounce: a burst of saves (or one multi-file edit) gives one event
            async for _ in awatch(repo, watch_filter=_watch_filter(repo), debounce=300, step=50, stop_event=stop):
                await broadcast({"type": "graph_changed"})

        task = asyncio.create_task(watcher()) if watch else None
        yield
        stop.set()
        if task:
            await task

    app = FastAPI(title="Common Ground", docs_url=None, redoc_url=None, lifespan=lifespan)
    static_root = static_dir.resolve()

    @app.websocket("/api/events")
    async def events(ws: WebSocket) -> None:
        await ws.accept()
        clients.add(ws)
        try:
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            clients.discard(ws)

    @app.get("/api/graph")
    def graph(level: int = 1) -> Any:
        try:
            g = read_graph(repo)
        except ExtractError as e:
            return JSONResponse({"error": e.code, "message": str(e)}, status_code=422)
        nodes = g.nodes_at(level)
        return {
            "level": level,
            "nodes": [_node_json(n) for n in nodes],
            "relations": [_relation_json(r) for n in nodes for r in g.relations_from(n.id)],
        }

    @app.post("/api/edits")
    def edit(body: dict[str, Any] = Body(...)) -> Any:
        op = body.pop("op", None)
        cls = EDIT_OPS.get(op)
        if cls is None:
            return JSONResponse({"error": "INVALID_EDIT", "message": f"unknown op {op!r}; use one of: {', '.join(EDIT_OPS)}"}, status_code=422)
        try:
            command = cls(**body)
        except TypeError as e:
            return JSONResponse({"error": "INVALID_EDIT", "message": f"{op}: {e}"}, status_code=422)
        try:
            result = edits.apply(repo, command)
        except edits.EditError as e:
            return JSONResponse({"error": e.code, "message": str(e)}, status_code=422)
        return {"created": result.created, "changed": result.changed, "deleted": result.deleted, "notes": result.notes}

    @app.get("/api/config")
    def config() -> dict[str, str]:
        c = load(repo)
        return {"repo": repo.resolve().name, "provider": str(c.provider), "region": c.region,
                # what a service runs until it gets its own image: the UI flags it
                "placeholder_image": providers.get(c.provider).PLACEHOLDER_IMAGE}

    @app.get("/api/{rest:path}")
    def api_not_found(rest: str) -> JSONResponse:
        return JSONResponse({"error": "NOT_FOUND", "path": f"/api/{rest}"}, status_code=404)

    @app.get("/{path:path}")
    def ui(path: str):
        index = static_root / "index.html"
        if not index.exists():
            return JSONResponse(
                {"error": "UI_NOT_BUILT", "message": "run `npm run build` in web/"}, status_code=503
            )
        candidate = (static_root / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(static_root):
            # Vite puts a content hash in every name under assets/: a new build means new names.
            hashed = path.startswith("assets/")
            return FileResponse(candidate, headers={
                "Cache-Control": "public, max-age=31536000, immutable" if hashed else "no-cache"})
        # The page names the current assets, so it must always be fresh.
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return app
