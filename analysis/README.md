# `analysis/` — 임베딩 기반 심리적 궤적 비교 분석 (Provided vs Withheld)

비공개 기억 제공(`Provided`)과 미제공(`Withheld`) 조건에서 매 턴 생성되는 **내면 기록(`inner`)**, **기억 색인(`episodic_index`)**, **공개 발화(`utterance`)**를 임베딩하여 원본 고차원 공간에서 정량 지표를 계산하고 시각화하는 독립 분석 파이프라인입니다.

> **해석 원칙**: 의미적 유사성(코사인 유사도)은 심리적 일관성과 동일하지 않습니다(예: 반복 교착도 높은 유사도를 보일 수 있음). 본 파이프라인의 수치와 그래프는 기존 정성·블라인드 평가(평가영역 5·6)를 보완하는 보조 지표로 활용합니다.

---

## 빠른 실행

### 1) `analysis/config.json` 편집 후 실행 (권장)
`analysis/config.json`에서 아래 두 군데만 수정하면 인자 없이 바로 실행할 수 있습니다.
- `targets`: 분석할 `batch_id`와 `combos` (`combos: []`면 해당 배치 전체 조합)
- `embedding.vllm_url`: 띄워둔 vLLM 임베딩 서버 주소 (예: `"http://192.168.0.79:18002/v1"` — `/v1`을 생략해도 자동 보정됨)

```bash
cd analysis
./run_trajectory_analysis.sh
# 또는 프로젝트 루트에서:
./analysis/run_trajectory_analysis.sh
```

### 2) CLI 인자로 배치/조합 바로 지정
```bash
# 특정 배치 + 특정 조합
./analysis/run_trajectory_analysis.sh \
  --batch 1130_235357 \
  --combo Q4_neon6_harness4__P4_neon7_harness4

# 특정 배치의 모든 조합
./analysis/run_trajectory_analysis.sh --batch 1130_235357 --all-combos

# 특정 프로필만 빠른 테스트
./analysis/run_trajectory_analysis.sh --batch 1130_044420 --combo Q4_neon6_harness3__P4_neon7_harness3 --profiles gold_021,gold_026

# 선택적 UMAP 2D 사례 그림까지 함께 생성
./analysis/run_trajectory_analysis.sh --batch 1130_235357 --all-combos --umap
```

### 3) GPU 노드에서 vLLM 임베딩 서버를 띄워 빠르게 실행할 때
로컬 CPU 대신 GPU 노드에서 `./vllm/serve_qwen3_embedding_4b.sh`를 실행한 경우, `config.json` 또는 CLI로 `openai` 백엔드를 지정하면 수 초 만에 임베딩됩니다.
```bash
./analysis/run_trajectory_analysis.sh \
  --batch 1130_235357 --all-combos \
  --backend openai \
  --openai-url http://192.168.0.79:18002/v1
```

---

## 주요 설정 (`analysis/config.json`)

| 항목 | 설명 |
|---|---|
| `targets` | 분석할 `{ "batch_id": "...", "combos": [...] }` 목록 (`combos: []`이면 배치 전체 조합) |
| `profiles` | 빈 배열 `[]`이면 모든 완료된 `(provided, withheld)` 쌍 분석, 특정 프로필만 지정 가능 |
| `include_incomplete` | `true`면 생성 중이거나 미완료인 대화도 `min_turns` 이상이면 포함 |
| `streams` | 기본 `["inner", "episodic_index", "utterance"]` (`"withheld_content"` 추가 가능) |
| `embedding.backend` | `"local"` (기본: 로컬 `Qwen3-Embedding-4B`) 또는 `"openai"` (vLLM/OpenAI 호환 서버) |
| `cache_dir` | SQLite 임베딩 캐시(`analysis/.embedding_cache/embeddings.sqlite`) — 재실행·재시각화 시 재임베딩 생략 |
| `visualization.make_joint_pca` | 대표 사례 Joint PCA 2D 궤적 생성 여부 (설명 분산 % 명시) |
| `visualization.make_joint_umap` | 선택적 Joint UMAP 2D 궤적 생성 여부 (기본 `false`) |

---

## 출력 구조 (`analysis/outputs/<batch_id>/<combo>/`)

- `summary.md`: 한국어 정량 요약 리포트 (Provided vs Withheld 대응표본 검정 표 포함)
- `paired_summary.csv` / `paired_summary.json`: 대응표본 평균·SD·차이·Cohen's $d_z$·Wilcoxon $p$·paired t-test $p$
- `profile_metrics.csv`: 프로필 × 조건 × 스트림별 전체 원시 지표
- `turn_curves.csv`: 턴별 인접 유사도·초기 대비 이동 거리·조건 간 거리 시계열 원시 데이터
- `run_meta.json`: 실행 메타데이터, 사용 모델·차원, 제외된 프로필 목록
- `figures/`:
  - `01_timeseries_curves.png`: 원본 고차원 턴별 시계열 곡선 (Mean ± SE)
  - `02_recurrence_heatmaps.png`: 원본 고차원 평균 $T \times T$ 자기유사도 행렬 (`Provided` / `Withheld` / `차이`)
  - `03_inner_utterance_coupling.png`: 내면↔공개 발화 정렬도, 시차 방향성 연동(`inner_t -> utt_{t+k}`), 프로필별 장기 일관성 비교
  - `04_joint_pca_cases/pca_<profile>.png`: 대표 사례 Joint PCA 2D 궤적 (`PC1/PC2` 설명 분산 % 명시)
  - `05_joint_umap_cases/umap_<profile>.png`: (`--umap` 활성화 시) 선택적 Joint UMAP 2D 궤적
