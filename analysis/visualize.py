"""Publication-ready matplotlib visualizations (original high-dim metrics + optional 2D case plots)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from sklearn.decomposition import PCA


COLOR_PROV = "#1f6feb"   # Blue: Provided
COLOR_WITH = "#e85d04"   # Orange: Withheld
COLOR_DIV = "#6f42c1"    # Purple: Cross-condition divergence

STREAM_LABELS = {
    "inner": "Inner Record (inner)",
    "episodic_index": "Memory Index (episodic_index)",
    "utterance": "Public Utterance (utterance)",
    "withheld_content": "Withheld Content (withheld_content)",
}


def _apply_style() -> None:
    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "axes.edgecolor": "#333333",
            "axes.linewidth": 0.9,
            "axes.grid": True,
            "grid.alpha": 0.25,
            "grid.linestyle": "--",
            "axes.spines.top": False,
            "axes.spines.right": False,
            "figure.facecolor": "white",
            "axes.facecolor": "white",
            "legend.frameon": True,
            "legend.facecolor": "white",
            "legend.framealpha": 0.9,
        }
    )


def _stack_curves(curves: list[list[float]]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Pad ragged curves with NaN and compute turn-wise mean, SE, and valid counts."""
    if not curves:
        return np.array([]), np.array([]), np.array([])
    max_len = max(len(c) for c in curves)
    mat = np.full((len(curves), max_len), np.nan, dtype=np.float64)
    for i, c in enumerate(curves):
        mat[i, : len(c)] = c
    counts = np.sum(np.isfinite(mat), axis=0)
    mean = np.nanmean(mat, axis=0)
    sd = np.nanstd(mat, axis=0, ddof=1)
    se = np.where(counts > 1, sd / np.sqrt(np.maximum(counts, 1)), 0.0)
    return mean, se, counts


def plot_timeseries_curves(
    per_profile: list[dict[str, Any]],
    streams: list[str],
    out_path: Path,
    title_prefix: str,
    dpi: int = 180,
) -> Path:
    """Figure 1: Original-space turn-by-turn curves (Mean +/- SE across paired profiles)."""
    _apply_style()
    n_rows = len(streams)
    fig, axes = plt.subplots(n_rows, 3, figsize=(15.5, 3.8 * n_rows), squeeze=False)

    for r, s in enumerate(streams):
        label = STREAM_LABELS.get(s, s)

        # Col 0: Adjacent-turn similarity
        p_adj = [row["branches"]["provided"][s]["curves"]["adj_sim"] for row in per_profile]
        w_adj = [row["branches"]["withheld"][s]["curves"]["adj_sim"] for row in per_profile]
        mp, sep, _ = _stack_curves(p_adj)
        mw, sew, _ = _stack_curves(w_adj)
        ax = axes[r, 0]
        if len(mp):
            x = np.arange(1, len(mp) + 1)
            ax.plot(x, mp, color=COLOR_PROV, lw=2.0, label="Provided")
            ax.fill_between(x, mp - sep, mp + sep, color=COLOR_PROV, alpha=0.18)
            ax.plot(x, mw, color=COLOR_WITH, lw=2.0, ls="--", label="Withheld")
            ax.fill_between(x, mw - sew, mw + sew, color=COLOR_WITH, alpha=0.18)
        ax.set_title(f"{label}\nAdjacent Similarity cos(v_t, v_{{t+1}})", fontsize=10.5)
        ax.set_xlabel("Turn t")
        ax.set_ylabel("Cosine Similarity")
        if r == 0:
            ax.legend(loc="best", fontsize=9)

        # Col 1: Drift from Turn 1
        p_dr = [row["branches"]["provided"][s]["curves"]["drift_from_t1"] for row in per_profile]
        w_dr = [row["branches"]["withheld"][s]["curves"]["drift_from_t1"] for row in per_profile]
        mp, sep, _ = _stack_curves(p_dr)
        mw, sew, _ = _stack_curves(w_dr)
        ax = axes[r, 1]
        if len(mp):
            x = np.arange(1, len(mp) + 1)
            ax.plot(x, mp, color=COLOR_PROV, lw=2.0, label="Provided")
            ax.fill_between(x, mp - sep, mp + sep, color=COLOR_PROV, alpha=0.18)
            ax.plot(x, mw, color=COLOR_WITH, lw=2.0, ls="--", label="Withheld")
            ax.fill_between(x, mw - sew, mw + sew, color=COLOR_WITH, alpha=0.18)
        ax.set_title(f"{label}\nSemantic Drift from Turn 1 (1 - cos(v_1, v_t))", fontsize=10.5)
        ax.set_xlabel("Turn t")
        ax.set_ylabel("Cosine Distance")

        # Col 2: Cross-condition divergence
        div_c = [row["cross"][s]["curves"]["cross_div"] for row in per_profile]
        md, sed, _ = _stack_curves(div_c)
        ax = axes[r, 2]
        if len(md):
            x = np.arange(1, len(md) + 1)
            ax.plot(x, md, color=COLOR_DIV, lw=2.1, label="1 - cos(Prov_t, With_t)")
            ax.fill_between(x, md - sed, md + sed, color=COLOR_DIV, alpha=0.20)
        ax.set_title(f"{label}\nCross-Condition Divergence (Provided vs Withheld)", fontsize=10.5)
        ax.set_xlabel("Turn t")
        ax.set_ylabel("Cosine Distance")

    fig.suptitle(
        f"{title_prefix} — Original-Space Trajectory Curves (Mean ± SE, N={len(per_profile)} pairs)",
        fontsize=12.5,
        fontweight="bold",
        y=0.995,
    )
    fig.tight_layout(rect=[0, 0, 1, 0.97])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=dpi)
    plt.close(fig)
    return out_path


