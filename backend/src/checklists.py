"""每日交接清单的持久化与并发安全写入。

不变量（对应交接要求）：

* 清单每台一行：``checklist_rows`` 以 ``(day, case_id)`` 为主键，
  同一天任意次重跑都走 ``ON CONFLICT DO UPDATE``，不会新增重复行；
* 两名复验员同时提交同一台：``unit_reviews`` 以 ``(day, case_id)``
  为主键并 ``ON CONFLICT DO NOTHING RETURNING``，数据库唯一约束保证只有一行；
* 发出（签发）清单是复核权限动作，由 API 层 ``require_role("reviewer")`` 把关，
  本模块只负责记录签发状态与审计。
"""

from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    Table,
    func,
    select,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.audit import record
from src.datasets import datasets
from src.runs import runs
from src.storage import metadata

checklist_days = Table(
    "checklist_days", metadata,
    Column("day", Date, primary_key=True),
    Column("run_id", String(32), ForeignKey(runs.c.id), nullable=True),
    Column("dataset_id", String(32), ForeignKey(datasets.c.id), nullable=True),
    Column("status", String(20), nullable=False, server_default="draft"),  # draft / issued
    Column("selected_case_id", String(150)),
    Column("week_plan", JSON),
    Column("issued_by", String(150)),
    Column("issued_at", DateTime(timezone=True)),
    Column("issue_note", String(500)),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(),
           onupdate=func.now(), nullable=False),
)

checklist_rows = Table(
    "checklist_rows", metadata,
    Column("day", Date, ForeignKey(checklist_days.c.day), primary_key=True),
    Column("case_id", String(150), primary_key=True),
    Column("run_id", String(32)),
    Column("fan_family", String(150)),
    Column("rpm", Float),
    Column("speed_level_rpm", Integer, nullable=True),
    Column("peak_to_shaft", Float, nullable=True),
    Column("log_density", Float, nullable=True),
    Column("direction", String(40), nullable=False),
    Column("direction_label", String(120), nullable=False),
    Column("tools", JSON, nullable=False),
    Column("action", String(120), nullable=False),
    Column("evidence", String(500)),
    Column("week_priority", Integer, nullable=True),
    Column("this_week_first", Boolean, nullable=False, server_default="false"),
    Column("due_date", Date, nullable=True),
    Column("deadline_label", String(120)),
    Column("deadline_consequence", String(200)),
    Column("slot_note", String(300)),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(),
           onupdate=func.now(), nullable=False),
)

unit_reviews = Table(
    "unit_reviews", metadata,
    Column("day", Date, primary_key=True),
    Column("case_id", String(150), primary_key=True),
    Column("reviewer", String(150), nullable=False),
    Column("decision", String(40), nullable=False),
    Column("note", String(500), nullable=False, server_default=""),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
)

_ROW_COLUMNS = [
    "run_id", "fan_family", "rpm", "speed_level_rpm", "peak_to_shaft", "log_density",
    "direction", "direction_label", "tools", "action", "evidence", "week_priority",
    "this_week_first", "due_date", "deadline_label", "deadline_consequence", "slot_note",
]


def _as_date(value):
    if value is None or isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def materialize_run_checklist(conn, job, result):
    """把一次成功 run 的 items 幂等写入当天清单。

    同一天重跑（或多个 run）对同一 ``(day, case_id)`` 只更新不新增；
    返回写入的清单行数。
    """
    checklist = result.get("checklist") or {}
    day = _as_date(checklist.get("date") or result["metrics"].get("business_date"))
    if day is None:
        raise ValueError("calculation result missing checklist date")
    week_plan = {key: value for key, value in checklist.items() if key != "rows"}
    items = result["items"]

    day_stmt = pg_insert(checklist_days).values(
        day=day,
        run_id=job["id"],
        dataset_id=job["dataset_id"],
        status="draft",
        selected_case_id=week_plan.get("selected_case_id"),
        week_plan=week_plan,
    )
    conn.execute(day_stmt.on_conflict_do_update(
        index_elements=[checklist_days.c.day],
        set_={
            "run_id": day_stmt.excluded.run_id,
            "dataset_id": day_stmt.excluded.dataset_id,
            "selected_case_id": day_stmt.excluded.selected_case_id,
            "week_plan": day_stmt.excluded.week_plan,
            "updated_at": func.now(),
        },
    ))

    for item in items:
        values = {
            "day": day,
            "case_id": item["case_id"],
            "run_id": job["id"],
            "fan_family": item.get("fan_family"),
            "rpm": item.get("rpm"),
            "speed_level_rpm": item.get("speed_level_rpm"),
            "peak_to_shaft": item.get("peak_to_shaft"),
            "log_density": item.get("log_density"),
            "direction": item["direction"],
            "direction_label": item["direction_label"],
            "tools": item.get("tools", []),
            "action": item["action"],
            "evidence": item.get("evidence"),
            "week_priority": item.get("week_priority"),
            "this_week_first": bool(item.get("this_week_first")),
            "due_date": _as_date(item.get("due_date")),
            "deadline_label": item.get("deadline_label"),
            "deadline_consequence": item.get("deadline_consequence"),
            "slot_note": item.get("slot_note"),
        }
        row_stmt = pg_insert(checklist_rows).values(**values)
        conn.execute(row_stmt.on_conflict_do_update(
            index_elements=[checklist_rows.c.day, checklist_rows.c.case_id],
            set_={column: row_stmt.excluded[column] for column in _ROW_COLUMNS}
                  | {"updated_at": func.now()},
        ))
    return day, len(items)


