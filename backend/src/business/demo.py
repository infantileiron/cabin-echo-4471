from random import Random


def rows():
    rng = Random(5318)
    out = []
    for family_idx, family in enumerate(("cage-a", "cage-b")):
        for rpm in (720, 960, 1200):
            for batch in range(6):
                for i in range(10):
                    wind_branch = i % 2
                    primary = 1.15 + 0.00065 * (rpm - 720) + 0.13 * family_idx
                    actual = rpm + rng.randint(-17, 16)
                    out.append(_row(
                        f"CH-{family}-{rpm}-{batch}-{i:02d}", "history", family,
                        f"REF-{batch:02d}", actual,
                        round(rng.gauss(primary + 0.52 * wind_branch, .12), 3),
                        round(actual / 60 * rng.gauss(1.29 + 0.43 * wind_branch, .045), 3),
                        round(rng.gauss(47 + 4.3 * wind_branch + (rpm - 720) / 305, .85), 3),
                    ))
    for i, (family, rpm, velocity, hz, dba) in enumerate([
        ("cage-a", 960, 1.31, 20.7, 47.7),
        ("cage-a", 954, 2.70, 15.9, 55.0),
        ("cage-b", 1204, 2.05, 14.0, 70.0),
        ("cage-b", 729, 1.30, 15.68, 47.4),
        ("slim-z", 960, 1.50, 23.0, 51.0),
        ("cage-a", 722, 3.50, 21.0, 67.0),
        ("cage-a", 1750, 1.40, 29.0, 52.0),
    ], 1):
        out.append(_row(f"CE-{i:02d}", "candidate", family, "BENCH-09", rpm, velocity, hz, dba))
    return out


def _row(case_id, cohort, family, batch, rpm, velocity, hz, dba):
    return {
        "case_id": case_id, "cohort": cohort, "fan_family": family, "bench_batch": batch,
        "rpm": rpm, "radial_mm_s": velocity, "peak_hz": hz, "sound_dba": dba,
    }
