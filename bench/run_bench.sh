#!/usr/bin/env bash
set -euo pipefail

# Run Terminal-Bench 2.0 via Harbor against your Colab llama.cpp server (or another provider).
# Usage examples:
#   ./bench/run_bench.sh --smoke
#   ./bench/run_bench.sh --slice --max-duration 300
#   ./bench/run_bench.sh --task fix-git --agent opencode

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
TASKS_FILE="$SCRIPT_DIR/tasks_10.txt"

if [[ -f "$REPO_ROOT/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$REPO_ROOT/.env"
  set +a
fi

MODE="smoke"
AGENT="rath"
MODEL="${MODEL_ID:-qwen4-35b-l4}"
PROVIDER_NAME="${PROVIDER:-llama_cpp}"
CONTEXT_WINDOW="${HARNESS_CONTEXT_WINDOW:-}"
MAX_DURATION="${HARNESS_MAX_DURATION:-}"
ALLOW_OUTSIDE="true"
SINGLE_TASK=""
EXTRA_HARBOR_ARGS=()

while [[ $# -gt 0 ]]; do
  case "$1" in
    --smoke)
      MODE="smoke"
      shift
      ;;
    --slice)
      MODE="slice"
      shift
      ;;
    --full)
      MODE="full"
      shift
      ;;
    --task)
      MODE="task"
      SINGLE_TASK="$2"
      shift 2
      ;;
    --agent)
      AGENT="$2"
      shift 2
      ;;
    --model|-m)
      MODEL="$2"
      shift 2
      ;;
    --provider)
      PROVIDER_NAME="$2"
      shift 2
      ;;
    --context-window)
      CONTEXT_WINDOW="$2"
      shift 2
      ;;
    --max-duration)
      MAX_DURATION="$2"
      shift 2
      ;;
    --strict-workspace)
      ALLOW_OUTSIDE="false"
      shift
      ;;
    --)
      shift
      EXTRA_HARBOR_ARGS+=("$@")
      break
      ;;
    *)
      EXTRA_HARBOR_ARGS+=("$1")
      shift
      ;;
  esac
done

if [[ "$PROVIDER_NAME" == "llama_cpp" && -z "${LLAMA_CPP_BASE_URL:-}" ]]; then
  echo "ERROR: LLAMA_CPP_BASE_URL is not set." >&2
  echo "Start Colab Cells 1-4 and export LLAMA_CPP_BASE_URL and LLAMA_CPP_API_KEY first." >&2
  exit 1
fi

# Build a fresh wheel of the local rath-cli repo for fast (~10s) container installs
if [[ "$AGENT" == "rath" ]]; then
  echo "Building local rath-cli wheel for fast container installs..."
  (cd "$REPO_ROOT" && rm -f dist/rath_cli-*.whl && uv build --wheel --quiet)
  WHEEL_FILE="$(ls -t "$REPO_ROOT"/dist/rath_cli-*.whl | head -n 1)"
  echo "Using wheel: $WHEEL_FILE"
fi

TASK_ARGS=()
case "$MODE" in
  smoke)
    TASK_ARGS=(-i fix-git)
    ;;
  task)
    TASK_ARGS=(-i "$SINGLE_TASK")
    ;;
  slice)
    while IFS= read -r task; do
      TASK_ARGS+=(-i "$task")
    done < <(grep -vE '^\s*(#|$)' "$TASKS_FILE")
    ;;
  full)
    ;;
esac

HARBOR_CMD=(
  harbor run
  -d terminal-bench@2.0
  -n 1
  --n-concurrent-agents 1
  -o "$REPO_ROOT/jobs"
)

if [[ "$AGENT" == "rath" ]]; then
  HARBOR_CMD+=(
    -a bench.harbor_agent:HarnessAgent
    -m "$MODEL"
    --ak "provider=$PROVIDER_NAME"
    --ak "allow_outside_workspace=$ALLOW_OUTSIDE"
    --ak "wheel_path=$WHEEL_FILE"
  )
  if [[ -n "$CONTEXT_WINDOW" ]]; then
    HARBOR_CMD+=(--ak "context_window=$CONTEXT_WINDOW")
  fi
  if [[ -n "$MAX_DURATION" ]]; then
    HARBOR_CMD+=(--ak "max_duration=$MAX_DURATION")
  fi
else
  # Built-in Harbor agent (e.g. opencode)
  HARBOR_CMD+=(
    -a "$AGENT"
    -m "$MODEL"
  )
fi

HARBOR_CMD+=("${TASK_ARGS[@]}" "${EXTRA_HARBOR_ARGS[@]}")

echo "Running: PYTHONPATH=$REPO_ROOT ${HARBOR_CMD[*]}"
PYTHONPATH="$REPO_ROOT${PYTHONPATH:+:$PYTHONPATH}" exec "${HARBOR_CMD[@]}"
