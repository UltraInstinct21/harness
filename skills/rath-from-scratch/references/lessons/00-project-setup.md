# Lesson 00 — Workspace & Project Setup

- **Unit:** 0. Getting Started (Empty Directory to First Red Test)
- **Driving question:** How do we set up a clean Python workspace so everything we build from Lesson 01 to Lesson 18 grows into an installable CLI?
- **Companion blueprint:** [references/project-layout.md](../project-layout.md)
- **Helper scripts:** `<skill_dir>/scripts/scaffold_sandbox.py`, `<skill_dir>/scripts/progress.py`

## Learning Objectives
- Bootstrap a clean Python 3.11+ project from an empty directory with isolated dependencies (`uv` or `venv`), `pyproject.toml`, and `git`.
- Separate **harness source code** (`src/my_harness/`), **offline tests** (`tests/`), and the **target coding sandbox** (`sandbox/`) so the agent never corrupts its own source code.
- Create `.gitignore` *before* the first commit so credentials (`.env`), virtual environments (`.venv/`), and local learning state (`.rath-learning/`) are never leaked.
- Run the first intentional failing test (`add(2, 3) == 5` getting `-1`) that drives the entire course.

## Prerequisites
- An empty folder (e.g., `mkdir my-harness && cd my-harness`) and Python 3.11+.
- Zero LLM API keys required.

## 1. Opening Problem & Prediction (Ask, Then Wait)
Imagine we put our harness Python files, our tests, our API keys, and the buggy `maths.py` file all in the same flat folder with no virtual environment and no `.gitignore`.

**Ask and wait:**
> "Before we run a single command, name TWO things that will go wrong later if (1) our agent runs `edit_file` in the same folder where its own source code lives, and (2) we wait until Lesson 18 to create `.gitignore` and `pyproject.toml`?"

## 2. Environment Check (Guided Step-by-Step)
Have the learner check their environment (or run these read-only checks with their permission):
1. `python3 --version` (confirm Python 3.11+).
2. Check if `uv` is installed (`uv --version`).
   - **Path A (Recommended — `uv`):** Fast, deterministic lockfiles, and matches Rath's own tooling.
   - **Path B (Standard Python `venv` + `pip`):** Zero extra tools needed if they don't have `uv`.

## 3. Core Concept & Tradeoff
- **Mental model — Four clean zones in your workspace:**
  1. `src/my_harness/` — **Your harness package** (starts small, grows lesson by lesson into an installable CLI in Lesson 18).
  2. `tests/` — **Your deterministic offline test suite** (`pytest`), testing every parser, adapter, loop budget, and permission gate without network calls.
  3. `sandbox/` — **The victim codebase** (`maths.py` + `test_maths.py`) that your agent inspects, patches, and tests — isolated so a buggy `edit_file` never destroys your harness!
  4. `fixtures/` — **Saved wire payloads** (OpenAI/Anthropic SSE, fragmented tool calls, branched JSONL, layered config) for zero-cost offline verification.
- **Tradeoff:** Setting up `src/` + `pyproject.toml` takes 2 minutes upfront instead of throwing files in `.`, which pays off from Lesson 03 onward (clean imports in `pytest`, zero `PYTHONPATH` hacks, and effortless packaging in Lesson 18).

## 4. Guided Setup Exercise
Walk the learner through setting up their empty directory (let them run or approve each step):

1. **Initialize Git & `.gitignore` first:**
   - `git init`
   - Create `.gitignore` ignoring `.venv/`, `__pycache__/`, `.pytest_cache/`, `.env`, `*.egg-info/`, `dist/`, and `.rath-learning/`.
2. **Initialize the Python package:**
   - **With `uv`:**
     ```bash
     uv init --package --name my-harness
     uv add --dev pytest
     ```
     *(We will add `httpx` and `pydantic` just-in-time when lessons introduce HTTP streaming and schema validation — or `uv add httpx pydantic` now if preferred.)*
   - **With `venv` + `pip`:**
     ```bash
     python3 -m venv .venv
     source .venv/bin/activate
     pip install pytest
     ```
     And create a minimal `pyproject.toml` declaring `src/my_harness` (check [references/project-layout.md](../project-layout.md) for the exact 12-line template) and run `pip install -e .`.
3. **Scaffold the running task & offline fixtures:**
   - Run `python3 <skill_dir>/scripts/scaffold_sandbox.py --workspace .`
   - Confirm it created `sandbox/maths.py`, `sandbox/test_maths.py`, and `fixtures/*.txt|jsonl|json`.
4. **Initialize course tracking:**
   - Run `python3 <skill_dir>/scripts/progress.py init --track <chosen> --mode <chosen> --start 0 --workspace .`
5. **See the first red test:**
   - Run `uv run pytest sandbox/test_maths.py` (or `pytest sandbox/test_maths.py`).

**Acceptance check:**
- `git status` shows a clean workspace (`.venv/` and `.rath-learning/` ignored).
- `pytest sandbox/test_maths.py` runs and fails with `AssertionError: assert -1 == 5`.
- `python3 -c "import my_harness"` succeeds without setting `PYTHONPATH` manually.

**Graduated Hints:**
- *L1:* "If `import my_harness` raises `ModuleNotFoundError`, did you install the local package in editable mode (`uv sync` or `pip install -e .`)?"
- *L2:* "Check that `src/my_harness/__init__.py` exists and `pyproject.toml` points build/packages at `src/`."
- *L3:* Share the minimal 12-line `pyproject.toml` from [references/project-layout.md](../project-layout.md).

## 5. Deliberate Stress Test
Ask the learner to create a temporary dummy file `.env` containing `DUMMY_KEY=not-a-real-key` and run `git status`.
Confirm `.env` does **not** appear as an untracked file — then delete the dummy `.env`.

## 6. Common Misconceptions
- **"I'll organize into a package at the end."** Moving 15 cross-importing flat files into `src/` in Lesson 18 is painful and breaks tests; starting with `src/my_harness/` takes 2 minutes and stays clean forever.
- **"I need an OpenAI or Anthropic API key before I can start."** False! Every lesson 01–18 runs offline with real wire fixtures, and [references/live-provider-bridge.md](../live-provider-bridge.md) shows how to plug in a live or local `llama.cpp` model whenever you're ready.

## 7. Teach-Back Check & Bridge
**Teach-back (wait for answer):**
> "Why do we keep `sandbox/maths.py` in its own directory separate from `src/my_harness/`, and why did we create `.gitignore` before our very first `git commit`?"

**Bridge to Lesson 01:**
> "Our workspace is ready and `test_maths.py` is red (`add(2, 3)` returns `-1` instead of `5`). Now imagine we send `maths.py` to an LLM for a fix — why does the first word `'Change'` appear on screen while the model is still writing the rest of the sentence?"
