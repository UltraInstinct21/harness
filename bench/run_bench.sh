#!/usr/bin/env bash
set -euo pipefail

# Run Terminal-Bench 4.1 CPU-only (or another Harbor dataset) against Colab llama.cpp.
# Defaults are tuned for Colab G4 (UD-Q8_K_XL, auto-probed 64k n_ctx) with a 10-minute (600s) cap
# and overlapped container setup (-n 2 --n-concurrent-agents 1). Use --g4-2x for 2 parallel slots.
#
# Usage examples:
#   ./bench/run_bench.sh --smoke
#   ./bench/run_bench.sh --slice --g4-2x --job-name tb41-g4-slice10
#   ./bench/run_bench.sh --batch 1-10 --g4-2x --job-name tb41-g4-b1
#   ./bench/run_bench.sh --full --g4-2x --job-name tb41-g4-full
#   ./bench/run_bench.sh --l4 --smoke --job-name tb41-l4-smoke
#   ./bench/run_bench.sh --dataset terminal-bench@2.0 --slice --max-duration 300

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

# Preserve caller-exported overrides so .env acts as defaults rather than clobbering them.
_ENV_LLAMA_CPP_BASE_URL="${LLAMA_CPP_BASE_URL:-}"
_ENV_LLAMA_CPP_API_KEY="${LLAMA_CPP_API_KEY:-}"
_ENV_PROVIDER="${PROVIDER:-}"
_ENV_MODEL_ID="${MODEL_ID:-}"
_ENV_HARNESS_CONTEXT_WINDOW="${HARNESS_CONTEXT_WINDOW:-}"
_ENV_HARNESS_MAX_DURATION="${HARNESS_MAX_DURATION:-}"

