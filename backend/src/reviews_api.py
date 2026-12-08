from fastapi import APIRouter, Depends, HTTPException

from src.business.profile import PROFILE
from src.checklists import materialize_run_checklist, read_checklist
from src.contracts import ReviewInput
from src.exports import as_csv
from src.reviews import decide, read_review
from src.runs_api import require_run
from src.security import identity, require_role
from src.settings import JWT_ISSUER
from src.storage import engine

router = APIRouter(prefix="/api/plans")


@router.get("/{run_id}")
def plan(run_id: str, actor=Depends(identity)):
    with engine.connect() as conn:
        run = require_run(conn, run_id, succeeded=True)
        review = read_review(conn, run_id)
    result = run["result"] or {}
    return {"run_id": run_id, "project": PROFILE["title"], "review": review,
            "metrics": result.get("metrics"), "checklist": result.get("checklist"),
            "items": result["items"]}


@router.post("/{run_id}/checklist", status_code=201)
def publish_checklist(run_id: str, actor=Depends(require_role("analyst"))):
    """把一次成功计算的每台一行清单幂等写入当天清单（同日重跑不新增行）。"""
    with engine.begin() as conn:
        run = require_run(conn, run_id, succeeded=True)
        day, row_count = materialize_run_checklist(conn, run, run["result"])
        checklist = read_checklist(conn, day)
    return {"day": day.isoformat(), "rows": row_count, "checklist": checklist}


@router.post("/{run_id}/review", status_code=201)
def review_plan(run_id: str, payload: ReviewInput, actor=Depends(require_role("reviewer"))):
    with engine.begin() as conn:
        require_run(conn, run_id, succeeded=True)
        review = decide(conn, run_id, actor["email"], payload.decision, payload.note)
        if review is None:
            raise HTTPException(409, "The plan already has a recorded decision; submit a new run")
    return review


@router.get("/{run_id}/export")
def export_plan(run_id: str, actor=Depends(identity)):
    with engine.connect() as conn:
        run = require_run(conn, run_id, succeeded=True)
        review = read_review(conn, run_id)
    if review is None or review["decision"] != "approved":
        raise HTTPException(409, "Approval is required before handoff")
    return as_csv(run["result"]["items"], f"{JWT_ISSUER}-{run_id[:8]}.csv")
