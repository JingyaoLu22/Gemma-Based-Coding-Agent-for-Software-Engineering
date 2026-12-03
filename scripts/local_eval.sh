#!/usr/bin/env bash
# Evaluate an agent directory on the public tasks, with hosted Gemma standing in for the competition model.
# Usage: scripts/local_eval.sh AGENT_DIR RESULTS_DIR [swegemma eval options, e.g. --task-ids rich_4070 rich_4077]
set -euo pipefail
cd "$(dirname "$0")/.."
AGENT_DIR="${1:?agent directory, e.g. agent or baselines/pi}"
RESULTS_DIR="${2:?results directory, e.g. results/pi}"
shift 2
DATA_DIR="${DATA_DIR:-.cache/reference-data}"
PROXY_PORT="${PROXY_PORT:-8000}"
PYTHON=.venv-harness/bin/python
if [[ -f .env ]]; then
  set -a; source .env; set +a
fi
: "${GEMINI_API_KEY:?set GEMINI_API_KEY in .env}"

"$PYTHON" scripts/gemma_proxy.py --port "$PROXY_PORT" &
PROXY_PID=$!
trap 'kill "$PROXY_PID"' EXIT

# The CLI ignores eval_config.yaml, so pass the agent's per-task limits as flags.
read -r -a LIMITS < <("$PYTHON" -c '
import sys, yaml
limits = yaml.safe_load(open(sys.argv[1]))["evaluation"]
print(*(f"--{key.replace(chr(95), chr(45))} {value}" for key, value in limits.items()))
' "$AGENT_DIR/eval_config.yaml")

OPENAI_BASE_URL="http://127.0.0.1:$PROXY_PORT/v1" LITELLM_LOCAL_MODEL_COST_MAP=True \
  .venv-harness/bin/swegemma eval \
  --tasks "$DATA_DIR/tasks.jsonl" \
  --snapshots-dir "$DATA_DIR/snapshots" \
  --submission-dir "$AGENT_DIR" \
  --results-dir "$RESULTS_DIR" \
  --sandbox docker \
  --display quiet \
  "${LIMITS[@]}" \
  "$@"
