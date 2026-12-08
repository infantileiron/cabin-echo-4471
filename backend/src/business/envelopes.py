from dataclasses import dataclass
from hashlib import sha256

import numpy as np
from sklearn.mixture import GaussianMixture
from sklearn.preprocessing import StandardScaler

SPEED_LEVELS = (720, 960, 1200)
SPEED_SLACK_RPM = 45


def speed_level(rpm):
    nearest = min(SPEED_LEVELS, key=lambda level: abs(level - rpm))
    return nearest if abs(nearest - rpm) <= SPEED_SLACK_RPM else None


def vector(row):
    return [row["radial_mm_s"], 60 * row["peak_hz"] / row["rpm"], row["sound_dba"]]


@dataclass
class Envelope:
    scaler: StandardScaler
    model: GaussianMixture
    cutoff: float
    detail: dict

    def log_density(self, row):
        return float(self.model.score_samples(self.scaler.transform([vector(row)]))[0])


def _batch_partition(rows):
    batches = sorted(
        {r["bench_batch"] for r in rows},
        key=lambda key: (sha256(key.encode()).digest(), key),
    )
    if len(batches) < 4:
        return [], []
    calibration = set(batches[::3])
    return (
        [r for r in rows if r["bench_batch"] not in calibration],
        [r for r in rows if r["bench_batch"] in calibration],
    )


def fit_envelope(rows, fraction):
    fitting, calibration = _batch_partition(rows)
    if len(fitting) < 20 or len(calibration) < 10:
        return None
    train = np.array([vector(r) for r in fitting])
    reference = np.array([vector(r) for r in calibration])
    scaler = StandardScaler().fit(train)
    model = GaussianMixture(
        n_components=2, random_state=5318, reg_covar=.001, n_init=3,
    ).fit(scaler.transform(train))
    if not model.converged_:
        return None
    cutoff = float(np.quantile(model.score_samples(scaler.transform(reference)), fraction))
    limits = np.quantile(reference, [.10, .90], axis=0)
    return Envelope(scaler, model, cutoff, {
        "train_rows": len(fitting), "calibration_rows": len(calibration),
        "calibration_batches": len({r["bench_batch"] for r in calibration}),
        "log_density_cutoff": round(cutoff, 4),
        "calibration_middle_80pct": {
            feature: np.round(limits[:, i], 4).tolist()
            for i, feature in enumerate(("radial_mm_s", "peak_to_shaft", "sound_dba"))
        },
    })
