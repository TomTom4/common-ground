"""Local web server: JSON API for the concept graph + the built React app."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from fastapi import Body, FastAPI
from fastapi.responses import FileResponse, JSONResponse

from common_ground.concepts import ConceptGraph, Node, Relation
from common_ground.config import load
from common_ground import edits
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


def create_app(repo: Path, static_dir: Path = STATIC_DIR, read_graph: ReadGraph = extract) -> FastAPI:
    app = FastAPI(title="Common Ground", docs_url=None, redoc_url=None)
    static_root = static_dir.resolve()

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
        return {"repo": repo.resolve().name, "provider": str(c.provider), "region": c.region}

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
            return FileResponse(candidate)
        return FileResponse(index)

    return app
