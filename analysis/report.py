"""Export CSV/JSON numerical tables and a Korean markdown summary report."""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path
from typing import Any


METRIC_LABELS_KO = {
    "adj_sim_mean": "인접 턴 유사도 평균 cos(v_t, v_{t+1})",
    "adj_sim_std": "인접 턴 유사도 표준편차",
    "adj_sim_min": "인접 턴 최소 유사도(최대 급변)",
    "drift_t1_mean": "초기(T1) 대비 평균 이동 거리",
    "drift_t1_late_mean": "초기(T1) 대비 후반 5턴 이동 거리",
    "drift_t1_final": "초기(T1) → 최종 턴 이동 거리",
    "total_path_length": "총 누적 이동 경로 길이",
    "straightness_ratio": "궤적 직진성 (순이동/누적경로)",
    "early_late_sim": "초반 5턴 ↔ 후반 5턴 장기 일관성",
    "offdiag_ge5_sim": "비인접(|i-j|>=5) 평균 유사도",
    "dispersion_from_centroid": "궤적 중심 대비 분산(의미적 폭)",
    "lag_5_sim": "Lag-5 자기유사도",
    "lag_10_sim": "Lag-10 자기유사도",
    "lag_15_sim": "Lag-15 자기유사도",
    "inner_utt_align_mean": "동일 턴 내면↔공개 발화 정렬도",
    "inner_to_utt_asym_mean": "내면→공개 지연 연동 비대칭성(평균)",
    "inner_to_utt_asym_lag_1": "내면→공개 지연 연동 비대칭성(Lag+1)",
    "inner_to_utt_asym_lag_2": "내면→공개 지연 연동 비대칭성(Lag+2)",
    "inner_to_utt_asym_lag_3": "내면→공개 지연 연동 비대칭성(Lag+3)",
    "step_corr_lag_0": "내면-발화 변화량 상관(Lag 0)",
    "step_corr_lag_1": "내면→발화 변화량 상관(Lag+1)",
}


def _fmt(val: Any, digits: int = 4) -> str:
    if val is None or (isinstance(val, float) and not math.isfinite(val)):
        return "-"
    if isinstance(val, int):
        return str(val)
    return f"{float(val):.{digits}f}"


