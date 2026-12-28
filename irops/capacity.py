"""Airport throughput during the storm, measured from the other carriers (exogenous to Carrier A).

ratio[a, h]  = operated / scheduled movements of all OTHER carriers at airport a around hour h (3 h window)
cap_A[a, h]  = ceil(ratio[a, h] * peak_A[a]),  peak_A = Carrier A's busiest scheduled hour at a on normal days

The planner sees the true value up to `forecast_exact` ahead (an ATC programme is usually published a few hours
out) and assumes the current ratio persists beyond that. Execution always uses the true value.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


class Capacity:
    def __init__(self, movements: pd.DataFrame, airports: list[str], hour0: int, hour1: int,
                 baseline_hours: tuple[int, int], min_movements: int = 6):
        self.airports = airports
        self.idx = {a: i for i, a in enumerate(airports)}
        self.hour0, self.hour1 = hour0, hour1
        n_h = hour1 - hour0
        m = movements[movements.airport.isin(self.idx)]
        grid = lambda col, mm: _grid(mm, col, self.idx, hour0, n_h)  # noqa: E731
        w = m[(m.hour >= hour0 - 1) & (m.hour < hour1 + 1)]
        so, ao = grid("sched_other", w), grid("actual_other", w)
        k = np.ones(3)
        so3 = np.apply_along_axis(lambda r: np.convolve(r, k, "same"), 1, so)
        ao3 = np.apply_along_axis(lambda r: np.convolve(r, k, "same"), 1, ao)
        # Daily fallback where other carriers are too thin hour by hour.
        days = np.arange(n_h) // 24
        ratio = np.ones_like(so3)
        for i in range(len(airports)):
            for dd in np.unique(days):
                sl = days == dd
                s_day, a_day = so[i, sl].sum(), ao[i, sl].sum()
                ratio[i, sl] = min(1.0, a_day / s_day) if s_day >= 20 else 1.0
        dense = so3 >= min_movements
        ratio[dense] = np.clip(ao3[dense] / so3[dense], 0.0, 1.0)
        self.ratio = ratio
        b = m[(m.hour >= baseline_hours[0]) & (m.hour < baseline_hours[1])]
        peak = b.groupby("airport").sched_a.max().reindex(airports).fillna(0).to_numpy()
        self.peak = np.maximum(peak, 2)
        self.cap = np.ceil(ratio * self.peak[:, None]).astype(int)

    def true(self, a: int, hour: int) -> int:
        h = hour - self.hour0
        return int(self.cap[a, h]) if 0 <= h < self.cap.shape[1] else int(self.peak[a])

    def forecast(self, a: int, hour: int, now_min: int, exact_min: int) -> int:
        if hour * 60 < now_min + exact_min:
            return self.true(a, hour)
        h_now = min(max(now_min // 60 - self.hour0, 0), self.cap.shape[1] - 1)
        return int(np.ceil(self.ratio[a, h_now] * self.peak[a]))


def _grid(m: pd.DataFrame, col: str, idx: dict, hour0: int, n_h: int) -> np.ndarray:
    g = np.zeros((len(idx), n_h))
    mm = m[(m.hour >= hour0) & (m.hour < hour0 + n_h)]
    np.add.at(g, (mm.airport.map(idx).to_numpy(), (mm.hour - hour0).to_numpy()), mm[col].to_numpy())
    return g
