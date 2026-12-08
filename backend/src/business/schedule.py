"""本周唯一复验位的方向排序与派位决策。

业务场景（退回风机交接）：

* 轴频台：峰频贴近轴频、联合密度仅略低，**本周三前**不复验即停驶；
* 空载台：空载工况异常、联合密度尾低，**本周四前**不复验即错过试运；
* 本周只有一个复验位，两个截止日期只能保住一个。

决策只依赖清单行上的 ``direction`` 与可注入的 ``as_of`` 日期，
不访问数据库、不依赖时钟，便于复算与测试。排序规则：
先按截止日期（早者优先），再按逾期后果严重度（停驶重于错过试运）。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Iterable

WEEK_SLOTS = 1

# Monday=0 ... Sunday=6
WEEKDAY_LABELS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")

# 方向 -> 本周截止星期。轴频方向（含轴频附近、密度仅略低的边沿情形）
# 统一按周三的轴频台期限处理；空载异常按周四的试运期限处理。
DIRECTION_DEADLINE_WEEKDAY: dict[str, int] = {
    "shaft_resonance": 2,   # 周三
    "no_load_abnormal": 3,  # 周四
}

# 方向 -> 逾期后果（用于清单“写清方向”和排序说明）。
DIRECTION_CONSEQUENCE: dict[str, str] = {
    "shaft_resonance": "周三前不复验将停驶",
    "no_load_abnormal": "周四前不复验将错过试运",
}

# 同一截止日时的兜底严重度排序，数值越小越优先。
DIRECTION_SEVERITY_RANK: dict[str, int] = {
    "shaft_resonance": 0,  # 停驶
    "no_load_abnormal": 1,  # 错过试运
}

# 不需要占用本周复验位的方向及其清单注记。
NON_SLOT_NOTE: dict[str, str] = {
    "range_exceeded": "读数超量程，已只隔离本机，按计量核查流程处理",
    "vibration_limit": "径向振动超台架上限，已隔离并安排振动复验",
    "reference_gap": "缺同规格同档位参考批，先补参考批再划方向",
    "pass": "各项条件通过，交台架负责人复核试运，不占复验位",
}


def parse_business_date(value: Any) -> date:
    """解析 options 中的 business_date（YYYY-MM-DD）；缺省取当天。"""
    if value is None or value == "":
        return date.today()
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if not isinstance(value, str):
        raise ValueError("business_date 须为 YYYY-MM-DD 日期字符串")
    try:
        return date.fromisoformat(value.strip())
    except ValueError as error:
        raise ValueError("business_date 须为 YYYY-MM-DD 日期字符串") from error


def week_monday(as_of: date) -> date:
    return as_of - timedelta(days=as_of.weekday())


def deadline_for_direction(direction: str, as_of: date) -> date | None:
    weekday = DIRECTION_DEADLINE_WEEKDAY.get(direction)
    if weekday is None:
        return None
    return week_monday(as_of) + timedelta(days=weekday)


def weekday_label(day: date) -> str:
    return WEEKDAY_LABELS[day.weekday()]


def deadline_label(day: date) -> str:
    return f"{weekday_label(day)}（{day.isoformat()}）前"


def build_week_plan(items: Iterable[dict[str, Any]], as_of: date | None = None,
                    slots: int = WEEK_SLOTS) -> dict[str, Any]:
    """为每台清单行补排期字段，并给出本周先复验哪台的唯一决策。

    会原地给每个 item 增加：``due_date`` / ``deadline_label`` /
    ``deadline_consequence`` / ``week_priority`` / ``this_week_first`` /
    ``slot_note``。返回的 plan 含排序后的待复验单位与选中行。
    """
    if as_of is None:
        as_of = date.today()
    if isinstance(slots, bool) or not isinstance(slots, int) or not 1 <= slots <= 10:
        raise ValueError("week_slots 须为 1 至 10 的整数")

    rows = list(items)
    monday = week_monday(as_of)
    sunday = monday + timedelta(days=6)

    scheduled: list[dict[str, Any]] = []
    for row in rows:
        direction = row.get("direction")
        due = deadline_for_direction(direction, as_of)
        consequence = DIRECTION_CONSEQUENCE.get(direction)
        row["due_date"] = due.isoformat() if due is not None else None
        row["deadline_label"] = deadline_label(due) if due is not None else "无本周复验期限"
        row["deadline_consequence"] = consequence or ""
        row["week_priority"] = None
        row["this_week_first"] = False
        if due is not None:
            row["slot_note"] = "占用本周复验位（按截止日期排序）"
            scheduled.append(row)
        else:
            row["slot_note"] = NON_SLOT_NOTE.get(direction, "不占用本周复验位")

    # 截止早者优先；同日按后果严重度；再以 case_id 保证确定性。
    scheduled.sort(key=lambda row: (
        row["due_date"] or "9999-12-31",
        DIRECTION_SEVERITY_RANK.get(row.get("direction"), 9),
        str(row.get("case_id", "")),
    ))
    for rank, row in enumerate(scheduled, start=1):
        row["week_priority"] = rank
        row["this_week_first"] = rank <= slots

    selected = scheduled[0] if scheduled else None
    runner_up = scheduled[1] if len(scheduled) > 1 else None

    if selected is not None:
        decision = (
            f"本周 {slots} 个复验位先保 {selected['case_id']}"
            f"（{selected.get('direction_label', selected.get('direction'))}）："
            f"截止{selected['deadline_label']}，{selected['deadline_consequence']}。"
        )
        if runner_up is not None:
            decision += (
                f" {runner_up['case_id']}"
                f"（{runner_up.get('direction_label', runner_up.get('direction'))}）"
                f"截止{runner_up['deadline_label']}，{runner_up['deadline_consequence']}，"
                f"两个日期只能保一个，本周顺延并需另排复验位或申请窗口。"
            )
        rationale = (
            "按截止日期与逾期后果排序：周三（轴频台，逾期停驶）早于周四"
            "（空载台，逾期错过试运），唯一复验位分配给更早且后果更重的轴频台。"
        )
    else:
        decision = "本周没有带周三/周四期限的待复验台，无需分配复验位。"
        rationale = "清单中没有轴频方向或空载异常方向的待复验单位。"

    return {
        "as_of": as_of.isoformat(),
        "week_start": monday.isoformat(),
        "week_end": sunday.isoformat(),
        "week_label": f"{monday.isoformat()} ~ {sunday.isoformat()}",
        "slots": slots,
        "recheck_order": [
            {
                "case_id": row["case_id"],
                "direction": row.get("direction"),
                "direction_label": row.get("direction_label"),
                "week_priority": row["week_priority"],
                "due_date": row["due_date"],
                "deadline_label": row["deadline_label"],
                "consequence": row["deadline_consequence"],
                "this_week_first": row["this_week_first"],
            }
            for row in scheduled
        ],
        "selected_case_id": selected["case_id"] if selected else None,
        "selected_direction": selected.get("direction") if selected else None,
        "first_case_id": selected["case_id"] if selected else None,
        "runner_up_case_id": runner_up["case_id"] if runner_up else None,
        "decision": decision,
        "rationale": rationale,
    }


def choose_first_recheck(items: Iterable[dict[str, Any]], as_of: date | None = None,
                         slots: int = WEEK_SLOTS) -> dict[str, Any] | None:
    """便捷入口：只返回本周应先复验的那一行（无则 None）。"""
    plan = build_week_plan(items, as_of=as_of, slots=slots)
    for row in items:
        if row.get("case_id") == plan["selected_case_id"]:
            return row
    return None