def _clean_json(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _clean_json(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_clean_json(v) for v in obj]
    if isinstance(obj, float) and not math.isfinite(obj):
        return None
    return obj


def write_outputs(
    out_dir: Path,
    meta: dict[str, Any],
    per_profile: list[dict[str, Any]],
    paired_summary: dict[str, Any],
    cross_summary: dict[str, Any],
    streams: list[str],
    figure_paths: list[Path],
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. run_meta.json
    with (out_dir / "run_meta.json").open("w", encoding="utf-8") as fh:
        json.dump(_clean_json(meta), fh, ensure_ascii=False, indent=2)

    # 2. profile_metrics.csv
    profile_rows: list[dict[str, Any]] = []
    for row in per_profile:
        pid = row["profile_id"]
        common_turns = row["common_turns"]
        for br in ("provided", "withheld"):
            for s in streams:
                scalars = row["branches"][br][s]["scalars"]
                rec = {
                    "profile_id": pid,
                    "branch": br,
                    "stream": s,
                    "common_turns": common_turns,
                }
                rec.update(scalars)
                profile_rows.append(rec)
            if row.get("coupling") and br in row["coupling"]:
                rec = {
                    "profile_id": pid,
                    "branch": br,
                    "stream": "inner_to_utterance",
                    "common_turns": common_turns,
                }
                rec.update(row["coupling"][br]["scalars"])
                profile_rows.append(rec)

    all_cols = list(dict.fromkeys(k for r in profile_rows for k in r.keys()))
    with (out_dir / "profile_metrics.csv").open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=all_cols)
        writer.writeheader()
        for r in profile_rows:
            writer.writerow(r)

    # 3. paired_summary.csv & paired_summary.json
    summary_rows: list[dict[str, Any]] = []
    for stream_key, metrics_dict in paired_summary.items():
        for metric_name, st in metrics_dict.items():
            summary_rows.append({"stream": stream_key, "metric": metric_name, **st})

    if summary_rows:
        s_cols = list(summary_rows[0].keys())
        with (out_dir / "paired_summary.csv").open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=s_cols)
            writer.writeheader()
            writer.writerows(summary_rows)

    with (out_dir / "paired_summary.json").open("w", encoding="utf-8") as fh:
        json.dump(
            _clean_json({"paired": paired_summary, "cross_condition": cross_summary}),
            fh,
            ensure_ascii=False,
            indent=2,
        )

    # 4. turn_curves.csv
    curve_rows: list[dict[str, Any]] = []
    for row in per_profile:
        pid = row["profile_id"]
        for s in streams:
            for br in ("provided", "withheld"):
                adj = row["branches"][br][s]["curves"]["adj_sim"]
                drift = row["branches"][br][s]["curves"]["drift_from_t1"]
                for t_idx in range(len(drift)):
                    curve_rows.append(
                        {
                            "profile_id": pid,
                            "stream": s,
                            "branch": br,
                            "turn": t_idx + 1,
                            "drift_from_t1": drift[t_idx],
                            "adj_sim_to_next": adj[t_idx] if t_idx < len(adj) else "",
                            "cross_div": row["cross"][s]["curves"]["cross_div"][t_idx]
                            if br == "provided" and t_idx < len(row["cross"][s]["curves"]["cross_div"])
                            else "",
                        }
                    )
    with (out_dir / "turn_curves.csv").open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=["profile_id", "stream", "branch", "turn", "drift_from_t1", "adj_sim_to_next", "cross_div"],
        )
        writer.writeheader()
        writer.writerows(curve_rows)

    # 5. summary.md (Korean report)
    md = _build_markdown_report(meta, per_profile, paired_summary, cross_summary, streams, figure_paths, out_dir)
    (out_dir / "summary.md").write_text(md, encoding="utf-8")


