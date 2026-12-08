from collections import Counter, defaultdict
from math import isfinite

from .disposition import classify, out_of_range_fields, range_item
from .envelopes import fit_envelope, speed_level
from .schedule import build_week_plan, parse_business_date

ALLOWED_OPTIONS = {"tail_fraction", "business_date", "week_slots"}


def calculate(rows, options):
    fraction = options.get("tail_fraction", .10)
    unknown = set(options) - ALLOWED_OPTIONS
    if unknown:
        raise ValueError(f"不支持的参数：{', '.join(sorted(unknown))}；"
                         "仅支持 tail_fraction / business_date / week_slots")
    if isinstance(fraction, bool) or not isinstance(fraction, (int, float)) \
            or not isfinite(fraction) or not .03 <= fraction <= .30:
        raise ValueError("tail_fraction 须在 0.03 至 0.30 之间")
    business_date = parse_business_date(options.get("business_date"))
    slots = options.get("week_slots", 1)
    if isinstance(slots, bool) or not isinstance(slots, int) or not 1 <= slots <= 10:
        raise ValueError("week_slots 须为 1 至 10 的整数")
    if not 45 <= len(rows) <= 3200:
        raise ValueError("风机包络需要 45 至 3,200 条台架样本")

    history, candidates = defaultdict(list), []
    quarantined_items = []
    quarantined_history_rows = 0
    candidate_rows_all = []
    raw_candidate_count = 0

    for row in sorted(rows, key=lambda r: r["case_id"]):
        bad_fields = out_of_range_fields(row)
        if row["cohort"] == "candidate":
            raw_candidate_count += 1
            candidate_rows_all.append(row)
            if bad_fields:
                # 单台读数超量程：只隔离这一台，不中断整批复算。
                quarantined_items.append(range_item(row, bad_fields))
                continue
            candidates.append(row)
            continue
        if bad_fields:
            # 参考批中的坏读数不参与拟合，避免污染包络。
            quarantined_history_rows += 1
            continue
        speed = speed_level(row["rpm"])
        if speed is not None:
            history[row["fan_family"], speed].append(row)

    if raw_candidate_count == 0:
        raise ValueError("请提供待查运行记录")

    # 候选件自身批次不进入其参考包络（与台架批次归档口径一致）。
    current_batches = {(row["fan_family"], row["bench_batch"]) for row in candidate_rows_all}
    envelopes = {}
    for (family, speed), rows_at_speed in sorted(history.items()):
        reference = [row for row in rows_at_speed
                     if (family, row["bench_batch"]) not in current_batches]
        envelope = fit_envelope(reference, fraction)
        if envelope:
            envelopes[family, speed] = envelope
    if not envelopes:
        raise ValueError("至少一个同规格同档位需要 4 个参考批、20 条拟合记录与 10 条校准记录")

    items = [classify(row, envelopes) for row in candidates]
    items.extend(quarantined_items)
    items.sort(key=lambda item: item["case_id"])

    # 每台一行的清单排期：写清方向、本周截止与先复验哪台。
    week_plan = build_week_plan(items, as_of=business_date, slots=slots)

    metrics = {
        "tail_fraction": fraction,
        "business_date": business_date.isoformat(),
        "week_label": week_plan["week_label"],
        "weekly_slots": slots,
        "selected_first_case_id": week_plan["selected_case_id"],
        "envelopes": [dict(fan_family=family, speed_level_rpm=speed, **e.detail)
                      for (family, speed), e in envelopes.items()],
        "action_counts": dict(Counter(item["action"] for item in items)),
        "direction_counts": dict(Counter(item["direction"] for item in items)),
        "quarantined_units": [item["case_id"] for item in quarantined_items],
        "quarantined_history_rows": quarantined_history_rows,
        "unit_count": len(items),
    }
    checklist = {"date": business_date.isoformat(), **week_plan}
    return {"metrics": metrics, "items": items, "checklist": checklist}