def plot_recurrence_heatmaps(
    per_profile: list[dict[str, Any]],
    streams: list[str],
    out_path: Path,
    title_prefix: str,
    dpi: int = 180,
) -> Path:
    """Figure 2: Average T x T Self-Similarity Matrix (Recurrence Plot) in original space."""
    _apply_style()
    T_min = min(row["common_turns"] for row in per_profile)
    n_rows = len(streams)
    fig, axes = plt.subplots(n_rows, 3, figsize=(13.8, 4.1 * n_rows), squeeze=False)

    for r, s in enumerate(streams):
        label = STREAM_LABELS.get(s, s)
        p_mats = np.stack([row["branches"]["provided"][s]["sim_matrix"][:T_min, :T_min] for row in per_profile], axis=0)
        w_mats = np.stack([row["branches"]["withheld"][s]["sim_matrix"][:T_min, :T_min] for row in per_profile], axis=0)
        p_mean = np.mean(p_mats, axis=0)
        w_mean = np.mean(w_mats, axis=0)
        diff = p_mean - w_mean

        vmin = float(min(np.percentile(p_mean, 5), np.percentile(w_mean, 5)))
        vmax = 1.0
        dlim = max(0.05, float(np.max(np.abs(diff))))

        ext = [0.5, T_min + 0.5, 0.5, T_min + 0.5]
        im0 = axes[r, 0].imshow(p_mean, origin="lower", extent=ext, cmap="viridis", vmin=vmin, vmax=vmax, aspect="equal")
        axes[r, 0].set_title(f"{label}\nProvided Mean Sim (T=1..{T_min})", fontsize=10)
        axes[r, 0].set_xlabel("Turn j")
        axes[r, 0].set_ylabel("Turn i")
        axes[r, 0].grid(False)
        fig.colorbar(im0, ax=axes[r, 0], fraction=0.046, pad=0.04)

        im1 = axes[r, 1].imshow(w_mean, origin="lower", extent=ext, cmap="viridis", vmin=vmin, vmax=vmax, aspect="equal")
        axes[r, 1].set_title(f"{label}\nWithheld Mean Sim (T=1..{T_min})", fontsize=10)
        axes[r, 1].set_xlabel("Turn j")
        axes[r, 1].set_ylabel("Turn i")
        axes[r, 1].grid(False)
        fig.colorbar(im1, ax=axes[r, 1], fraction=0.046, pad=0.04)

        im2 = axes[r, 2].imshow(diff, origin="lower", extent=ext, cmap="RdBu_r", vmin=-dlim, vmax=dlim, aspect="equal")
        axes[r, 2].set_title(f"{label}\nDifference (Provided - Withheld)", fontsize=10)
        axes[r, 2].set_xlabel("Turn j")
        axes[r, 2].set_ylabel("Turn i")
        axes[r, 2].grid(False)
        fig.colorbar(im2, ax=axes[r, 2], fraction=0.046, pad=0.04)

    fig.suptitle(
        f"{title_prefix} — Self-Similarity Heatmaps (0% Dim-Reduction Distortion, N={len(per_profile)})",
        fontsize=12.5,
        fontweight="bold",
        y=0.995,
    )
    fig.tight_layout(rect=[0, 0, 1, 0.97])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=dpi)
    plt.close(fig)
    return out_path


