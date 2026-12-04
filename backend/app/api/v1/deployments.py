from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...db import Deployment, Workspace, get_db
from ...schemas import DeploymentCreate, DeploymentOut
from ...services import deployment_engine as engine

router = APIRouter(prefix="/deployments", tags=["deployments"])


def _get(db: Session, deployment_id: str) -> Deployment:
    dep = db.get(Deployment, deployment_id)
    if dep is None:
        raise HTTPException(status_code=404, detail="Deployment not found")
    return dep


def _out(dep: Deployment) -> DeploymentOut:
    return DeploymentOut.model_validate({**dep.__dict__, "status": dep.status.value})


@router.post("", response_model=DeploymentOut, status_code=202,
             summary="Start a deployment: init, validate, plan and cost estimate, then wait for approval")
async def create_deployment(req: DeploymentCreate, db: Session = Depends(get_db)) -> DeploymentOut:
    if db.get(Workspace, req.workspace_id) is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    dep = Deployment(workspace_id=req.workspace_id, auto_approve=req.auto_approve)
    db.add(dep)
    db.commit()
    engine.start(dep.id)
    return _out(dep)


@router.get("", response_model=list[DeploymentOut])
def list_deployments(workspace_id: str | None = None, db: Session = Depends(get_db)) -> list[DeploymentOut]:
    q = select(Deployment).order_by(Deployment.created_at.desc())
    if workspace_id:
        q = q.where(Deployment.workspace_id == workspace_id)
    return [_out(d) for d in db.scalars(q)]


@router.get("/{deployment_id}", response_model=DeploymentOut)
def get_deployment(deployment_id: str, db: Session = Depends(get_db)) -> DeploymentOut:
    dep = _get(db, deployment_id)
    db.refresh(dep)
    return _out(dep)


@router.get("/{deployment_id}/logs", response_class=PlainTextResponse)
def get_logs(deployment_id: str, db: Session = Depends(get_db)) -> str:
    dep = _get(db, deployment_id)
    db.refresh(dep)
    return dep.logs


async def _transition(deployment_id: str, db: Session, action) -> DeploymentOut:
    _get(db, deployment_id)
    try:
        await action(deployment_id)
    except engine.InvalidTransition as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    db.expire_all()
    return _out(_get(db, deployment_id))


@router.post("/{deployment_id}/approve", response_model=DeploymentOut, summary="Approve the plan and apply it")
async def approve(deployment_id: str, db: Session = Depends(get_db)) -> DeploymentOut:
    return await _transition(deployment_id, db, engine.approve)


@router.post("/{deployment_id}/reject", response_model=DeploymentOut, summary="Reject the plan; nothing is applied")
async def reject(deployment_id: str, db: Session = Depends(get_db)) -> DeploymentOut:
    return await _transition(deployment_id, db, engine.reject)


@router.post("/{deployment_id}/destroy", response_model=DeploymentOut, summary="Destroy a successful deployment")
async def destroy(deployment_id: str, db: Session = Depends(get_db)) -> DeploymentOut:
    return await _transition(deployment_id, db, engine.destroy)
