"""Original high-dimensional trajectory metrics and paired statistical comparisons."""
from __future__ import annotations

import math
from typing import Any

import numpy as np
from scipy import stats


def cosine_matrix(vecs: np.ndarray) -> np.ndarray:
    """Assuming rows are L2-normalized, return clamped T x T cosine similarity matrix."""
    sim = vecs @ vecs.T
    return np.clip(sim, -1.0, 1.0)


def compute_branch_stream_metrics(
    vecs: np.ndarray,
    long_range_lags: list[int],
    early_window: int,
    late_window: int,
) -> dict[str, Any]:
    """Compute original-space trajectory metrics for one (profile, branch, stream)."""
    T = int(vecs.shape[0])
    sim = cosine_matrix(vecs)

    # 1. Adjacent-turn similarity: cos(v_t, v_{t+1})
    adj = np.diag(sim, k=1) if T >= 2 else np.array([], dtype=np.float32)
    step_dist = 1.0 - adj

    # 2. Drift from initial turn: 1 - cos(v_1, v_t)
    drift_from_t1 = 1.0 - sim[0, :]
    ew = min(early_window, T)
    lw = min(late_window, T)
    net_drift_end = float(drift_from_t1[-1]) if T >= 1 else math.nan
    total_path = float(np.sum(step_dist)) if len(step_dist) > 0 else 0.0
    straightness = (net_drift_end / total_path) if total_path > 1e-8 else math.nan

    # 3. Long-range coherence
    lag_means: dict[str, float] = {}
    for k in long_range_lags:
        if T > k:
            lag_means[f"lag_{k}_sim"] = float(np.mean(np.diag(sim, k=k)))
        else:
            lag_means[f"lag_{k}_sim"] = math.nan

    early_late_sim = float(np.mean(sim[:ew, T - lw :])) if T >= 2 else math.nan

    # Off-diagonal recurrence for |i - j| >= 5
    idx_i, idx_j = np.triu_indices(T, k=5)
    offdiag_ge5_sim = float(np.mean(sim[idx_i, idx_j])) if len(idx_i) > 0 else math.nan

    # Trajectory dispersion: mean cosine distance from trajectory centroid
    centroid = np.mean(vecs, axis=0)
    c_norm = float(np.linalg.norm(centroid))
    if c_norm > 1e-8:
        centroid_unit = centroid / c_norm
        dispersion = float(np.mean(1.0 - np.clip(vecs @ centroid_unit, -1.0, 1.0)))
    else:
        dispersion = math.nan

    scalars = {
        "adj_sim_mean": float(np.mean(adj)) if len(adj) else math.nan,
        "adj_sim_std": float(np.std(adj, ddof=1)) if len(adj) > 1 else math.nan,
        "adj_sim_min": float(np.min(adj)) if len(adj) else math.nan,
        "drift_t1_mean": float(np.mean(drift_from_t1[1:])) if T >= 2 else math.nan,
        "drift_t1_late_mean": float(np.mean(drift_from_t1[T - lw :])) if T >= 2 else math.nan,
        "drift_t1_final": net_drift_end,
        "total_path_length": total_path,
        "straightness_ratio": straightness,
        "early_late_sim": early_late_sim,
        "offdiag_ge5_sim": offdiag_ge5_sim,
        "dispersion_from_centroid": dispersion,
        **lag_means,
    }

    return {
        "scalars": scalars,
        "curves": {
            "adj_sim": adj.tolist(),
            "drift_from_t1": drift_from_t1.tolist(),
        },
        "sim_matrix": sim,
    }


def compute_cross_condition_metrics(
    vecs_prov: np.ndarray,
    vecs_with: np.ndarray,
    early_window: int,
    late_window: int,
) -> dict[str, Any]:
    """Compare Provided vs Withheld trajectories of the same profile in original space."""
    T = min(int(vecs_prov.shape[0]), int(vecs_with.shape[0]))
    vp = vecs_prov[:T]
    vw = vecs_with[:T]

    turn_cos = np.clip(np.sum(vp * vw, axis=1), -1.0, 1.0)
    turn_div = 1.0 - turn_cos

    ew = min(early_window, T)
    lw = min(late_window, T)

    cp = np.mean(vp, axis=0)
    cw = np.mean(vw, axis=0)
    cp_n, cw_n = float(np.linalg.norm(cp)), float(np.linalg.norm(cw))
    if cp_n > 1e-8 and cw_n > 1e-8:
        centroid_div = float(1.0 - np.clip(np.dot(cp / cp_n, cw / cw_n), -1.0, 1.0))
    else:
        centroid_div = math.nan

    return {
        "scalars": {
            "cross_div_mean": float(np.mean(turn_div)) if T else math.nan,
            "cross_div_early_mean": float(np.mean(turn_div[:ew])) if T else math.nan,
            "cross_div_late_mean": float(np.mean(turn_div[T - lw :])) if T else math.nan,
            "cross_centroid_div": centroid_div,
        },
        "curves": {
            "cross_div": turn_div.tolist(),
        },
    }


