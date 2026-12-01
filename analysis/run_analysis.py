"""CLI entrypoint for embedding-based psychological trajectory analysis."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time
from typing import Any

import numpy as np

# Allow running either as `python -m analysis.run_analysis` or `python analysis/run_analysis.py`
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from analysis.embedder import TrajectoryEmbedder
from analysis.extractors import SUPPORTED_STREAMS, discover_combos, load_combo_pairs
from analysis.metrics import (
    compute_branch_stream_metrics,
    compute_cross_condition_metrics,
    compute_inner_utterance_coupling,
    paired_summary_stats,
)
from analysis.report import write_outputs
from analysis.visualize import (
    plot_inner_utterance_coupling,
    plot_joint_pca_cases,
    plot_joint_umap_cases,
    plot_recurrence_heatmaps,
    plot_timeseries_curves,
)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Run embedding-based psychological trajectory comparison (Provided vs Withheld)."
    )
    p.add_argument("--config", default=str(REPO_ROOT / "analysis" / "config.json"), help="Path to config JSON.")
    p.add_argument("--batch", default="", help="Override batch_id (e.g. 1130_044420).")
    p.add_argument("--combo", action="append", default=[], help="Override combo name (repeatable).")
    p.add_argument("--all-combos", action="store_true", help="Analyze all combos inside --batch.")
    p.add_argument("--profiles", default="", help="Comma-separated profile IDs to filter (e.g. gold_021,gold_026).")
    p.add_argument("--include-incomplete", action="store_true", help="Include running/incomplete dialogues with >= min_turns.")
    p.add_argument("--min-turns", type=int, default=None, help="Override minimum common turns required.")
    p.add_argument("--backend", choices=("local", "openai", "vllm"), default="", help="Override embedding backend.")
    p.add_argument("--model-path", default="", help="Override local embedding model path.")
    p.add_argument("--model-name", default="", help="Override embedding model name.")
    p.add_argument("--vllm-url", "--openai-url", dest="vllm_url", default="", help="Override vLLM/OpenAI embedding URL.")
    p.add_argument("--device", default="", help="Override device (auto/cpu/cuda).")
    p.add_argument("--batch-size", type=int, default=None, help="Override embedding batch size.")
    p.add_argument("--output-root", default="", help="Override output root directory.")
    p.add_argument("--umap", action="store_true", help="Enable optional UMAP 2D case plots.")
    p.add_argument("--no-plots", action="store_true", help="Skip figure generation (metrics & tables only).")
    return p.parse_args()


def _resolve_path(path_str: str) -> Path:
    p = Path(path_str).expanduser()
    return p if p.is_absolute() else (REPO_ROOT / p)


def _select_case_profiles(per_profile: list[dict[str, Any]], configured: list[str], max_cases: int) -> list[str]:
    available = {row["profile_id"] for row in per_profile}
    if configured:
        return [pid for pid in configured if pid in available][:max_cases]
    # Default: pick profiles with largest inner cross-condition divergence (or first stream)
    ranked = sorted(
        per_profile,
        key=lambda r: (
            r["cross"].get("inner", next(iter(r["cross"].values())))["scalars"].get("cross_div_mean") or -1.0
        ),
        reverse=True,
    )
    return [r["profile_id"] for r in ranked[:max_cases]]


def analyze_combo(
    batch_id: str,
    combo: str,
    cfg: dict[str, Any],
    embedder: TrajectoryEmbedder,
    no_plots: bool = False,
) -> Path | None:
    batches_root = _resolve_path(cfg.get("batches_root", "runs/batches"))
    output_root = _resolve_path(cfg.get("output_root", "analysis/outputs"))
    combo_dir = batches_root / batch_id / combo

    streams = list(cfg.get("streams", ["inner", "episodic_index", "utterance"]))
    for s in streams:
        if s not in SUPPORTED_STREAMS:
            raise ValueError(f"Unsupported stream '{s}'. Supported: {SUPPORTED_STREAMS}")

    profiles_filter = cfg.get("profiles") or []
    include_incomplete = bool(cfg.get("include_incomplete", False))
    min_turns = int(cfg.get("min_turns", 10))

    print(f"\n================ Analyzing {batch_id} / {combo} ================", flush=True)
    pairs, skipped = load_combo_pairs(
        combo_dir,
        streams=streams,
        profiles_filter=profiles_filter,
        include_incomplete=include_incomplete,
        min_turns=min_turns,
    )
    if skipped:
        print(f"[extract] Skipped {len(skipped)} profile(s): {skipped}", flush=True)
    if not pairs:
        print(f"[warn] No valid (provided, withheld) pairs found in {combo_dir}. Skipping.", flush=True)
        return None
    print(f"[extract] Loaded {len(pairs)} paired profiles (common turns: {[p.common_turns for p in pairs]})", flush=True)

    # Batch-embed all texts in one deduplicated pass per combo
    all_texts: list[str] = []
    slices: list[tuple[str, str, str, int, int]] = []
    for pair in pairs:
        T = pair.common_turns
        for br_name, br_traj in (("provided", pair.provided), ("withheld", pair.withheld)):
            for s in streams:
                start = len(all_texts)
                all_texts.extend(br_traj.streams[s][:T])
                slices.append((pair.profile_id, br_name, s, start, len(all_texts)))

    print(f"[embed] Embedding {len(all_texts)} turn-stream texts (with SQLite cache)...", flush=True)
    t_emb = time.monotonic()
    all_vecs = embedder.embed_texts(all_texts)
    emb_dim = int(all_vecs.shape[1]) if all_vecs.ndim == 2 else 0
    print(
        f"[embed] Ready: shape={all_vecs.shape} in {time.monotonic() - t_emb:.1f}s "
        f"(total hits={embedder.stats['cache_hits']}, new={embedder.stats['embedded_new']})",
        flush=True,
    )

    embeddings_by_profile: dict[str, dict[str, dict[str, np.ndarray]]] = {}
    for pid, br_name, s, start, end in slices:
        embeddings_by_profile.setdefault(pid, {}).setdefault(br_name, {})[s] = all_vecs[start:end]

    m_cfg = cfg.get("metrics", {})
    lags = [int(k) for k in m_cfg.get("long_range_lags", [5, 10, 15])]
    early_w = int(m_cfg.get("early_window_turns", 5))
    late_w = int(m_cfg.get("late_window_turns", 5))
    max_lag = int(m_cfg.get("inner_to_utterance_max_lag", 3))

    per_profile: list[dict[str, Any]] = []
    for pair in pairs:
        pid = pair.profile_id
        T = pair.common_turns
        br_res: dict[str, dict[str, Any]] = {"provided": {}, "withheld": {}}
        cross_res: dict[str, Any] = {}

        for s in streams:
            vp = embeddings_by_profile[pid]["provided"][s]
            vw = embeddings_by_profile[pid]["withheld"][s]
            br_res["provided"][s] = compute_branch_stream_metrics(vp, lags, early_w, late_w)
            br_res["withheld"][s] = compute_branch_stream_metrics(vw, lags, early_w, late_w)
            cross_res[s] = compute_cross_condition_metrics(vp, vw, early_w, late_w)

        coupling_res: dict[str, Any] = {}
        if "inner" in streams and "utterance" in streams:
            for br_name in ("provided", "withheld"):
                vi = embeddings_by_profile[pid][br_name]["inner"]
                vu = embeddings_by_profile[pid][br_name]["utterance"]
                coupling_res[br_name] = compute_inner_utterance_coupling(vi, vu, max_lag=max_lag)

        per_profile.append(
            {
                "profile_id": pid,
                "common_turns": T,
                "branches": br_res,
                "cross": cross_res,
                "coupling": coupling_res,
            }
        )

    # Aggregate paired statistics across profiles
    paired_summary: dict[str, dict[str, Any]] = {}
    for s in streams:
        metric_names = list(per_profile[0]["branches"]["provided"][s]["scalars"].keys())
        paired_summary[s] = {}
        for m in metric_names:
            pv = [r["branches"]["provided"][s]["scalars"][m] for r in per_profile]
            wv = [r["branches"]["withheld"][s]["scalars"][m] for r in per_profile]
            paired_summary[s][m] = paired_summary_stats(pv, wv)

    if "inner" in streams and "utterance" in streams:
        c_names = list(per_profile[0]["coupling"]["provided"]["scalars"].keys())
        paired_summary["inner_to_utterance"] = {}
        for m in c_names:
            pv = [r["coupling"]["provided"]["scalars"][m] for r in per_profile]
            wv = [r["coupling"]["withheld"]["scalars"][m] for r in per_profile]
            paired_summary["inner_to_utterance"][m] = paired_summary_stats(pv, wv)

    cross_summary: dict[str, dict[str, float]] = {}
    for s in streams:
        c_keys = list(per_profile[0]["cross"][s]["scalars"].keys())
        cross_summary[s] = {}
        for ck in c_keys:
            vals = [r["cross"][s]["scalars"][ck] for r in per_profile]
            finite = [v for v in vals if v is not None and np.isfinite(v)]
            cross_summary[s][ck] = float(np.mean(finite)) if finite else float("nan")

    out_dir = output_root / batch_id / combo
    fig_dir = out_dir / "figures"
    figure_paths: list[Path] = []

    if not no_plots:
        v_cfg = cfg.get("visualization", {})
        dpi = int(v_cfg.get("dpi", 180))
        title_prefix = f"{batch_id} / {combo}"

        if v_cfg.get("make_timeseries", True):
            figure_paths.append(
                plot_timeseries_curves(per_profile, streams, fig_dir / "01_timeseries_curves.png", title_prefix, dpi=dpi)
            )
        if v_cfg.get("make_recurrence_heatmap", True):
            figure_paths.append(
                plot_recurrence_heatmaps(per_profile, streams, fig_dir / "02_recurrence_heatmaps.png", title_prefix, dpi=dpi)
            )
        if "inner" in streams and "utterance" in streams:
            cp_fig = plot_inner_utterance_coupling(
                per_profile, max_lag, fig_dir / "03_inner_utterance_coupling.png", title_prefix, dpi=dpi
            )
            if cp_fig:
                figure_paths.append(cp_fig)

        case_profiles = _select_case_profiles(
            per_profile,
            configured=list(v_cfg.get("pca_case_profiles") or []),
            max_cases=int(v_cfg.get("max_case_plots", 3)),
        )
        if v_cfg.get("make_joint_pca", True):
            figure_paths.extend(
                plot_joint_pca_cases(
                    per_profile,
                    embeddings_by_profile,
                    streams,
                    fig_dir / "04_joint_pca_cases",
                    title_prefix,
                    case_profiles,
                    dpi=dpi,
                )
            )
        if v_cfg.get("make_joint_umap", False):
            figure_paths.extend(
                plot_joint_umap_cases(
                    per_profile,
                    embeddings_by_profile,
                    streams,
                    fig_dir / "05_joint_umap_cases",
                    title_prefix,
                    case_profiles,
                    dpi=dpi,
                )
            )

    meta = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "batch_id": batch_id,
        "combo": combo,
        "streams": streams,
        "paired_profiles": [r["profile_id"] for r in per_profile],
        "skipped_profiles": skipped,
        "embedding": {
            **cfg.get("embedding", {}),
            "resolved_device": embedder.resolved_device,
            "model_fingerprint": embedder.model_fingerprint,
        },
        "embedding_dim": emb_dim,
        "metrics_config": m_cfg,
    }

    write_outputs(out_dir, meta, per_profile, paired_summary, cross_summary, streams, figure_paths)
    print(f"[done] Saved report & figures to: {out_dir}", flush=True)
    return out_dir


def main() -> int:
    args = parse_args()
    cfg_path = _resolve_path(args.config)
    with cfg_path.open("r", encoding="utf-8") as fh:
        cfg = json.load(fh)

    # Apply CLI overrides
    if args.output_root:
        cfg["output_root"] = args.output_root
    if args.profiles:
        cfg["profiles"] = [p.strip() for p in args.profiles.split(",") if p.strip()]
    if args.include_incomplete:
        cfg["include_incomplete"] = True
    if args.min_turns is not None:
        cfg["min_turns"] = args.min_turns

    emb_cfg = cfg.setdefault("embedding", {})
    if args.backend:
        emb_cfg["backend"] = args.backend
    if args.model_path:
        emb_cfg["model_path"] = args.model_path
    if args.model_name:
        emb_cfg["model_name"] = args.model_name
    if args.vllm_url:
        emb_cfg["vllm_url"] = args.vllm_url
        emb_cfg["openai_base_url"] = args.vllm_url
    if args.device:
        emb_cfg["device"] = args.device
    if args.batch_size is not None:
        emb_cfg["batch_size"] = args.batch_size

    if args.umap:
        cfg.setdefault("visualization", {})["make_joint_umap"] = True

    batches_root = _resolve_path(cfg.get("batches_root", "runs/batches"))
    targets: list[dict[str, Any]] = []
    if args.batch:
        combos = list(args.combo)
        if args.all_combos or not combos:
            combos = discover_combos(batches_root / args.batch)
        targets = [{"batch_id": args.batch, "combos": combos}]
    else:
        for t in cfg.get("targets", []):
            bid = t["batch_id"]
            combos = list(t.get("combos") or [])
            if not combos:
                combos = discover_combos(batches_root / bid)
            targets.append({"batch_id": bid, "combos": combos})

    if not targets:
        raise SystemExit("No targets configured. Edit analysis/config.json or pass --batch.")

    cache_dir = _resolve_path(cfg.get("cache_dir", "analysis/.embedding_cache"))
    embedder = TrajectoryEmbedder(emb_cfg, cache_dir=cache_dir)
    try:
        for target in targets:
            bid = target["batch_id"]
            for combo in target["combos"]:
                analyze_combo(bid, combo, cfg, embedder, no_plots=args.no_plots)
    finally:
        embedder.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
