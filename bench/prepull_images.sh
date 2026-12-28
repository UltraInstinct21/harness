#!/usr/bin/env bash
set -euo pipefail

# Pre-pull Docker images for the curated 10-task Terminal-Bench 2.0 slice
# BEFORE starting Colab so zero Compute Units are burned waiting on image pulls.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TASKS_FILE="${1:-$SCRIPT_DIR/tasks_10.txt}"
CACHE_DIR="${HOME}/.cache/harbor/tasks"

if [[ ! -d "$CACHE_DIR" ]]; then
  echo "Harbor cache not found at $CACHE_DIR; downloading terminal-bench@2.0 metadata..."
  harbor download terminal-bench@2.0 --cache
fi

mapfile -t TASKS < <(grep -vE '^\s*(#|$)' "$TASKS_FILE")

echo "Pre-pulling Docker images for ${#TASKS[@]} tasks from $TASKS_FILE..."
python3 - "$CACHE_DIR" "${TASKS[@]}" <<'PY'
import pathlib, subprocess, sys, tomllib

cache_dir = pathlib.Path(sys.argv[1])
wanted = sys.argv[2:]
found = {}
for toml_path in cache_dir.glob("*/*/task.toml"):
    name = toml_path.parent.name
    if name in wanted:
        data = tomllib.loads(toml_path.read_text())
        image = data.get("environment", {}).get("docker_image")
        if image:
            found[name] = image

missing = [t for t in wanted if t not in found]
if missing:
    print("ERROR: tasks not found in Harbor cache:", ", ".join(missing), file=sys.stderr)
    sys.exit(1)

for i, task in enumerate(wanted, 1):
    image = found[task]
    print(f"[{i}/{len(wanted)}] {task} -> docker pull {image}", flush=True)
    subprocess.run(["docker", "pull", image], check=True)
PY
echo "All ${#TASKS[@]} benchmark task images are ready locally."
