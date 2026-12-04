import shutil

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...db import Workspace, get_db
from ...schemas import WorkspaceCreate, WorkspaceOut, WorkspaceUpdate
from ...services.deployment_engine import read_config, workspace_dir
from ...services.terraform_parser import TerraformParseError, parse_terraform

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


def _get(db: Session, workspace_id: str) -> Workspace:
    ws = db.get(Workspace, workspace_id)
    if ws is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    return ws


def _validated_provider(content: str, variables: dict) -> str:
    try:
        return parse_terraform(content, variables).primary_provider
    except TerraformParseError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("", response_model=WorkspaceOut, status_code=201, summary="Create a workspace from a Terraform config")
def create_workspace(req: WorkspaceCreate, db: Session = Depends(get_db)) -> Workspace:
    provider = _validated_provider(req.content, req.variables)
    ws = Workspace(name=req.name, description=req.description, provider=provider, variables=req.variables)
    db.add(ws)
    db.commit()
    (workspace_dir(ws.id) / "main.tf").write_text(req.content)
    return ws


@router.get("", response_model=list[WorkspaceOut])
def list_workspaces(db: Session = Depends(get_db)) -> list[Workspace]:
    return list(db.scalars(select(Workspace).order_by(Workspace.created_at.desc())))


@router.get("/{workspace_id}", response_model=WorkspaceOut)
def get_workspace(workspace_id: str, db: Session = Depends(get_db)) -> Workspace:
    return _get(db, workspace_id)


@router.get("/{workspace_id}/config", summary="Get the workspace's Terraform files")
def get_config(workspace_id: str, db: Session = Depends(get_db)) -> dict:
    _get(db, workspace_id)
    return {"content": read_config(workspace_id)}


@router.patch("/{workspace_id}", response_model=WorkspaceOut)
def update_workspace(workspace_id: str, req: WorkspaceUpdate, db: Session = Depends(get_db)) -> Workspace:
    ws = _get(db, workspace_id)
    variables = req.variables if req.variables is not None else ws.variables
    if req.content is not None:
        ws.provider = _validated_provider(req.content, variables)
        (workspace_dir(ws.id) / "main.tf").write_text(req.content)
    if req.description is not None:
        ws.description = req.description
    ws.variables = variables
    db.commit()
    return ws


@router.delete("/{workspace_id}", status_code=204)
def delete_workspace(workspace_id: str, db: Session = Depends(get_db)) -> None:
    ws = _get(db, workspace_id)
    db.delete(ws)
    db.commit()
    shutil.rmtree(workspace_dir(workspace_id), ignore_errors=True)
