"""Read-only graph API — GET only, ETag/304 polling (FR8).

Run: uvicorn read_api.main:app --port 8099
Requires the `postgres`+read extras (fastapi/uvicorn are NOT brain_core deps).
"""

from __future__ import annotations

from fastapi import Depends, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session

from fastapi import HTTPException

from brain_core.db import get_session
from brain_core.store import get_graph, get_ticket, list_projects, task_detail

from .revision import project_etag

app = FastAPI(title="agent-brain read api", docs_url="/docs")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # read-only surface; no credentials, no writes
    allow_methods=["GET"],
    allow_headers=["*"],
    expose_headers=["ETag"],
)


@app.get("/projects")
def projects(db: Session = Depends(get_session)) -> list[dict]:
    return list_projects(db)


@app.get("/project/{project_id}/graph")
def graph(
    project_id: str,
    request: Request,
    response: Response,
    db: Session = Depends(get_session),
):
    """The map/board source. Conditional GET: If-None-Match matching the
    DB-derived ETag answers 304 — idle polls stay cheap, and writes from ANY
    process (MCP tools, brain hooks) invalidate it."""
    etag = project_etag(db, project_id)
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"ETag": etag})
    response.headers["ETag"] = etag
    return get_graph(db, project_id)


@app.get("/project/{project_id}/task/{task_id}")
def task(project_id: str, task_id: str, db: Session = Depends(get_session)) -> dict:
    """One task's review detail (diff, decision, links)."""
    return task_detail(db, project_id, task_id)


@app.get("/project/{project_id}/ticket/{ticket_id}")
def ticket(project_id: str, ticket_id: str, db: Session = Depends(get_session)) -> dict:
    """One ticket with its ordered tasks, decisions, and touched files."""
    out = get_ticket(db, project_id, ticket_id)
    if out is None:
        raise HTTPException(status_code=404, detail=f"unknown ticket: {ticket_id}")
    return out
