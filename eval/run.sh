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
# evaluation_area: 1=기존 6축, 2=공통 경험 추적, 3=시간적 전개·선택 과정 10축, 4/core=핵심평가영역, real=공개 대화 연결 (eval/config.json)
# 평가 대상 조합과 배치 목록은 eval/config.json의 clients/counselors/batches에서 설정합니다.
# Heavy judging must run on an allocated node; all work is staged locally.
# Override the local work root with EVAL_LOCAL_ROOT when necessary.
export EVAL_LOCAL_ROOT="${EVAL_LOCAL_ROOT:-/local-data/user-data/sjyang114/counsel-eval}"
export PYTHONDONTWRITEBYTECODE=1
exec "$PYTHON_BIN" "$EVAL_DIR/local_run.py" "$@"
