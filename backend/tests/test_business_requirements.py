"""业务需求回归测试：每台一行、方向拆分、本周复验位决策、
补正常参考批不改判、超量程单机隔离、2800 条/16 批复算预算。

这些测试只依赖纯业务层（``src.business``），不需要 PostgreSQL/Redis。
运行：``cd backend && python -m pytest tests -q``
"""

import os
import sys
import time
from random import Random

import pytest

BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_ROOT not in sys.path:
    sys.path.insert(0, BACKEND_ROOT)

from src.business.demo import rows as demo_rows  # noqa: E402
from src.business.disposition import out_of_range_fields  # noqa: E402
from src.business.model import calculate  # noqa: E402

SCENARIO_AS_OF = "2026-12-08"  # 任务场景中的“今天”（周二）


def test_seed_demo_one_row_per_unit_with_distinct_directions():
    result = calculate(demo_rows(), {"business_date": SCENARIO_AS_OF})
    items = result["items"]

    # 清单每台一行：7 个候选件 -> 7 行，case_id 唯一且与候选一一对应。
    assert len(items) == 7
    assert len({item["case_id"] for item in items}) == 7

    by_id = {item["case_id"]: item for item in items}
    shaft = by_id["CE-02"]
    no_load = by_id["CE-03"]

    # 空载与轴频不再混在“密度偏低”一个标签里。
    assert shaft["direction"] == "shaft_resonance"
    assert "轴频" in shaft["direction_label"]
    assert no_load["direction"] == "no_load_abnormal"
    assert "空载" in no_load["direction_label"]
    # 每行都带可执行的复验工具，避免复验员带错工具。
    assert shaft["tools"] and any("频谱" in tool or "轴频" in tool for tool in shaft["tools"])
    assert no_load["tools"] and any("转速" in tool for tool in no_load["tools"])


def test_weekly_slot_priority_chooses_wednesday_shaft_unit():
    result = calculate(demo_rows(), {"business_date": SCENARIO_AS_OF})
    plan = result["checklist"]
    by_id = {item["case_id"]: item for item in result["items"]}

    # 本周只有一个复验位：周三轴频台（逾期停驶）优先于周四空载台（逾期错过试运）。
    assert plan["selected_case_id"] == "CE-02"
    assert plan["runner_up_case_id"] == "CE-03"
    assert by_id["CE-02"]["this_week_first"] is True
    assert by_id["CE-02"]["week_priority"] == 1
    assert by_id["CE-02"]["due_date"] == "2026-12-09"  # 周三
    assert by_id["CE-03"]["this_week_first"] is False
    assert by_id["CE-03"]["week_priority"] == 2
    assert by_id["CE-03"]["due_date"] == "2026-12-10"  # 周四
    assert "周三" in plan["decision"] and "周四" in plan["decision"]
    assert "CE-02" in plan["decision"] and "CE-03" in plan["decision"]


def test_out_of_range_reading_isolates_only_that_unit():
    rows = demo_rows()
    # 一台读数超量程（径向 999 mm/s 超出 0..30 有效量程）。
    rows.append({
        "case_id": "CE-BAD-RANGE", "cohort": "candidate", "fan_family": "cage-a",
        "bench_batch": "BENCH-09", "rpm": 960, "radial_mm_s": 99.9,
        "peak_hz": 20.0, "sound_dba": 48.0,
    })
    # 参考批中混入一条坏读数：应被剔除而不是让整批复算失败。
    rows.append({
        "case_id": "H-BAD-HIST", "cohort": "history", "fan_family": "cage-a",
        "bench_batch": "REF-00", "rpm": 960, "radial_mm_s": 1.4,
        "peak_hz": 20.6, "sound_dba": 999.0,
    })

    bad = out_of_range_fields(rows[-1])
    assert "sound_dba" in bad

    result = calculate(rows, {"business_date": SCENARIO_AS_OF})
    by_id = {item["case_id"]: item for item in result["items"]}

    # 复算整体成功；超量程台只隔离自己。
    assert "CE-BAD-RANGE" in result["metrics"]["quarantined_units"]
    isolated = by_id["CE-BAD-RANGE"]
    assert isolated["direction"] == "range_exceeded"
    assert "隔离" in isolated["action"]
    # 其余每台照常出方向。
    for case_id in ("CE-01", "CE-02", "CE-03", "CE-04", "CE-05", "CE-06", "CE-07"):
        assert by_id[case_id]["direction"], case_id
    assert result["metrics"]["quarantined_history_rows"] >= 1


def _normal_history_rows(batches, rows_per_cell, seed):
    """生成与种子同分布的参考批历史行（批次标签 REF-00..REF-{batches-1}）。"""
    rng = Random(seed)
    out = []
    for family_idx, family in enumerate(("cage-a", "cage-b")):
        for rpm in (720, 960, 1200):
            for b in range(batches):
                batch = f"REF-{b:02d}"
                for i in range(rows_per_cell):
                    branch = i % 2
                    primary = 1.15 + 0.00065 * (rpm - 720) + 0.13 * family_idx
                    actual = rpm + rng.randint(-17, 16)
                    out.append({
                        "case_id": f"H-{family}-{rpm}-{b:02d}-{i:02d}",
                        "cohort": "history", "fan_family": family, "bench_batch": batch,
                        "rpm": actual,
                        "radial_mm_s": round(rng.gauss(primary + 0.52 * branch, .12), 3),
                        "peak_hz": round(actual / 60 * rng.gauss(1.29 + 0.43 * branch, .045), 3),
                        "sound_dba": round(rng.gauss(47 + 4.3 * branch + (rpm - 720) / 305, .85), 3),
                    })
    return out