def get_day_header(conn, day):
    return conn.execute(select(checklist_days).where(checklist_days.c.day == day)
                        ).mappings().one_or_none()


def get_checklist_row(conn, day, case_id):
    return conn.execute(
        select(checklist_rows).where(
            checklist_rows.c.day == day, checklist_rows.c.case_id == case_id)
    ).mappings().one_or_none()


def read_checklist(conn, day):
    header = get_day_header(conn, day)
    if header is None:
        return {"date": day.isoformat(), "exists": False, "issue": None,
                "week_plan": None, "rows": []}
    row_records = conn.execute(
        select(checklist_rows).where(checklist_rows.c.day == day).order_by(
            checklist_rows.c.this_week_first.desc(),
            checklist_rows.c.week_priority.asc().nulls_last(),
            checklist_rows.c.direction.asc(),
            checklist_rows.c.case_id.asc(),
        )
    ).mappings().all()
    review_records = conn.execute(
        select(unit_reviews).where(unit_reviews.c.day == day)
    ).mappings().all()
    reviews_by_case = {}
    for review in review_records:
        review_dict = dict(review)
        if isinstance(review_dict.get("day"), date):
            review_dict["day"] = review_dict["day"].isoformat()
        if isinstance(review_dict.get("created_at"), datetime):
            review_dict["created_at"] = review_dict["created_at"].isoformat()
        reviews_by_case[review["case_id"]] = review_dict

    rows = []
    for record in row_records:
        row = dict(record)
        row["day"] = row["day"].isoformat() if isinstance(row["day"], date) else row["day"]
        row["due_date"] = row["due_date"].isoformat() if isinstance(row["due_date"], date) \
            else row["due_date"]
        row["created_at"] = row["created_at"].isoformat() if row.get("created_at") else None
        row["updated_at"] = row["updated_at"].isoformat() if row.get("updated_at") else None
        row["submission"] = reviews_by_case.get(row["case_id"])
        rows.append(row)

    header_dict = dict(header)
    for key in ("issued_at", "created_at", "updated_at"):
        if isinstance(header_dict.get(key), datetime):
            header_dict[key] = header_dict[key].isoformat()
    return {
        "date": day.isoformat(),
        "exists": True,
        "issue": {
            "status": header_dict["status"],
            "issued_by": header_dict.get("issued_by"),
            "issued_at": header_dict.get("issued_at"),
            "issue_note": header_dict.get("issue_note"),
        },
        "selected_case_id": header_dict.get("selected_case_id"),
        "week_plan": header_dict.get("week_plan"),
        "rows": rows,
    }


def submit_unit_review(conn, day, case_id, actor, decision, note):
    """提交一台的复验结果。并发时只有一个事务能插入成功，其余返回 None。"""
    statement = pg_insert(unit_reviews).values(
        day=day, case_id=case_id, reviewer=actor, decision=decision, note=note or "",
    )
    saved = conn.execute(statement.on_conflict_do_nothing(
        index_elements=[unit_reviews.c.day, unit_reviews.c.case_id]
    ).returning(unit_reviews)).mappings().one_or_none()
    if saved is not None:
        record(conn, actor, "unit_review_submitted", f"{day.isoformat()}:{case_id}")
        result = dict(saved)
        if isinstance(result.get("day"), date):
            result["day"] = result["day"].isoformat()
        if isinstance(result.get("created_at"), datetime):
            result["created_at"] = result["created_at"].isoformat()
        return result
    return None


def issue_checklist(conn, day, actor, note):
    header = get_day_header(conn, day)
    if header is None:
        return None
    row_count = conn.execute(
        select(func.count()).select_from(checklist_rows).where(checklist_rows.c.day == day)
    ).scalar_one()
    if not row_count:
        return None
    conn.execute(checklist_days.update().where(checklist_days.c.day == day).values(
        status="issued", issued_by=actor, issued_at=func.now(), issue_note=note or "",
    ))
    record(conn, actor, "checklist_issued", day.isoformat())
    return read_checklist(conn, day)
