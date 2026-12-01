#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# 임베딩 기반 심리적 궤적 비교 분석 실행 스크립트 (Provided vs Withheld)
#
# 사용법 1 (기본 - analysis/config.json 설정 그대로 실행):
#   ./analysis/run_trajectory_analysis.sh
#
# 사용법 2 (아래 변수 또는 환경변수로 배치/조합 지정):
#   BATCH_ID=1130_044420 COMBO=Q4_neon6_harness3__P4_neon7_harness3 ./analysis/run_trajectory_analysis.sh
#
# 사용법 3 (CLI 인자로 직접 지정):
#   ./analysis/run_trajectory_analysis.sh --batch 1130_235357 --combo Q4_neon6_harness4__P4_neon7_harness4
#   ./analysis/run_trajectory_analysis.sh --batch 1130_235357 --all-combos
#   ./analysis/run_trajectory_analysis.sh --batch 1130_235357 --all-combos --umap
#
# 원격 GPU 임베딩 서버(vllm/serve_qwen3_embedding_4b.sh) 사용 시:
#   ./analysis/run_trajectory_analysis.sh --backend openai --openai-url http://192.168.0.79:18002/v1
# ==============================================================================

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd)"

# 필요 시 여기서 바로 기본 설정을 바꿀 수 있습니다 (비워 두면 config.json 사용)
CONFIG_FILE="${CONFIG_FILE:-${SCRIPT_DIR}/config.json}"
BATCH_ID="${BATCH_ID:-}"
COMBO="${COMBO:-}"

# Python 인터프리터 자동 탐색 (NLP conda env 우선)
PYTHON_BIN="${ANALYSIS_PYTHON:-${EVAL_PYTHON:-${COUNSELING_PYTHON:-}}}"
if [[ -z "$PYTHON_BIN" ]]; then
  if [[ -x /home2/sjyang114/miniconda3/envs/NLP/bin/python ]]; then
    PYTHON_BIN="/home2/sjyang114/miniconda3/envs/NLP/bin/python"
  else
    PYTHON_BIN="python3"
  fi
fi

export PYTHONPATH="${PROJECT_ROOT}${PYTHONPATH:+:${PYTHONPATH}}"
export PYTHONDONTWRITEBYTECODE=1
export TOKENIZERS_PARALLELISM=false
export HF_HUB_OFFLINE="${HF_HUB_OFFLINE:-1}"

CMD=("$PYTHON_BIN" "${SCRIPT_DIR}/run_analysis.py" --config "$CONFIG_FILE")
if [[ -n "$BATCH_ID" ]]; then
  CMD+=(--batch "$BATCH_ID")
fi
if [[ -n "$COMBO" ]]; then
  CMD+=(--combo "$COMBO")
fi

echo "[run] python : $PYTHON_BIN"
echo "[run] config : $CONFIG_FILE"
exec "${CMD[@]}" "$@"
