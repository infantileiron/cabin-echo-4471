from dataclasses import dataclass
from hashlib import sha256

import numpy as np
from sklearn.mixture import GaussianMixture
from sklearn.preprocessing import StandardScaler

SPEED_LEVELS = (720, 960, 1200)
SPEED_SLACK_RPM = 45

# 批次角色稳定划分：约 1/3 批次作独立校准，2/3 作拟合。
# 角色由批次 ID 的哈希决定，新增“正常参考批”不会改变任何已有批次的角色，
# 从而保证补批后同一台的拟合/门线口径不发生位置漂移。
CALIBRATION_HASH_MOD = 3
MIN_BATCHES = 4
MIN_FIT_ROWS = 20
MIN_CALIBRATION_ROWS = 10


def speed_level(rpm):
    nearest = min(SPEED_LEVELS, key=lambda level: abs(level - rpm))
    return nearest if abs(nearest - rpm) <= SPEED_SLACK_RPM else None


def vector(row):
    return [row["radial_mm_s"], 60 * row["peak_hz"] / row["rpm"], row["sound_dba"]]


def peak_to_shaft_ratio(row):
    return (60 * row["peak_hz"]) / row["rpm"]


@dataclass
class Envelope:
    scaler: StandardScaler
    model: GaussianMixture
    cutoff: float
    detail: dict
    radial_q90: float | None = None

    def log_density(self, row):
        return float(self.model.score_samples(self.scaler.transform([vector(row)]))[0])


def batch_role(batch):
    """返回批次的稳定角色：'calibration' 或 'fit'。"""
    digest = sha256(str(batch).encode("utf-8")).hexdigest()
    return "calibration" if int(digest[:12], 16) % CALIBRATION_HASH_MOD == 0 else "fit"


def _batch_partition(rows):
    batches = sorted({r["bench_batch"] for r in rows}, key=str)
    if len(batches) < MIN_BATCHES:
        return [], []
    calibration_batches = {b for b in batches if batch_role(b) == "calibration"}
    fitting = [r for r in rows if r["bench_batch"] not in calibration_batches]
    calibration = [r for r in rows if r["bench_batch"] in calibration_batches]
    return fitting, calibration


def fit_envelope(rows, fraction):
    fitting, calibration = _batch_partition(rows)
    if len(fitting) < MIN_FIT_ROWS or len(calibration) < MIN_CALIBRATION_ROWS:
        return None
    train = np.array([vector(r) for r in fitting], dtype=float)
    reference = np.array([vector(r) for r in calibration], dtype=float)
    scaler = StandardScaler().fit(train)
    model = GaussianMixture(
        n_components=2, random_state=5318, reg_covar=.001, n_init=3,
    ).fit(scaler.transform(train))
    if not model.converged_:
        return None
    scored_reference = model.score_samples(scaler.transform(reference))
    cutoff = float(np.quantile(scored_reference, fraction))
    limits = np.quantile(reference, [.10, .90], axis=0)
    radial_q90 = float(limits[1, 0])
    return Envelope(scaler, model, cutoff, {
        "train_rows": len(fitting), "calibration_rows": len(calibration),
        "train_batches": len({r["bench_batch"] for r in fitting}),
        "calibration_batches": len({r["bench_batch"] for r in calibration}),
        "partition": "stable_hash_roles",
        "log_density_cutoff": round(cutoff, 4),
        "calibration_middle_80pct": {
            feature: np.round(limits[:, i], 4).tolist()
            for i, feature in enumerate(("radial_mm_s", "peak_to_shaft", "sound_dba"))
        },
    }, radial_q90=radial_q90)
