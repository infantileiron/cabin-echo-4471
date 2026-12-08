from .envelopes import speed_level

LIMIT_MM_S = 3.20
RESONANCE_ABOVE_MM_S = 2.35
RESONANCE_RATIO_TOLERANCE = .08


def classify(row, envelopes):
    speed = speed_level(row["rpm"])
    ratio = (60 * row["peak_hz"]) / row["rpm"]
    envelope = envelopes.get((row["fan_family"], speed))
    density = envelope.log_density(row) if envelope else None
    if row["radial_mm_s"] > LIMIT_MM_S:
        action, evidence = "隔离并复验", "径向振动超过台架上限"
    elif row["radial_mm_s"] >= RESONANCE_ABOVE_MM_S and abs(ratio - 1) <= RESONANCE_RATIO_TOLERANCE:
        action, evidence = "隔离并查轴频共振", "峰频靠近轴频且径向振动偏高"
    elif envelope is None:
        action, evidence = "补同规格同档位参考批", "该档位或规格没有独立校准包络"
    elif density < envelope.cutoff:
        action, evidence = "同档位复验两次", "三维联合密度低于该档位独立参考尾限"
    else:
        action, evidence = "交台架负责人复核试运", "联合密度、振幅和峰频条件均通过"
    return {
        "case_id": row["case_id"], "fan_family": row["fan_family"], "rpm": row["rpm"],
        "speed_level_rpm": speed, "peak_to_shaft": round(ratio, 4),
        "log_density": round(density, 4) if density is not None else None,
        "action": action, "evidence": evidence,
    }