if [[ -f "$REPO_ROOT/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$REPO_ROOT/.env"
  set +a
fi

[[ -n "$_ENV_LLAMA_CPP_BASE_URL" ]] && export LLAMA_CPP_BASE_URL="$_ENV_LLAMA_CPP_BASE_URL"
[[ -n "$_ENV_LLAMA_CPP_API_KEY" ]] && export LLAMA_CPP_API_KEY="$_ENV_LLAMA_CPP_API_KEY"
[[ -n "$_ENV_PROVIDER" ]] && export PROVIDER="$_ENV_PROVIDER"
[[ -n "$_ENV_MODEL_ID" ]] && export MODEL_ID="$_ENV_MODEL_ID"
[[ -n "$_ENV_HARNESS_CONTEXT_WINDOW" ]] && export HARNESS_CONTEXT_WINDOW="$_ENV_HARNESS_CONTEXT_WINDOW"
[[ -n "$_ENV_HARNESS_MAX_DURATION" ]] && export HARNESS_MAX_DURATION="$_ENV_HARNESS_MAX_DURATION"

DATASET="${HARBOR_DATASET:-terminal-bench/terminal-bench-cpu-only}"
MODE="smoke"
AGENT="rath"
MODEL="${BENCH_MODEL:-unsloth/Qwen4-35B-A3B-GGUF:UD-Q8_K_XL}"
PROVIDER_NAME="${BENCH_PROVIDER:-${PROVIDER:-llama_cpp}}"
CONTEXT_WINDOW="${HARNESS_CONTEXT_WINDOW:-}"
CONTEXT_WINDOW_SET="false"
if [[ -n "$CONTEXT_WINDOW" ]]; then
  CONTEXT_WINDOW_SET="true"
fi
MAX_DURATION="${HARNESS_MAX_DURATION:-600}"
N_CONCURRENT="${HARBOR_N_CONCURRENT:-2}"
N_CONCURRENT_AGENTS="${HARBOR_N_CONCURRENT_AGENTS:-1}"
ALLOW_OUTSIDE="true"
SINGLE_TASK=""
TASKS_FILE_OVERRIDE=""
BATCH_RANGE=""
JOB_NAME=""
DRY_RUN="false"
EXTRA_HARBOR_ARGS=()

usage() {
  cat <<'EOF'
Usage: ./bench/run_bench.sh [options] [-- extra harbor args]

Selection modes (default: --smoke):
  --smoke                   Run 1 smoke task (bun-sourcemap-leak for TB 4.1; fix-git for TB 2.0)
  --slice                   Run curated 10-task slice (tasks_tb41_10.txt for TB 4.1)
  --batch START-END         Run 1-indexed task range from tasks_tb41_cpu63.txt (e.g. 1-15)
  --full                    Run all tasks in the dataset
  --task NAME               Run a single named task

Runtime options:
  --g4                      Preset: UD-Q8_K_XL, -n 2, 1 agent slot (matches qwen4-35b-high)
  --g4-2x                   Preset: UD-Q8_K_XL, -n 3, 2 agent slots, 65536 ctx/slot (matches qwen4-35b-g4-2x)
  --l4                      Preset: UD-IQ4_XS, -n 2, 1 agent slot (matches qwen4-35b-l4)
  --dataset ID              Harbor dataset (default: terminal-bench/terminal-bench-cpu-only)
  --agent NAME              Agent to run: rath (default) or a built-in Harbor agent (e.g. opencode)
  --model, -m ID            Model ID (default: unsloth/Qwen4-35B-A3B-GGUF:UD-Q8_K_XL; override via BENCH_MODEL or -m)
  --provider NAME           Harness provider (default: llama_cpp)
  --context-window TOKENS   Override Harness context window (default: auto-probed from llama.cpp /props)
  --max-duration SECONDS    Per-task time cap in seconds (default: 600 = 10 min)
  --n-concurrent, -n N      Concurrent Harbor trials for setup/verify overlap (default: 2)
  --n-concurrent-agents N   Concurrent agent LLM streams (default: 1; use 2 with qwen4-35b-g4-2x)
  --job-name NAME           Explicit Harbor job directory name under jobs/
  --strict-workspace        Disable --allow-outside-workspace
  --dry-run                 Print the Harbor command without building wheel or running
  -h, --help                Show this help message
EOF
}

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
    --batch)
      MODE="batch"
      BATCH_RANGE="$2"
      shift 2
      ;;
    --tasks-file)
      TASKS_FILE_OVERRIDE="$2"
      shift 2
      ;;
    --task)
      MODE="task"
      SINGLE_TASK="$2"
      shift 2
      ;;
    --g4)
      MODEL="unsloth/Qwen4-35B-A3B-GGUF:UD-Q8_K_XL"
      N_CONCURRENT="2"
      N_CONCURRENT_AGENTS="1"
      shift
      ;;
    --g4-2x)
      MODEL="unsloth/Qwen4-35B-A3B-GGUF:UD-Q8_K_XL"
      N_CONCURRENT="3"
      N_CONCURRENT_AGENTS="2"
      if [[ "$CONTEXT_WINDOW_SET" == "false" ]]; then
        CONTEXT_WINDOW="65536"
      fi
      shift
      ;;
    --l4)
      MODEL="unsloth/Qwen4-35B-A3B-GGUF:UD-IQ4_XS"
      N_CONCURRENT="2"
      N_CONCURRENT_AGENTS="1"
      shift
      ;;
    --dataset|-d)
      DATASET="$2"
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
      CONTEXT_WINDOW_SET="true"
      shift 2
      ;;
    --max-duration)
      MAX_DURATION="$2"
      shift 2
      ;;
    --n-concurrent|-n)
      N_CONCURRENT="$2"
      shift 2
      ;;
    --n-concurrent-agents)
      N_CONCURRENT_AGENTS="$2"
      shift 2
      ;;
    --job-name)
      JOB_NAME="$2"
      shift 2
      ;;
    --strict-workspace)
      ALLOW_OUTSIDE="false"
      shift
      ;;
    --dry-run)
      DRY_RUN="true"
      shift
      ;;
    -h|--help)
      usage
      exit 0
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

# Leave CONTEXT_WINDOW empty unless explicitly passed so LlamaCppProvider.probe_context_window()
# reads the live n_ctx directly from llama-server's /props endpoint.

if [[ "$DATASET" == "terminal-bench@2.0" ]]; then
  SMOKE_TASK="fix-git"
  SLICE_FILE="$SCRIPT_DIR/tasks_10.txt"
  ALL_TASKS_FILE="$SCRIPT_DIR/tasks_10.txt"
else
  SMOKE_TASK="bun-sourcemap-leak"
  SLICE_FILE="$SCRIPT_DIR/tasks_tb41_10.txt"
  ALL_TASKS_FILE="$SCRIPT_DIR/tasks_tb41_cpu63.txt"