def plot_inner_utterance_coupling(
    per_profile: list[dict[str, Any]],
    max_lag: int,
    out_path: Path,
    title_prefix: str,
    dpi: int = 180,
) -> Path | None:
    """Figure 3: Inner-to-Utterance alignment, lagged asymmetry, and per-profile paired comparison."""
    if not all("coupling" in row and row["coupling"] for row in per_profile):
        return None
    _apply_style()
    fig, axes = plt.subplots(1, 3, figsize=(15.5, 4.3))

    # Panel A: Same-turn inner-utterance alignment curve
    p_cur = [row["coupling"]["provided"]["curves"]["inner_utt_align"] for row in per_profile]
    w_cur = [row["coupling"]["withheld"]["curves"]["inner_utt_align"] for row in per_profile]
    mp, sep, _ = _stack_curves(p_cur)
    mw, sew, _ = _stack_curves(w_cur)
    ax = axes[0]
    if len(mp):
        x = np.arange(1, len(mp) + 1)
        ax.plot(x, mp, color=COLOR_PROV, lw=2.0, label="Provided")
        ax.fill_between(x, mp - sep, mp + sep, color=COLOR_PROV, alpha=0.18)
        ax.plot(x, mw, color=COLOR_WITH, lw=2.0, ls="--", label="Withheld")
        ax.fill_between(x, mw - sew, mw + sew, color=COLOR_WITH, alpha=0.18)
    ax.set_title("Same-Turn Inner-Utterance Alignment\ncos(inner_t, utt_t)", fontsize=10.5)
    ax.set_xlabel("Turn t")
    ax.set_ylabel("Cosine Similarity")
    ax.legend(loc="best", fontsize=9)

    # Panel B: Directional lagged echo asymmetry (inner_t -> utt_{t+lag}) - (utt_t -> inner_{t+lag})
    lags = list(range(1, max_lag + 1))
    ax = axes[1]
    p_means, p_ses, w_means, w_ses = [], [], [], []
    for lag in lags:
        pv = [row["coupling"]["provided"]["scalars"].get(f"inner_to_utt_asym_lag_{lag}", np.nan) for row in per_profile]
        wv = [row["coupling"]["withheld"]["scalars"].get(f"inner_to_utt_asym_lag_{lag}", np.nan) for row in per_profile]
        pa = np.asarray([v for v in pv if np.isfinite(v)], dtype=np.float64)
        wa = np.asarray([v for v in wv if np.isfinite(v)], dtype=np.float64)
        p_means.append(float(np.mean(pa)) if len(pa) else np.nan)
        p_ses.append(float(np.std(pa, ddof=1) / np.sqrt(len(pa))) if len(pa) > 1 else 0.0)
        w_means.append(float(np.mean(wa)) if len(wa) else np.nan)
        w_ses.append(float(np.std(wa, ddof=1) / np.sqrt(len(wa))) if len(wa) > 1 else 0.0)

    x_idx = np.arange(len(lags))
    width = 0.35
    ax.bar(x_idx - width / 2, p_means, width, yerr=p_ses, color=COLOR_PROV, alpha=0.85, capsize=3, label="Provided")
    ax.bar(x_idx + width / 2, w_means, width, yerr=w_ses, color=COLOR_WITH, alpha=0.85, capsize=3, label="Withheld")
    ax.axhline(0.0, color="#444444", lw=0.9)
    ax.set_xticks(x_idx)
    ax.set_xticklabels([f"Lag +{l}" for l in lags])
    ax.set_title("Directional Inner -> Utterance Echo\ncos(in_t, utt_{t+k}) - cos(utt_t, in_{t+k})", fontsize=10.2)
    ax.set_ylabel("Asymmetry (Positive = Inner Leads Utterance)")
    ax.legend(loc="best", fontsize=9)

    # Panel C: Per-profile paired comparison on Inner Early-Late Coherence
    ax = axes[2]
    pids = [row["profile_id"] for row in per_profile]
    p_coh = [row["branches"]["provided"]["inner"]["scalars"]["early_late_sim"] for row in per_profile]
    w_coh = [row["branches"]["withheld"]["inner"]["scalars"]["early_late_sim"] for row in per_profile]
    y_idx = np.arange(len(pids))
    for i in range(len(pids)):
        ax.plot([w_coh[i], p_coh[i]], [y_idx[i], y_idx[i]], color="#999999", lw=1.2, zorder=1)
    ax.scatter(w_coh, y_idx, color=COLOR_WITH, s=42, zorder=2, label="Withheld")
    ax.scatter(p_coh, y_idx, color=COLOR_PROV, s=42, zorder=3, label="Provided")
    ax.set_yticks(y_idx)
    ax.set_yticklabels(pids, fontsize=8.5)
    ax.set_title("Per-Profile Inner Long-Range Coherence\n(Early 5 Turns vs Late 5 Turns)", fontsize=10.5)
    ax.set_xlabel("Mean Cosine Similarity")
    ax.legend(loc="best", fontsize=9)

    fig.suptitle(
        f"{title_prefix} — Inner-to-Utterance Coupling & Long-Range Coherence (N={len(per_profile)})",
        fontsize=12.5,
        fontweight="bold",
        y=0.995,
    )
    fig.tight_layout(rect=[0, 0, 1, 0.95])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=dpi)
    plt.close(fig)
    return out_path