def compute_inner_utterance_coupling(
    vecs_inner: np.ndarray,
    vecs_utt: np.ndarray,
    max_lag: int = 3,
) -> dict[str, Any]:
    """Measure coupling between inner-state trajectory and public utterance trajectory."""
    T = min(int(vecs_inner.shape[0]), int(vecs_utt.shape[0]))
    vi = vecs_inner[:T]
    vu = vecs_utt[:T]

    same_turn_align = np.clip(np.sum(vi * vu, axis=1), -1.0, 1.0)
    cross_mat = np.clip(vi @ vu.T, -1.0, 1.0)  # [inner_t, utt_s]

    # Step-size sequences
    d_inner = 1.0 - np.clip(np.sum(vi[:-1] * vi[1:], axis=1), -1.0, 1.0) if T >= 2 else np.array([])
    d_utt = 1.0 - np.clip(np.sum(vu[:-1] * vu[1:], axis=1), -1.0, 1.0) if T >= 2 else np.array([])

    scalars: dict[str, float] = {
        "inner_utt_align_mean": float(np.mean(same_turn_align)) if T else math.nan,
        "inner_utt_align_std": float(np.std(same_turn_align, ddof=1)) if T > 1 else math.nan,
    }

    lag_forward_vals: dict[int, float] = {}
    lag_reverse_vals: dict[int, float] = {}
    lag_asym_vals: dict[int, float] = {}

    for lag in range(0, max_lag + 1):
        # Step-size Spearman correlation: inner step at t vs utterance step at t + lag
        if len(d_inner) - lag >= 4:
            x = d_inner[: len(d_inner) - lag] if lag > 0 else d_inner
            y = d_utt[lag:]
            if np.std(x) > 1e-8 and np.std(y) > 1e-8:
                rho, _ = stats.spearmanr(x, y)
                scalars[f"step_corr_lag_{lag}"] = float(rho) if np.isfinite(rho) else math.nan
            else:
                scalars[f"step_corr_lag_{lag}"] = math.nan
        else:
            scalars[f"step_corr_lag_{lag}"] = math.nan

        if lag >= 1 and T > lag:
            # Forward echo: inner_t -> utt_{t+lag}
            fwd = float(np.mean(np.diag(cross_mat, k=lag)))
            # Reverse control: utt_t -> inner_{t+lag}
            rev = float(np.mean(np.diag(cross_mat, k=-lag)))
            asym = fwd - rev
            lag_forward_vals[lag] = fwd
            lag_reverse_vals[lag] = rev
            lag_asym_vals[lag] = asym
            scalars[f"inner_to_utt_lag_{lag}"] = fwd
            scalars[f"utt_to_inner_lag_{lag}"] = rev
            scalars[f"inner_to_utt_asym_lag_{lag}"] = asym
        elif lag >= 1:
            scalars[f"inner_to_utt_lag_{lag}"] = math.nan
            scalars[f"utt_to_inner_lag_{lag}"] = math.nan
            scalars[f"inner_to_utt_asym_lag_{lag}"] = math.nan

    if lag_asym_vals:
        scalars["inner_to_utt_asym_mean"] = float(np.mean(list(lag_asym_vals.values())))
    else:
        scalars["inner_to_utt_asym_mean"] = math.nan

    return {
        "scalars": scalars,
        "curves": {
            "inner_utt_align": same_turn_align.tolist(),
        },
        "lag_forward": lag_forward_vals,
        "lag_reverse": lag_reverse_vals,
        "lag_asym": lag_asym_vals,
    }


def paired_summary_stats(prov_vals: list[float], with_vals: list[float]) -> dict[str, Any]:
    """Compute paired summary statistics for Provided vs Withheld across profiles."""
    pairs = [
        (p, w)
        for p, w in zip(prov_vals, with_vals)
        if p is not None and w is not None and math.isfinite(p) and math.isfinite(w)
    ]
    n = len(pairs)
    if n == 0:
        return {
            "n": 0,
            "provided_mean": math.nan,
            "provided_sd": math.nan,
            "withheld_mean": math.nan,
            "withheld_sd": math.nan,
            "diff_mean": math.nan,
            "diff_median": math.nan,
            "cohens_dz": math.nan,
            "ttest_p": math.nan,
            "wilcoxon_p": math.nan,
            "provided_wins": 0,
            "withheld_wins": 0,
        }

    p_arr = np.asarray([x[0] for x in pairs], dtype=np.float64)
    w_arr = np.asarray([x[1] for x in pairs], dtype=np.float64)
    diff = p_arr - w_arr

    p_sd = float(np.std(p_arr, ddof=1)) if n > 1 else 0.0
    w_sd = float(np.std(w_arr, ddof=1)) if n > 1 else 0.0
    d_mean = float(np.mean(diff))
    d_sd = float(np.std(diff, ddof=1)) if n > 1 else 0.0
    cohens_dz = (d_mean / d_sd) if d_sd > 1e-12 else math.nan

    if n >= 2 and d_sd > 1e-12:
        _, t_p = stats.ttest_rel(p_arr, w_arr)
        t_p = float(t_p) if np.isfinite(t_p) else math.nan
    else:
        t_p = math.nan

    if n >= 2 and np.any(np.abs(diff) > 1e-12):
        try:
            _, w_p = stats.wilcoxon(diff, zero_method="wilcox")
            w_p = float(w_p) if np.isfinite(w_p) else math.nan
        except ValueError:
            w_p = math.nan
    else:
        w_p = math.nan

    return {
        "n": n,
        "provided_mean": float(np.mean(p_arr)),
        "provided_sd": p_sd,
        "withheld_mean": float(np.mean(w_arr)),
        "withheld_sd": w_sd,
        "diff_mean": d_mean,
        "diff_median": float(np.median(diff)),
        "cohens_dz": cohens_dz,
        "ttest_p": t_p,
        "wilcoxon_p": w_p,
        "provided_wins": int(np.sum(diff > 1e-12)),
        "withheld_wins": int(np.sum(diff < -1e-12)),
    }
