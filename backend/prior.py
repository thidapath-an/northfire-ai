"""Prior-shift correction for classifiers trained on balanced samples.

Training uses about as many burned as unburned points, so a classifier's posterior P(burned | x)
assumes a burned prevalence near the training share. In the landscape only a few percent burns, and
a 0.5 threshold then maps far too much as burned (seen in the 2023-2025 interpretation: user's
accuracy for burned 0.27-0.41). Following Saerens, Latinne & Decaestecker (2002, Neural Computation
14:21-41), the prevalence in the province is estimated by EM from the posteriors on the province-wide
random (probability) sample, which needs no labels, and the posteriors are re-weighted to it. A pixel
is mapped burned when its adjusted posterior is at least 0.5, i.e. when the raw posterior reaches the
threshold returned here. The independent interpretation sample then tests whether this worked.
"""
from __future__ import annotations

import numpy as np


def adjust(p, pi_train: float, pi_new: float):
    p = np.clip(np.asarray(p, float), 1e-6, 1 - 1e-6)
    a = p * pi_new / pi_train
    b = (1 - p) * (1 - pi_new) / (1 - pi_train)
    return a / (a + b)


def em_prevalence(p, pi_train: float, iters: int = 200, tol: float = 1e-6) -> float:
    """Burned prevalence of the population the sample p was drawn from (Saerens et al. 2002)."""
    p = np.asarray(p, float)
    if p.size == 0:
        return pi_train
    pi = pi_train
    for _ in range(iters):
        new = float(np.mean(adjust(p, pi_train, pi)))
        if abs(new - pi) < tol:
            return new
        pi = new
    return pi


def threshold(pi_train: float, pi_new: float) -> float:
    """Raw-posterior threshold at which the adjusted posterior equals 0.5."""
    pi_new = min(max(pi_new, 1e-4), 1 - 1e-4)
    return pi_train * (1 - pi_new) / (pi_train * (1 - pi_new) + pi_new * (1 - pi_train))


PREV_LO_X, PREV_HI_X = 1.0, 2.5


def robust_threshold(p_rnd, pi_train: float, scar_share: float | None):
    """EM prevalence, kept inside what the image can support, and turned into a threshold.

    EM on Earth Engine posteriors is not reliable: random-forest and CART 'probabilities' are vote or
    leaf fractions, many exactly 0 or 1, and EM can run to a prevalence of 0 (empty map, run of Dec
    2026) or 1. So the estimate is bounded by the evidence in the image: at least half the share with a
    visible scar (RBR >= 0.10) times PREV_LO_X and at most that share times PREV_HI_X. The
    threshold is then the random-sample quantile that maps exactly that share, so it can never be
    0 or 1. Returns (pi, threshold, pi_em, bounded)."""
    p = np.asarray(p_rnd, float)
    p = p[np.isfinite(p)]
    if p.size == 0:
        return None, 0.5, None, False
    q = float(np.mean(p >= 0.5))
    pi_em = em_prevalence(p, pi_train)
    s = scar_share if scar_share is not None and np.isfinite(scar_share) else q
    # Bounds from the 2023-2025 blind interpretation (Chiang Rai + Phayao, March): the area-adjusted
    # burned share was 1.4-2.1 x the share with a visible scar, so the estimate is kept within
    # [1, 2.5] x the scar share. (Fitted on those periods: re-check against each new interpretation.)
    lo = max(0.002, PREV_LO_X * s)
    hi = max(lo, PREV_HI_X * s)
    bounded = not (np.isfinite(pi_em) and lo <= pi_em <= hi)
    pi = float(min(max(pi_em if np.isfinite(pi_em) else s, lo), hi))
    t = float(np.quantile(p, 1 - pi))
    t = min(max(t, 0.02), 0.98)
    return pi, t, float(pi_em), bounded
