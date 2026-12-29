#!/usr/bin/env bash
set -euo pipefail

# Pre-pull Docker images for Terminal-Bench 4.1 CPU-only (or another Harbor dataset)
# BEFORE starting Colab so zero Compute Units are burned waiting on image pulls.
#
# Usage examples:
#   ./bench/prepull_images.sh                     # Pre-pull the 10-task TB 4.1 slice
#   ./bench/prepull_images.sh --smoke             # Pre-pull just the TB 4.1 smoke task
#   ./bench/prepull_images.sh --batch 1-10        # Pre-pull tasks 1..10 of TB 4.1 CPU-only
#   ./bench/prepull_images.sh --all               # Pre-pull all 63 TB 4.1 CPU-only images
#   ./bench/prepull_images.sh bench/tasks_10.txt --dataset terminal-bench@2.0

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET="${HARBOR_DATASET:-terminal-bench/terminal-bench-cpu-only}"
TASKS_FILE=""
BATCH_RANGE=""
MODE="slice"
CACHE_DIR="${HOME}/.cache/harbor/tasks"
MIN_FREE_GIB="${MIN_FREE_GIB:-4}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dataset|-d)
      DATASET="$2"
      shift 2
      ;;
    --smoke)
      MODE="smoke"
      shift
      ;;
    --slice)
      MODE="slice"
      shift
      ;;
    --all|--full)
      MODE="all"
      shift
      ;;
    --batch)
      MODE="batch"
      BATCH_RANGE="$2"
      shift 2
      ;;
    --tasks-file)
      TASKS_FILE="$2"
      if [[ "$MODE" == "slice" ]]; then
        MODE="file"
      fi
      shift 2
      ;;
    -h|--help)
      sed -n '4,12p' "$0"
      exit 0
      ;;
    *)
      TASKS_FILE="$1"
      MODE="file"
      shift
      ;;
  esac
done

if [[ "$DATASET" == "terminal-bench@2.0" ]]; then
  DEFAULT_SLICE="$SCRIPT_DIR/tasks_10.txt"
  DEFAULT_ALL="$SCRIPT_DIR/tasks_10.txt"
  SMOKE_TASK="fix-git"
  NEED_CACHE_PATH="$CACHE_DIR"
else
  DEFAULT_SLICE="$SCRIPT_DIR/tasks_tb41_10.txt"
  DEFAULT_ALL="$SCRIPT_DIR/tasks_tb41_cpu63.txt"
  SMOKE_TASK="bun-sourcemap-leak"
  NEED_CACHE_PATH="$CACHE_DIR/packages/terminal-bench"
fi

if [[ ! -d "$NEED_CACHE_PATH" ]] || [[ -z "$(find "$NEED_CACHE_PATH" -name task.toml -print -quit 2>/dev/null)" ]]; then
  echo "Harbor cache missing for $DATASET; downloading task metadata..."
  harbor datasets download "$DATASET" --cache
fi

case "$MODE" in
  smoke)
    TASKS=("$SMOKE_TASK")
    ;;
  slice)
    mapfile -t TASKS < <(grep -vE '^\s*(#|$)' "$DEFAULT_SLICE")
    ;;
  all)
    mapfile -t TASKS < <(grep -vE '^\s*(#|$)' "$DEFAULT_ALL")
    ;;
  file)
    mapfile -t TASKS < <(grep -vE '^\s*(#|$)' "$TASKS_FILE")
    ;;
  batch)
    if [[ ! "$BATCH_RANGE" =~ ^([0-9]+)-([0-9]+)$ ]]; then
      echo "ERROR: --batch must be START-END (e.g. --batch 1-10), got '$BATCH_RANGE'." >&2
      exit 1
    fi
    START_IDX="${BASH_REMATCH[1]}"
    END_IDX="${BASH_REMATCH[2]}"
    BATCH_SOURCE="${TASKS_FILE:-$DEFAULT_ALL}"
    mapfile -t ALL_TASKS < <(grep -vE '^\s*(#|$)' "$BATCH_SOURCE")
    TASKS=()
    for (( idx = START_IDX - 1; idx < END_IDX && idx < ${#ALL_TASKS[@]}; idx++ )); do
      TASKS+=("${ALL_TASKS[$idx]}")
    done
    ;;
esac

echo "Pre-pulling Docker images for ${#TASKS[@]} task(s) from $DATASET..."
python3 - "$CACHE_DIR" "$MIN_FREE_GIB" "${TASKS[@]}" <<'PY'
import pathlib, shutil, subprocess, sys, time, tomllib

cache_dir = pathlib.Path(sys.argv[1])
min_free_gib = float(sys.argv[2])
wanted = sys.argv[3:]
found = {}

# Support both Harbor Hub package layout (packages/<org>/<task>/<sha>/task.toml)
# and legacy cache layout (<hash>/<task>/task.toml).
for toml_path in cache_dir.glob("packages/*/*/*/task.toml"):
    name = toml_path.parent.parent.name
    if name in wanted and name not in found:
        data = tomllib.loads(toml_path.read_text())
        image = data.get("environment", {}).get("docker_image")
        if image:
            found[name] = image

for toml_path in cache_dir.glob("*/*/task.toml"):
    name = toml_path.parent.name
    if name in wanted and name not in found:
        data = tomllib.loads(toml_path.read_text())
        image = data.get("environment", {}).get("docker_image")
        if image:
            found[name] = image

missing = [t for t in wanted if t not in found]
if missing:
    print("ERROR: tasks not found in Harbor cache:", ", ".join(missing), file=sys.stderr)
    sys.exit(1)

free_gib = shutil.disk_usage("/").free / (1024 ** 3)
print(f"Free disk space on /: {free_gib:.1f} GiB (safety floor: {min_free_gib:.1f} GiB)")
if free_gib < 15.0 and len(wanted) > 10:
    print(
        "WARNING: Low free disk space. Consider pre-pulling in smaller batches "
        "(e.g. --batch 1-8) and running 'docker image prune -a -f' between batches.",
        file=sys.stderr,
    )

for i, task in enumerate(wanted, 1):
    image = found[task]
    if subprocess.run(["docker", "image", "inspect", image], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
        print(f"[{i}/{len(wanted)}] {task} -> already present locally", flush=True)
        continue
    free_gib = shutil.disk_usage("/").free / (1024 ** 3)
    if free_gib < min_free_gib:
        print(
            f"STOPPING before [{i}/{len(wanted)}] {task}: only {free_gib:.1f} GiB free on / "
            f"(below {min_free_gib:.1f} GiB safety floor). Remove old TB images to free space.",
            file=sys.stderr,
        )
        sys.exit(2)
    print(f"[{i}/{len(wanted)}] {task} -> docker pull {image} (free: {free_gib:.1f} GiB)", flush=True)
    for attempt in range(1, 4):
        res = subprocess.run(["docker", "pull", image])
        if res.returncode == 0:
            break
        if attempt == 3:
            sys.exit(res.returncode)
        print(f"  pull failed (attempt {attempt}/3); retrying in 5s...", flush=True)
        time.sleep(5)
PY
echo "Requested ${#TASKS[@]} benchmark task image(s) are ready locally."