def _story_candidates():
    return [
        {"case_id": "U-SHAFT", "cohort": "candidate", "fan_family": "cage-a",
         "bench_batch": "BENCH-W", "rpm": 958, "radial_mm_s": 2.18,
         "peak_hz": round(958 / 60 * 1.02, 3), "sound_dba": 50.6},
        {"case_id": "U-NOLOAD", "cohort": "candidate", "fan_family": "cage-b",
         "bench_batch": "BENCH-W", "rpm": 1204, "radial_mm_s": 2.05,
         "peak_hz": 14.0, "sound_dba": 70.0},
        {"case_id": "U-OK-A", "cohort": "candidate", "fan_family": "cage-a",
         "bench_batch": "BENCH-W", "rpm": 960, "radial_mm_s": 1.31,
         "peak_hz": 20.64, "sound_dba": 47.8},
        {"case_id": "U-OK-B", "cohort": "candidate", "fan_family": "cage-b",
         "bench_batch": "BENCH-W", "rpm": 729, "radial_mm_s": 1.30,
         "peak_hz": 15.68, "sound_dba": 47.4},
        {"case_id": "U-RANGE", "cohort": "candidate", "fan_family": "cage-a",
         "bench_batch": "BENCH-W", "rpm": 960, "radial_mm_s": 99.9,
         "peak_hz": 20.0, "sound_dba": 48.0},
    ]


def _build_reference_style_rows(batches=8, rows_per_cell=12, seed=7):
    """参考批 + 两台故事件 + 正常件 + 超量程件。"""
    return _normal_history_rows(batches, rows_per_cell, seed) + _story_candidates()


def _extra_normal_reference_batch():
    """补进的一个全新正常参考批 REF-08（独立随机流；原数据集逐行不变）。"""
    return [
        row for row in _normal_history_rows(batches=9, rows_per_cell=12, seed=99)
        if row["bench_batch"] == "REF-08"
    ]


def test_adding_normal_reference_batch_keeps_same_verdict():
    base = _build_reference_style_rows()
    supplemented = base + _extra_normal_reference_batch()

    first = calculate(base, {"business_date": SCENARIO_AS_OF})
    second = calculate(supplemented, {"business_date": SCENARIO_AS_OF})

    v1 = {i["case_id"]: (i["direction"], i["action"]) for i in first["items"]}
    v2 = {i["case_id"]: (i["direction"], i["action"]) for i in second["items"]}
    assert set(v1) == set(v2)
    for case_id in v1:
        assert v1[case_id] == v2[case_id], (case_id, v1[case_id], v2[case_id])
    assert first["checklist"]["selected_case_id"] == second["checklist"]["selected_case_id"] == "U-SHAFT"
    # 超量程台在两次复算中都只被隔离。
    assert v1["U-RANGE"][0] == v2["U-RANGE"][0] == "range_exceeded"


def test_invalid_option_rejected():
    with pytest.raises(ValueError):
        calculate(demo_rows(), {"tail_fraction": 0.9})
    with pytest.raises(ValueError):
        calculate(demo_rows(), {"unknown_option": 1})
    with pytest.raises(ValueError):
        calculate(demo_rows(), {"business_date": "not-a-date"})


def test_2800_rows_16_batches_recompute_within_8_seconds():
    # 2 规格 x 3 转速档 x 16 批 x 29 条 = 2784 参考 + 16 候选 = 2800。
    rows = _build_reference_style_rows(batches=16, rows_per_cell=29, seed=11)
    # 上述构造含 5 个候选；补足到 16 个候选（额外正常件）。
    for i in range(11):
        level = (720, 960, 1200)[i % 3]
        rows.append({
            "case_id": f"U-EXTRA-{i:02d}", "cohort": "candidate",
            "fan_family": "cage-a" if i % 2 == 0 else "cage-b", "bench_batch": "BENCH-W",
            "rpm": level + (i % 4), "radial_mm_s": round(1.30 + 0.03 * i, 3),
            "peak_hz": round((level + (i % 4)) / 60 * 1.29, 3),
            "sound_dba": round(47.5 + 0.3 * i, 2),
        })
    assert len(rows) == 2800
    assert len({r["bench_batch"] for r in rows if r["cohort"] == "history"}) == 16

    started = time.perf_counter()
    result = calculate(rows, {"business_date": SCENARIO_AS_OF})
    elapsed = time.perf_counter() - started
    assert elapsed <= 8.0, f"recompute took {elapsed:.2f}s"
    assert len(result["items"]) == 16
    assert result["metrics"]["unit_count"] == 16
    # 关键两台方向在大规模数据下依然正确且优先。
    by_id = {i["case_id"]: i for i in result["items"]}
    assert by_id["U-SHAFT"]["direction"] == "shaft_resonance"
    assert by_id["U-NOLOAD"]["direction"] == "no_load_abnormal"
    assert result["checklist"]["selected_case_id"] == "U-SHAFT"
