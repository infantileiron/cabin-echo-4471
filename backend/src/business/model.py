from collections import Counter, defaultdict
from math import isfinite

from .disposition import classify
from .envelopes import fit_envelope, speed_level


def calculate(rows, options):
    fraction = options.get("tail_fraction", .10)
    if set(options) - {"tail_fraction"}:
        raise ValueError("只支持 tail_fraction 参数")
    if isinstance(fraction, bool) or not isinstance(fraction, (int, float)) or not isfinite(fraction) or not .03 <= fraction <= .30:
        raise ValueError("tail_fraction 须在 0.03 至 0.30 之间")
    if not 45 <= len(rows) <= 3200:
        raise ValueError("风机包络需要 45 至 3,200 条台架样本")
    history, candidates = defaultdict(list), []
    for row in sorted(rows, key=lambda r: r["case_id"]):
        if not (100 <= row["rpm"] <= 6000 and 0 <= row["radial_mm_s"] <= 30
                and 0 < row["peak_hz"] <= 800 and 20 <= row["sound_dba"] <= 125):
            raise ValueError(f"{row['case_id']} 台架读数超量程")
        speed = speed_level(row["rpm"])
        if row["cohort"] == "candidate":
            candidates.append(row)
        elif speed is not None:
            history[row["fan_family"], speed].append(row)
    if not candidates:
        raise ValueError("请提供待查运行记录")
    current_batches = {(row["fan_family"], row["bench_batch"]) for row in candidates}
    envelopes = {}
    for (family, speed), rows_at_speed in sorted(history.items()):
        reference = [row for row in rows_at_speed if (family, row["bench_batch"]) not in current_batches]
        envelope = fit_envelope(reference, fraction)
        if envelope:
            envelopes[family, speed] = envelope
    if not envelopes:
        raise ValueError("至少一个同规格同档位需要 4 个参考批、20 条拟合记录与 10 条校准记录")
    items = [classify(row, envelopes) for row in candidates]
    return {"metrics": {
        "tail_fraction": fraction,
        "envelopes": [dict(fan_family=family, speed_level_rpm=speed, **e.detail)
                      for (family, speed), e in envelopes.items()],
        "action_counts": dict(Counter(row["action"] for row in items)),
    }, "items": items}
