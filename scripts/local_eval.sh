#!/usr/bin/env bash
# Evaluate an agent directory on the public tasks, with hosted Gemma standing in for the competition model:
# on OpenRouter when .env sets OPENROUTER_API_KEY, otherwise on the Gemini API with GEMINI_API_KEY.
# Usage: scripts/local_eval.sh AGENT_DIR RESULTS_DIR [swegemma eval options, e.g. --task-ids rich_4070 rich_4077]
set -euo pipefail
cd "$(dirname "$0")/.."
AGENT_DIR="${1:?agent directory, e.g. agent or baselines/pi}"
RESULTS_DIR="${2:?results directory, e.g. results/pi}"
shift 2
# Defaults: the task data and image with the environment fixes (scripts/local_env/build.py).
# DATA_DIR=.cache/reference-data IMAGE=swebench-sandbox:latest runs on the data as published.
DATA_DIR="${DATA_DIR:-.cache/local-data}"
IMAGE="${IMAGE:-swebench-sandbox:local}"
# The harness caches unpacked wheels in the temp directory under a fixed name, so every data
# directory gets its own temp directory; otherwise one data set's wheels leak into another's runs.
export TMPDIR="$PWD/.cache/tmp/$(basename "$DATA_DIR")"
mkdir -p "$TMPDIR"
PROXY_PORT="${PROXY_PORT:-8000}"
PYTHON=.venv-harness/bin/python
if [[ -f .env ]]; then
  set -a; source .env; set +a
fi
if [[ -z "${OPENROUTER_API_KEY:-}${GEMINI_API_KEY:-}" ]]; then
  echo "Set OPENROUTER_API_KEY or GEMINI_API_KEY in .env" >&2
  exit 1
fi

# PROXY_BASE_URL uses a proxy that is already running, shared with other runs; otherwise this run
# starts its own. PROXY_ARGS passes options to it, e.g. PROXY_ARGS="--max-wait 2400" on the Gemini free tier.
if [[ -n "${PROXY_BASE_URL:-}" ]]; then
  BASE_URL="$PROXY_BASE_URL"
else
  BASE_URL="http://127.0.0.1:$PROXY_PORT/v1"
  "$PYTHON" scripts/gemma_proxy.py --port "$PROXY_PORT" ${PROXY_ARGS:-} &
  PROXY_PID=$!
  trap 'kill "$PROXY_PID" 2>/dev/null' EXIT
  sleep 1
  kill -0 "$PROXY_PID" 2>/dev/null || { echo "The proxy did not start; is port $PROXY_PORT in use?" >&2; exit 1; }
fi

# The CLI ignores eval_config.yaml, so pass the agent's per-task limits as flags.
read -r -a LIMITS < <("$PYTHON" -c '
import sys, yaml
limits = yaml.safe_load(open(sys.argv[1]))["evaluation"]
print(*(f"--{key.replace(chr(95), chr(45))} {value}" for key, value in limits.items()))
' "$AGENT_DIR/eval_config.yaml")

# LiteLLM gives up on a call after 600 seconds by default and sends it again while the proxy still
# retries the first one. The limit must be longer than the proxy's --max-wait.
REQUEST_TIMEOUT="${REQUEST_TIMEOUT:-3000}" \
OPENAI_BASE_URL="$BASE_URL" LITELLM_LOCAL_MODEL_COST_MAP=True \
  "$PYTHON" scripts/swegemma_local.py eval \
  --tasks "$DATA_DIR/tasks.jsonl" \
  --snapshots-dir "$DATA_DIR/snapshots" \
  --submission-dir "$AGENT_DIR" \
  --results-dir "$RESULTS_DIR" \
  --sandbox docker \
  --image "$IMAGE" \
  --display quiet \
  "${LIMITS[@]}" \
  "$@"
