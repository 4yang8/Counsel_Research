#!/usr/bin/env bash
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
python_bin="${EVAL_PYTHON:-${COUNSELING_PYTHON:-python3}}"
if [[ -z "${EVAL_PYTHON:-}${COUNSELING_PYTHON:-}" && -x /home2/sjyang114/miniconda3/envs/NLP/bin/python ]]; then
  python_bin=/home2/sjyang114/miniconda3/envs/NLP/bin/python
fi
exec "$python_bin" "$root/eval/explorer.py" "$@"
