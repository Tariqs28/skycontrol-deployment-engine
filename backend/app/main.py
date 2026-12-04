"""SKY CONTROL - Automated Deployment Module (FastAPI entry point).

Run locally:   uvicorn app.main:app --reload
API docs:      http://localhost:8000/docs
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api.v1 import costs, deployments, parse, websocket, workspaces
from .config import get_settings
from .db import init_db
from .services.credentials import credential_status

settings = get_settings()


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings.workspaces_dir.mkdir(parents=True, exist_ok=True)
    init_db()
    yield


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description=(
        "Parses Terraform, estimates cost before deployment, and orchestrates "
        "terraform init/validate/plan/apply across AWS, Azure and GCP behind an "
        "explicit approval gate, with live logs over WebSocket."
    ),
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_url],
    allow_methods=["*"],
    allow_headers=["*"],
)

API = "/api/v1"
for module in (parse, workspaces, deployments, costs, websocket):
    app.include_router(module.router, prefix=API)


@app.get("/health", tags=["meta"])
def health() -> dict:
    return {"status": "ok", "terraform_mode": settings.terraform_mode}


@app.get(f"{API}/credentials/status", tags=["meta"], summary="Which cloud providers are configured (booleans only)")
def credentials() -> dict:
    return credential_status()
