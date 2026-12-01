#!/usr/bin/env bash
set -euo pipefail
EVAL_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
if [[ -n "${EVAL_PYTHON:-}" ]]; then
  PYTHON_BIN="$EVAL_PYTHON"
elif [[ -x /home2/sjyang114/miniconda3/envs/NLP/bin/python ]]; then
  PYTHON_BIN=/home2/sjyang114/miniconda3/envs/NLP/bin/python
else
  PYTHON_BIN=python3
fi
# evaluation_area: 1=기존 6축, 2=공통 경험 추적, 3=시간적 전개·선택 과정 10축, 4/core=핵심평가영역, 5/area5=전체 대화 내면·공개 8축(공개 앵커 고정), 6/area6=공개·내면 대칭 페어 비교, area_final=3대축 통합 평가(final_mode: single|pairwise 선택), real=공개 대화 연결, scope=상담scope유형분석, scope_strict/real_strict=엄격 판정 추가 (eval/config.json)
# 이번 중간평가의 배치·조합과 부분 대화 포함 여부는 아래 설정 파일에서 관리합니다.
EVAL_CONFIG="$EVAL_DIR/config.json"
# Heavy judging must run on an allocated node; all work is staged locally.
# Override the local work root with EVAL_LOCAL_ROOT when necessary.
export EVAL_LOCAL_ROOT="${EVAL_LOCAL_ROOT:-/local-data/user-data/sjyang114/counsel-eval}"
export PYTHONDONTWRITEBYTECODE=1
exec "$PYTHON_BIN" "$EVAL_DIR/local_run.py" --config "$EVAL_CONFIG" "$@"