def _draw_2d_trajectory(
    ax: plt.Axes,
    coords_p: np.ndarray,
    coords_w: np.ndarray,
    xlabel: str,
    ylabel: str,
    title: str,
) -> None:
    T_p = coords_p.shape[0]
    T_w = coords_w.shape[0]

    # Provided path
    ax.plot(coords_p[:, 0], coords_p[:, 1], color=COLOR_PROV, lw=1.6, alpha=0.75, label="Provided")
    ax.scatter(
        coords_p[:, 0],
        coords_p[:, 1],
        c=np.linspace(0.25, 1.0, T_p),
        cmap="Blues",
        s=26,
        edgecolors=COLOR_PROV,
        linewidths=0.6,
        zorder=3,
    )
    ax.scatter(coords_p[0, 0], coords_p[0, 1], color=COLOR_PROV, marker="*", s=130, zorder=5, label="Prov T1")
    ax.scatter(coords_p[-1, 0], coords_p[-1, 1], color=COLOR_PROV, marker="s", s=55, zorder=5)

    # Withheld path
    ax.plot(coords_w[:, 0], coords_w[:, 1], color=COLOR_WITH, lw=1.6, ls="--", alpha=0.75, label="Withheld")
    ax.scatter(
        coords_w[:, 0],
        coords_w[:, 1],
        c=np.linspace(0.25, 1.0, T_w),
        cmap="Oranges",
        s=26,
        edgecolors=COLOR_WITH,
        linewidths=0.6,
        zorder=3,
    )
    ax.scatter(coords_w[0, 0], coords_w[0, 1], color=COLOR_WITH, marker="*", s=130, zorder=5, label="With T1")
    ax.scatter(coords_w[-1, 0], coords_w[-1, 1], color=COLOR_WITH, marker="s", s=55, zorder=5)

    # Annotate key turns (1, 5, 10, ..., T)
    for idx in sorted(set([0, T_p - 1] + list(range(4, T_p, 5)))):
        ax.annotate(f"P{idx+1}", (coords_p[idx, 0], coords_p[idx, 1]), fontsize=7, color="#0d419d", xytext=(3, 3), textcoords="offset points")
    for idx in sorted(set([0, T_w - 1] + list(range(4, T_w, 5)))):
        ax.annotate(f"W{idx+1}", (coords_w[idx, 0], coords_w[idx, 1]), fontsize=7, color="#9d3c00", xytext=(3, -9), textcoords="offset points")

    ax.set_title(title, fontsize=10)
    ax.set_xlabel(xlabel, fontsize=9)
    ax.set_ylabel(ylabel, fontsize=9)


