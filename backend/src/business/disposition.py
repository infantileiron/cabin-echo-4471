"""单台风机的方向判定与交接行构造。

判定顺序遵循业务方法：先应用台架振动上限与共振门槛，再按参考覆盖划派；
密度尾低时再用峰频相对轴频的对齐情况把“空载异常”和“轴频共振”拆开，
避免清单只写“密度偏低”把两类方向混为一行。

每条返回记录都保留旧字段（action/evidence/log_density/...），
并新增 ``direction`` / ``direction_label`` / ``tools``，
供每台一行的交接清单、CSV 导出与本周复验位排序使用。
"""

from math import isfinite

from .envelopes import peak_to_shaft_ratio, speed_level

LIMIT_MM_S = 3.20
RESONANCE_ABOVE_MM_S = 2.35
RESONANCE_RATIO_TOLERANCE = .08

# 传感器/数据有效性量程（与 CSV 导入及业务校验一致）。
MEASURE_RANGES = {
    "rpm": (100.0, 6000.0),
    "radial_mm_s": (0.0, 30.0),
    "peak_hz": (0.0, 800.0),
    "sound_dba": (20.0, 125.0),
}

DIRECTION_LABELS = {
    "range_exceeded": "读数超量程·单机隔离",
    "vibration_limit": "径向振动超台架上限·隔离复验",
    "shaft_resonance": "轴频共振方向·按轴频对齐复验",
    "no_load_abnormal": "空载异常方向·同档位复验两次",
    "reference_gap": "参考覆盖不足·补同规格同档位参考批",
    "pass": "联合包络通过·交台架负责人复核试运",
}

# 各方向复验应携带的工具，解决“复验员带错工具”。
DIRECTION_TOOLS = {
    "range_exceeded": ["量程核查表", "传感器校准件", "数据采集模块"],
    "vibration_limit": ["径向振动传感器", "振动校准器", "频谱分析仪"],
    "shaft_resonance": ["轴频/频谱分析仪", "径向振动加速度传感器", "转速表", "声级计"],
    "no_load_abnormal": ["空载工况转速表", "径向振动传感器", "声级计", "频谱分析仪"],
    "reference_gap": ["台架批次归档记录", "同规格参考批", "转速表"],
    "pass": ["常规巡检工具包", "声级计"],
}


def out_of_range_fields(row):
    """返回超出有效量程或非有限的字段名列表（空列表表示读数有效）。"""
    bad = []
    for field, (low, high) in MEASURE_RANGES.items():
        value = row.get(field)
        if value is None or not isinstance(value, (int, float)) or isinstance(value, bool) \
                or not isfinite(float(value)) or not (low <= float(value) <= high):
            bad.append(field)
    return bad


def _base_item(row, speed, ratio, density, direction, action, evidence):
    return {
        "case_id": row["case_id"],
        "fan_family": row["fan_family"],
        "bench_batch": row.get("bench_batch"),
        "rpm": row["rpm"],
        "speed_level_rpm": speed,
        "peak_to_shaft": round(ratio, 4) if isfinite(ratio) else None,
        "log_density": round(density, 4) if density is not None and isfinite(density) else None,
        "direction": direction,
        "direction_label": DIRECTION_LABELS[direction],
        "tools": list(DIRECTION_TOOLS[direction]),
        "action": action,
        "evidence": evidence,
    }


def range_item(row, bad_fields):
    """读数超量程的台：只构造这一台的隔离行，不影响其他台出方向。"""
    ratio = None
    try:
        ratio = peak_to_shaft_ratio(row)
    except (TypeError, ValueError, ZeroDivisionError):
        ratio = None
    speed = None
    try:
        speed = speed_level(row["rpm"])
    except (TypeError, ValueError):
        speed = None
    return _base_item(
        row, speed, ratio if ratio is not None else float("nan"), None,
        "range_exceeded",
        "隔离该台（读数超量程）",
        f"读数超出允许量程：{', '.join(bad_fields)}；仅隔离本机，其余台照常出方向",
    )


def classify(row, envelopes):
    speed = speed_level(row["rpm"])
    ratio = peak_to_shaft_ratio(row)
    envelope = envelopes.get((row["fan_family"], speed)) if speed is not None else None
    density = envelope.log_density(row) if envelope is not None else None

    # 1) 台架振动硬上限：先隔离。
    if row["radial_mm_s"] > LIMIT_MM_S:
        return _base_item(
            row, speed, ratio, density, "vibration_limit",
            "隔离并复验", "径向振动超过台架上限",
        )

    aligned = abs(ratio - 1) <= RESONANCE_RATIO_TOLERANCE

    # 2) 共振门槛：高振幅 + 峰频对齐轴频。
    if row["radial_mm_s"] >= RESONANCE_ABOVE_MM_S and aligned:
        return _base_item(
            row, speed, ratio, density, "shaft_resonance",
            "隔离并查轴频共振", "峰频靠近轴频且径向振动偏高",
        )

    # 3) 轴频附近方向：在已标定的同转速台阶上，峰频与轴频对齐本身就是
    #    独立方向证据——即使联合密度只略低于尾门线（补正常参考批后门线
    #    轻微移动也不应改判），也必须按轴频方向派复验，而不是混入“密度偏低”。
    if envelope is not None and aligned:
        if density is not None and density < envelope.cutoff:
            evidence = (
                f"峰频贴近轴频（峰频/轴频={ratio:.3f}），联合密度低于该档位尾门线"
                f"（{density:.3f} vs {envelope.cutoff:.3f}），按轴频方向同档复验并核对频谱对齐"
            )
        else:
            evidence = (
                f"峰频贴近轴频（峰频/轴频={ratio:.3f}），按轴频方向核对频谱对齐与振幅"
            )
        return _base_item(
            row, speed, ratio, density, "shaft_resonance",
            "轴频方向同档复验", evidence,
        )

    # 4) 参考覆盖：该规格/档位没有独立校准包络（含转速台阶超出标定范围）。
    if envelope is None:
        return _base_item(
            row, speed, ratio, density, "reference_gap",
            "补同规格同档位参考批", "该档位或规格没有独立校准包络",
        )

    # 5) 联合密度尾低且峰频不与轴频对齐：按空载异常方向补排两次同档复验，
    #    与轴频共振方向分开列行。
    if density < envelope.cutoff:
        return _base_item(
            row, speed, ratio, density, "no_load_abnormal",
            "同档位复验两次",
            "三维联合密度低于该档位独立参考尾限，峰频不与轴频对齐，按空载异常方向补排两次同档复验",
        )

    # 6) 全部条件通过。
    return _base_item(
        row, speed, ratio, density, "pass",
        "交台架负责人复核试运", "联合密度、振幅和峰频条件均通过",
    )