def _build_markdown_report(
    meta: dict[str, Any],
    per_profile: list[dict[str, Any]],
    paired_summary: dict[str, Any],
    cross_summary: dict[str, Any],
    streams: list[str],
    figure_paths: list[Path],
    out_dir: Path,
) -> str:
    lines: list[str] = []
    lines.append(f"# 임베딩 기반 심리적 궤적 비교 분석 — `{meta['batch_id']}` / `{meta['combo']}`")
    lines.append("")
    lines.append("> **해석 유의사항**: 본 분석은 원본 고차원 임베딩 공간에서 계산된 의미적 유사성·이동 지표입니다. **의미적 유사성은 심리적 일관성과 동일하지 않으며**(예: 반복 교착도 높은 유사도를 보일 수 있음), 기존 정성·블라인드 평가를 보완하는 보조 지표로 활용합니다.")
    lines.append("")
    lines.append("## 1. 실행 정보")
    lines.append(f"- **배치 / 조합**: `{meta['batch_id']}` / `{meta['combo']}`")
    lines.append(f"- **임베딩 모델**: `{meta['embedding']['model_name']}` (`backend={meta['embedding']['backend']}`, `device={meta['embedding'].get('resolved_device', '-')}`, `dim={meta.get('embedding_dim', '-')}`)")
    lines.append(f"- **분석 쌍 수**: **{len(per_profile)}쌍** (공통 턴 범위: `{min(r['common_turns'] for r in per_profile)}~{max(r['common_turns'] for r in per_profile)}`턴)")
    if meta.get("skipped_profiles"):
        skipped_str = ", ".join(f"{s['profile_id']}({s['reason']})" for s in meta["skipped_profiles"])
        lines.append(f"- **제외된 프로필**: {skipped_str}")
    else:
        lines.append("- **제외된 프로필**: 없음")
    lines.append("")

    key_metrics = [
        "adj_sim_mean",
        "drift_t1_mean",
        "drift_t1_late_mean",
        "straightness_ratio",
        "early_late_sim",
        "offdiag_ge5_sim",
        "lag_5_sim",
        "lag_10_sim",
        "lag_15_sim",
        "dispersion_from_centroid",
    ]

    lines.append("## 2. 스트림별 Provided vs Withheld 정량 비교 (원본 고차원 공간)")
    for s in streams:
        lines.append("")
        lines.append(f"### 2-{streams.index(s)+1}. `{s}`")
        lines.append("| 지표 | Provided (평균±SD) | Withheld (평균±SD) | 차이 (P-W) | Cohen's dz | Wilcoxon p | t-test p | 우세 (P:W) |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|")
        s_dict = paired_summary.get(s, {})
        for m in key_metrics:
            if m not in s_dict:
                continue
            st = s_dict[m]
            label = METRIC_LABELS_KO.get(m, m)
            lines.append(
                f"| {label} | {_fmt(st['provided_mean'])} ± {_fmt(st['provided_sd'], 3)} | "
                f"{_fmt(st['withheld_mean'])} ± {_fmt(st['withheld_sd'], 3)} | "
                f"{_fmt(st['diff_mean'])} | {_fmt(st['cohens_dz'], 2)} | "
                f"{_fmt(st['wilcoxon_p'], 4)} | {_fmt(st['ttest_p'], 4)} | "
                f"{st['provided_wins']}:{st['withheld_wins']} |"
            )

    if "inner_to_utterance" in paired_summary:
        lines.append("")
        lines.append("## 3. 내면 기록 → 공개 발화 연동성 (Inner-to-Utterance Coupling)")
        lines.append("| 지표 | Provided (평균±SD) | Withheld (평균±SD) | 차이 (P-W) | Cohen's dz | Wilcoxon p | 우세 (P:W) |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|")
        c_dict = paired_summary["inner_to_utterance"]
        for m in [
            "inner_utt_align_mean",
            "inner_to_utt_asym_mean",
            "inner_to_utt_asym_lag_1",
            "inner_to_utt_asym_lag_2",
            "inner_to_utt_asym_lag_3",
            "step_corr_lag_0",
            "step_corr_lag_1",
        ]:
            if m not in c_dict:
                continue
            st = c_dict[m]
            label = METRIC_LABELS_KO.get(m, m)
            lines.append(
                f"| {label} | {_fmt(st['provided_mean'])} ± {_fmt(st['provided_sd'], 3)} | "
                f"{_fmt(st['withheld_mean'])} ± {_fmt(st['withheld_sd'], 3)} | "
                f"{_fmt(st['diff_mean'])} | {_fmt(st['cohens_dz'], 2)} | "
                f"{_fmt(st['wilcoxon_p'], 4)} | {st['provided_wins']}:{st['withheld_wins']} |"
            )

    lines.append("")
    lines.append("## 4. 동일 프로필 조건 간 궤적 차이 (Provided vs Withheld Divergence)")
    lines.append("| 스트림 | 전체 평균 거리 | 초반 5턴 거리 | 후반 5턴 거리 | 중심점(Centroid) 거리 |")
    lines.append("|---|---:|---:|---:|---:|")
    for s in streams:
        cs = cross_summary.get(s, {})
        lines.append(
            f"| `{s}` | {_fmt(cs.get('cross_div_mean'))} | {_fmt(cs.get('cross_div_early_mean'))} | "
            f"{_fmt(cs.get('cross_div_late_mean'))} | {_fmt(cs.get('cross_centroid_div'))} |"
        )

    lines.append("")
    lines.append("## 5. 생성된 산출물")
    lines.append("- `profile_metrics.csv`: 프로필·조건·스트림별 전체 원시 지표")
    lines.append("- `paired_summary.csv` / `paired_summary.json`: 대응표본 통계 검정 요약")
    lines.append("- `turn_curves.csv`: 턴별 시계열 원시 데이터")
    for fp in figure_paths:
        rel = fp.relative_to(out_dir)
        lines.append(f"- `{rel}`")
    lines.append("")
    return "\n".join(lines)