def plot_joint_pca_cases(
    per_profile: list[dict[str, Any]],
    embeddings_by_profile: dict[str, dict[str, dict[str, np.ndarray]]],
    streams: list[str],
    out_dir: Path,
    title_prefix: str,
    case_profiles: list[str],
    dpi: int = 180,
) -> list[Path]:
    """Figure 4: Joint PCA 2D trajectories for representative case-study profiles."""
    _apply_style()
    out_dir.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []

    profile_map = {row["profile_id"]: row for row in per_profile}
    for pid in case_profiles:
        if pid not in profile_map or pid not in embeddings_by_profile:
            continue
        T = profile_map[pid]["common_turns"]
        fig, axes = plt.subplots(1, len(streams), figsize=(5.4 * len(streams), 4.9), squeeze=False)
        for c, s in enumerate(streams):
            vp = embeddings_by_profile[pid]["provided"][s][:T]
            vw = embeddings_by_profile[pid]["withheld"][s][:T]
            joint = np.vstack([vp, vw])
            pca = PCA(n_components=2, random_state=42)
            proj = pca.fit_transform(joint)
            ev = pca.explained_variance_ratio_ * 100.0
            cp, cw = proj[:T], proj[T:]
            _draw_2d_trajectory(
                axes[0, c],
                cp,
                cw,
                xlabel=f"PC1 ({ev[0]:.1f}% var)",
                ylabel=f"PC2 ({ev[1]:.1f}% var)",
                title=f"{STREAM_LABELS.get(s, s)}\nExplained Var: {ev[0]+ev[1]:.1f}%",
            )
            if c == 0:
                axes[0, c].legend(loc="best", fontsize=8)

        fig.suptitle(
            f"{title_prefix} — Joint PCA Case Study: {pid} (T=1..{T}) [Illustrative 2D projection; see original-space metrics]",
            fontsize=11.5,
            fontweight="bold",
            y=0.99,
        )
        fig.tight_layout(rect=[0, 0, 1, 0.94])
        path = out_dir / f"pca_{pid}.png"
        fig.savefig(path, dpi=dpi)
        plt.close(fig)
        saved.append(path)
    return saved


def plot_joint_umap_cases(
    per_profile: list[dict[str, Any]],
    embeddings_by_profile: dict[str, dict[str, dict[str, np.ndarray]]],
    streams: list[str],
    out_dir: Path,
    title_prefix: str,
    case_profiles: list[str],
    dpi: int = 180,
) -> list[Path]:
    """Optional Figure 5: Joint UMAP 2D trajectories (disabled by default)."""
    import umap

    _apply_style()
    out_dir.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []
    profile_map = {row["profile_id"]: row for row in per_profile}

    for pid in case_profiles:
        if pid not in profile_map or pid not in embeddings_by_profile:
            continue
        T = profile_map[pid]["common_turns"]
        fig, axes = plt.subplots(1, len(streams), figsize=(5.4 * len(streams), 4.9), squeeze=False)
        for c, s in enumerate(streams):
            vp = embeddings_by_profile[pid]["provided"][s][:T]
            vw = embeddings_by_profile[pid]["withheld"][s][:T]
            joint = np.vstack([vp, vw])
            n_neighbors = min(15, max(5, joint.shape[0] // 4))
            reducer = umap.UMAP(
                n_components=2,
                n_neighbors=n_neighbors,
                min_dist=0.25,
                metric="cosine",
                random_state=42,
            )
            proj = reducer.fit_transform(joint)
            cp, cw = proj[:T], proj[T:]
            _draw_2d_trajectory(
                axes[0, c],
                cp,
                cw,
                xlabel="UMAP-1 (non-linear)",
                ylabel="UMAP-2 (non-linear)",
                title=f"{STREAM_LABELS.get(s, s)}\nJoint UMAP (n_neighbors={n_neighbors})",
            )
            if c == 0:
                axes[0, c].legend(loc="best", fontsize=8)

        fig.suptitle(
            f"{title_prefix} — Joint UMAP Case Study: {pid} (T=1..{T}) [Non-linear projection: global distances not preserved]",
            fontsize=11.0,
            fontweight="bold",
            y=0.99,
        )
        fig.tight_layout(rect=[0, 0, 1, 0.94])
        path = out_dir / f"umap_{pid}.png"
        fig.savefig(path, dpi=dpi)
        plt.close(fig)
        saved.append(path)
    return saved
