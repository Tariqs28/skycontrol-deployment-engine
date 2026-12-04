from fastapi import APIRouter, File, HTTPException, UploadFile

from ...schemas import ParseRequest, ParseResponse
from ...services.terraform_parser import TerraformParseError, deployment_order, parse_terraform

router = APIRouter(prefix="/parse", tags=["parse"])

MAX_UPLOAD_BYTES = 1_000_000


def _parse(content: str, variables: dict | None = None) -> ParseResponse:
    try:
        config = parse_terraform(content, variables)
        return ParseResponse(**config.to_dict(), deployment_order=deployment_order(config.resources))
    except TerraformParseError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/config", response_model=ParseResponse, summary="Parse Terraform configuration text")
def parse_config(req: ParseRequest) -> ParseResponse:
    return _parse(req.content, req.variables)


@router.post("/upload", response_model=ParseResponse, summary="Parse an uploaded .tf file")
async def parse_upload(file: UploadFile = File(...)) -> ParseResponse:
    if not (file.filename or "").endswith(".tf"):
        raise HTTPException(status_code=400, detail="Upload a .tf file")
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File too large (max 1 MB)")
    return _parse(data.decode("utf-8", errors="replace"))
