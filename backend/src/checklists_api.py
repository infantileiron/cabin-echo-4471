"""每日交接清单接口。

* ``GET  /api/checklist?date=YYYY-MM-DD``        读取当天每台一行的清单；
* ``POST /api/checklist/{day}/units/{case_id}/submit``  复验员提交单机结果（reviewer）；
* ``POST /api/checklist/{day}/issue``            复核签发/发出清单（reviewer，权限不足 403）；
* ``GET  /api/checklist/{day}/export``           导出已发出的清单 CSV。

同一天重跑由数据库 ``(day, case_id)`` 唯一约束收敛为同一行；
两名复验员并发提交同一台由 ``unit_reviews`` 主键冲突保证只落一行。
"""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, ConfigDict, Field

from src.checklists import (
    issue_checklist,
    read_checklist,
    submit_unit_review,
)
from src.exports import as_csv
from src.security import identity, require_role
from src.storage import engine

router = APIRouter(prefix="/api/checklist", tags=["checklist"])


class UnitReviewInput(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)
    decision: str = Field(default="rechecked", min_length=1, max_length=40)
    note: str = Field(default="", max_length=500)


class IssueInput(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)
    note: str = Field(default="", max_length=500)


def parse_day(day: str) -> date:
    try:
        return date.fromisoformat(day)
    except (ValueError, TypeError):
        raise HTTPException(422, "date 路径须为 YYYY-MM-DD") from None


@router.get("")
def get_checklist(date: str | None = None, actor=Depends(identity)):
    day = parse_day(date) if date else date.today()
    with engine.connect() as conn:
        return read_checklist(conn, day)


@router.post("/{day}/units/{case_id}/submit", status_code=201)
def submit_unit(
    payload: UnitReviewInput,
    day: str = Path(min_length=8, max_length=10),
    case_id: str = Path(min_length=1, max_length=150),
    actor=Depends(require_role("reviewer")),
):
    day_value = parse_day(day)
    with engine.begin() as conn:
        from src.checklists import get_checklist_row
        if get_checklist_row(conn, day_value, case_id) is None:
            raise HTTPException(404, f"清单中没有 {case_id}（{day}）这一台")
        review = submit_unit_review(
            conn, day_value, case_id, actor["email"], payload.decision, payload.note)
        if review is None:
            raise HTTPException(409, "该台当天已有复验提交，清单只保留一行")
    return {"day": day_value.isoformat(), "case_id": case_id, "submission": review,
            "row_count": 1}


@router.post("/{day}/issue")
def issue_day(
    payload: IssueInput | None = None,
    day: str = Path(min_length=8, max_length=10),
    actor=Depends(require_role("reviewer")),
):
    day_value = parse_day(day)
    note = payload.note if payload is not None else ""
    with engine.begin() as conn:
        checklist = issue_checklist(conn, day_value, actor["email"], note)
    if checklist is None:
        raise HTTPException(409, "当天清单尚未生成或没有任何清单行，无法发出")
    return {"issued": True, "checklist": checklist}


@router.get("/{day}/export")
def export_day(day: str = Path(min_length=8, max_length=10), actor=Depends(identity)):
    day_value = parse_day(day)
    with engine.connect() as conn:
        checklist = read_checklist(conn, day_value)
    if not checklist["exists"]:
        raise HTTPException(404, f"没有 {day} 的清单")
    if checklist["issue"]["status"] != "issued":
        raise HTTPException(409, "清单复核签发后才可导出发出")
    return as_csv(checklist["rows"], f"checklist-{day}.csv")
