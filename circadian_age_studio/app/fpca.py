"""Functional principal component analysis of 24 h activity curves.

Mirrors the paper's procedure (Methods, fPCA paragraph): 5-minute epochs
(288 per day) are projected onto a Fourier basis with nine terms and the
smoothed functions are decomposed by eigen-analysis of their covariance.

Because the Fourier basis used here is orthonormal on [0, 24 h), functional
PCA of the basis-expanded curves is exactly the PCA of their coefficient
vectors (the Gram matrix is the identity) - the same result scikit-fda's
``FPCA`` gives for an ``FDataBasis`` with an orthonormal basis and no
roughness penalty.  Implemented in NumPy to keep the add-on light.

IMPORTANT: components estimated here are *personal* (day-to-day variation of
one person).  They are not the population components of the paper, whose
eigenfunctions were not published, so personal scores are not comparable to
the published odds ratios.
"""
from __future__ import annotations

import numpy as np

T_HOURS = 24.0


def fourier_basis(t_hours: np.ndarray, n_basis: int = 9, period: float = T_HOURS) -> np.ndarray:
    """Orthonormal Fourier basis on [0, period): 1, sin(kwt), cos(kwt) ...

    ``n_basis`` is forced odd (constant + sine/cosine pairs), as in
    scikit-fda's FourierBasis.  Nine terms = constant + 4 harmonics.
    """
    if n_basis % 2 == 0:
        n_basis += 1
    t = np.asarray(t_hours, float)
    w = 2 * np.pi / period
    cols = [np.full_like(t, 1 / np.sqrt(period))]
    for k in range(1, (n_basis - 1) // 2 + 1):
        cols.append(np.sqrt(2 / period) * np.sin(k * w * t))
        cols.append(np.sqrt(2 / period) * np.cos(k * w * t))
    return np.column_stack(cols)


def grid(epoch_minutes: int = 5) -> np.ndarray:
    P = int(24 * 60 / epoch_minutes)
    return (np.arange(P) + 0.5) * epoch_minutes / 60.0


def smooth_days(X: np.ndarray, n_basis: int = 9, min_coverage: float = 0.9, epoch_minutes: int = 5):
    """Least-squares basis coefficients per day (observed epochs only).

    Days with less than ``min_coverage`` observed epochs are not smoothed
    (returned mask False) - nothing is interpolated into them.
    """
    X = np.asarray(X, float)
    t = grid(epoch_minutes)
    B = fourier_basis(t, n_basis)
    coefs = np.full((X.shape[0], B.shape[1]), np.nan)
    keep = np.zeros(X.shape[0], bool)
    for i, row in enumerate(X):
        m = np.isfinite(row)
        if m.mean() < min_coverage:
            continue
        c, *_ = np.linalg.lstsq(B[m], row[m], rcond=None)
        coefs[i] = c
        keep[i] = True
    return coefs, keep, B


def _orient(xi: np.ndarray, j: int) -> float:
    """Sign convention: component 1 has positive integral (higher score =
    more activity); others are positive at their largest-magnitude point."""
    if j == 0:
        return 1.0 if xi.sum() >= 0 else -1.0
    k = int(np.argmax(np.abs(xi)))
    return 1.0 if xi[k] >= 0 else -1.0


def fpca(coefs: np.ndarray, B: np.ndarray, n_components: int = 4):
    """PCA of orthonormal-basis coefficients.

    Returns dict with mean function, eigenfunctions (on the grid, in units of
    the data per sqrt(hour)), eigenvalues, explained variance ratios and scores.
    """
    C = np.asarray(coefs, float)
    n = C.shape[0]
    if n < max(10, n_components + 2):
        raise ValueError(f"need at least {max(10, n_components + 2)} smoothed days, have {n}")
    mu = C.mean(axis=0)
    Cc = C - mu
    cov = Cc.T @ Cc / (n - 1)
    lam, V = np.linalg.eigh(cov)
    order = np.argsort(lam)[::-1]
    lam = np.clip(lam[order], 0, None)
    V = V[:, order]
    K = min(n_components, V.shape[1])
    efs, scores = [], []
    for j in range(K):
        xi = B @ V[:, j]
        s = _orient(xi, j)
        V[:, j] *= s
        efs.append(B @ V[:, j])
        scores.append(Cc @ V[:, j])
    total = lam.sum()
    return {
        "mean_coef": mu,
        "mean_fn": B @ mu,
        "eigvecs": V[:, :K],
        "eigenfunctions": np.array(efs),
        "eigenvalues": lam,
        "explained": lam / total if total > 0 else lam * np.nan,
        "scores": np.array(scores).T,  # (n, K)
    }


def reconstruct(mean_coef, eigvecs, B, score_row, k: int):
    """Mean + sum_{j<k} score_j * eigenfunction_j on the grid."""
    c = mean_coef + eigvecs[:, :k] @ np.asarray(score_row[:k])
    return B @ c


def describe_component(xi: np.ndarray, t: np.ndarray) -> dict:
    """Plain-language description of where an eigenfunction is positive /
    negative (time windows where |xi| exceeds half its maximum)."""
    def windows(mask):
        out, start = [], None
        for i, v in enumerate(list(mask) + [False]):
            if v and start is None:
                start = i
            elif not v and start is not None:
                out.append((start, i - 1))
                start = None
        # merge wrap-around
        if len(out) > 1 and out[0][0] == 0 and out[-1][1] == len(mask) - 1:
            a = out.pop()
            out[0] = (a[0], out[0][1] + len(mask))
        return out

    def fmt(i):
        h = (i % len(t)) * 24.0 / len(t)
        return f"{int(h):02d}:{int(round((h % 1) * 60)) % 60:02d}"

    pos = xi.max()
    neg = xi.min()
    res = {"positive": [], "negative": []}
    if pos > 0:
        for a, b in windows(xi >= 0.5 * pos):
            res["positive"].append(f"{fmt(a)}-{fmt(b + 1)}")
    if neg < 0:
        for a, b in windows(xi <= 0.5 * neg):
            res["negative"].append(f"{fmt(a)}-{fmt(b + 1)}")
    res["all_same_sign"] = bool((xi >= 0).all() or (xi <= 0).all())
    return res