fi

if [[ -n "$TASKS_FILE_OVERRIDE" ]]; then
  SLICE_FILE="$TASKS_FILE_OVERRIDE"
  ALL_TASKS_FILE="$TASKS_FILE_OVERRIDE"
fi

if [[ "$DRY_RUN" != "true" && "$PROVIDER_NAME" == "llama_cpp" && -z "${LLAMA_CPP_BASE_URL:-}" ]]; then
  echo "ERROR: LLAMA_CPP_BASE_URL is not set." >&2
  echo "Start Colab Cells 1-4 (select qwen4-35b-l4) and export LLAMA_CPP_BASE_URL and LLAMA_CPP_API_KEY first." >&2
  exit 1
fi

WHEEL_FILE="$REPO_ROOT/dist/rath_cli-0.1.0-py3-none-any.whl"
# Build a fresh wheel of the local rath-cli repo for fast (~10s) container installs
if [[ "$AGENT" == "rath" && "$DRY_RUN" != "true" ]]; then
  echo "Building local rath-cli wheel for fast container installs..."
  (cd "$REPO_ROOT" && rm -f dist/rath_cli-*.whl && uv build --wheel --quiet)
  WHEEL_FILE="$(ls -t "$REPO_ROOT"/dist/rath_cli-*.whl | head -n 1)"
  echo "Using wheel: $WHEEL_FILE"
fi

_format_task_pattern() {
  local task="$1"
  # Harbor Hub package datasets (org/name) have task IDs shaped as "org/task-name",
  # so bare names need a "*/" prefix for fnmatch() in Harbor's -i filter.
  if [[ "$DATASET" == */* && "$task" != */* && "$task" != *\** ]]; then
    printf '*/%s' "$task"
  else
    printf '%s' "$task"
  fi
}

TASK_ARGS=()
case "$MODE" in
  smoke)
    TASK_ARGS=(-i "$(_format_task_pattern "$SMOKE_TASK")")
    ;;
  task)
    TASK_ARGS=(-i "$(_format_task_pattern "$SINGLE_TASK")")
    ;;
  slice)
    while IFS= read -r task; do
      TASK_ARGS+=(-i "$(_format_task_pattern "$task")")
    done < <(grep -vE '^\s*(#|$)' "$SLICE_FILE")
    ;;
  batch)
    if [[ ! "$BATCH_RANGE" =~ ^([0-9]+)-([0-9]+)$ ]]; then
      echo "ERROR: --batch must be START-END (1-indexed, e.g. --batch 1-15), got '$BATCH_RANGE'." >&2
      exit 1
    fi
    START_IDX="${BASH_REMATCH[1]}"
    END_IDX="${BASH_REMATCH[2]}"
    if (( START_IDX < 1 || END_IDX < START_IDX )); then
      echo "ERROR: Invalid --batch range '$BATCH_RANGE'." >&2
      exit 1
    fi
    mapfile -t ALL_TASKS < <(grep -vE '^\s*(#|$)' "$ALL_TASKS_FILE")
    if (( START_IDX > ${#ALL_TASKS[@]} )); then
      echo "ERROR: --batch start $START_IDX exceeds task count (${#ALL_TASKS[@]})." >&2
      exit 1
    fi
    for (( idx = START_IDX - 1; idx < END_IDX && idx < ${#ALL_TASKS[@]}; idx++ )); do
      TASK_ARGS+=(-i "$(_format_task_pattern "${ALL_TASKS[$idx]}")")
    done
    ;;
  full)
    ;;
esac

HARBOR_CMD=(
  harbor run
  -d "$DATASET"
  -n "$N_CONCURRENT"
  --n-concurrent-agents "$N_CONCURRENT_AGENTS"
  -o "$REPO_ROOT/jobs"
)

if [[ -n "$JOB_NAME" ]]; then
  HARBOR_CMD+=(--job-name "$JOB_NAME")
fi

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
if [[ "$DRY_RUN" == "true" ]]; then
  exit 0
fi
PYTHONPATH="$REPO_ROOT${PYTHONPATH:+:$PYTHONPATH}" exec "${HARBOR_CMD[@]}"
