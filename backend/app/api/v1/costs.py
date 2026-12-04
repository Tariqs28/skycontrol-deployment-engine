from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ...db import Workspace, get_db
from ...schemas import CostRequest
from ...services.cost_estimator import estimate_costs
from ...services.deployment_engine import read_config
from ...services.terraform_parser import TerraformParseError, parse_terraform

router = APIRouter(prefix="/costs", tags=["costs"])


@router.post("/estimate", summary="Estimate monthly cost before deploying")
def estimate(req: CostRequest, db: Session = Depends(get_db)) -> dict:
    variables = dict(req.variables)
    if req.content:
        content = req.content
    elif req.workspace_id:
        ws = db.get(Workspace, req.workspace_id)
        if ws is None:
            raise HTTPException(status_code=404, detail="Workspace not found")
        content = read_config(ws.id)
        variables = {**ws.variables, **variables}
    else:
        raise HTTPException(status_code=422, detail="Provide 'content' or 'workspace_id'")
    try:
        return estimate_costs(parse_terraform(content, variables))
    except TerraformParseError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
