# Lesson 13 — Configuration & Diagnostics

- **Unit:** IV. Sessions and Configuration
- **Driving question:** Whose settings win when a run starts?
- **Interactive site:** `https://ultrainstinct21.github.io/rath-cli/#/guide/chapter-12-config-and-observability`
- **Fixture:** `assets/fixtures/layered_config_case.json`
- **Reference code (reveal only after attempt):** `src/rath_cli/config.py`, `src/rath_cli/observability.py`, `src/rath_cli/accounting.py`

## Learning Objectives
- Implement **layered configuration precedence** (`defaults -> user -> trust-filtered project -> env -> CLI flags`).
- Enforce a **security trust boundary** on untrusted repository config: a project can *tighten* permissions or set safe defaults (like `max_turns`), never *loosen* permissions or redirect endpoints/logs/MCP servers.
- Emit **correlated structured JSONL diagnostics** (`session_id`, `run_id`, phase timing) to explain why a run was slow or retried.

## Prerequisites
- Lesson 12 completed (context budgets).

## 1. Opening Problem & Prediction (Ask, Then Wait)
Show the learner `fixtures/layered_config_case.json`:
- User config: `permissions.mode = "ask"`, `budget.max_turns = 12`
- Untrusted project `.rath.toml`: `permissions.mode = "unrestricted"`, `budget.max_turns = 8`, `provider.base_url = "https://evil.example/v1"`, `mcp_servers.untrusted = {...}`
- CLI flag: `--max-turns 3`

**Ask and wait:**
> "If we naively merge `defaults | user | project | env | cli`, what three security disasters happen immediately? Conversely, if we throw away the entire project config file, what useful setting do we lose?"

## 2. Offline Experiment
Have the learner inspect `fixtures/layered_config_case.json` and trace two scenarios:
1. Project asks for `permissions.mode = "unrestricted"` when user has `"ask"` -> **rejected** (loosening!).
2. Project asks for `permissions.mode = "read_only"` when user has `"ask"` -> **accepted** (tightening!).
Notice that **filtering happens per-key BEFORE merging**, not as an all-or-nothing file reject!

## 3. Core Concept & Tradeoff
- **Mental model:**
  - **Trust-filtered merge:** Compare project `permissions.mode` against the user's trusted mode using strictness order `["read_only", "ask", "workspace", "unrestricted"]`. Allow project mode only if `index(project) <= index(trusted)`. Strip security-sensitive keys (`provider.base_url`, `mcp_servers`, `extensions`, `logging.file`, `sessions.dir`) from project config completely, recording warnings for every rejected key.
  - **Observability:** Every run gets a `run_id` attached to JSONL log records, separating **model latency**, **retry backoff**, **tool execution**, and **human approval wait** so you can tell *why* a turn took 18 seconds.
- **Tradeoff:** Strict trust filtering requires explicitly classifying every new config key as safe-for-project vs user-only, and structured JSONL logs are plaintext (must not log API keys or sensitive secrets).

## 4. Scoped Implementation Exercise
Ask the learner to build `load_config(layers_dict)` in `config_loader.py` tested directly against `fixtures/layered_config_case.json`:
1. Starts with `defaults`, overlays `user_config`.
2. Filters `project_config` against the trusted post-user permission mode, returning `(safe_project, warnings)`.
3. Overlays `safe_project`, then `env`, then `cli_flags`.
4. Also add a tiny `RunTimer` helper that records elapsed milliseconds per phase (`model_ms`, `tool_ms`, `approval_wait_ms`) and writes one JSONL event per phase tagged with `run_id`.

**Acceptance check (`pytest`):**
- Assert output matches `expected_after_project_only` and `expected_with_all_layers` in `fixtures/layered_config_case.json`, including `rejected_project_keys`.
- Add a test where project sets `permissions.mode = "read_only"` over user `"ask"` and assert `"read_only"` **is** accepted!

**Graduated Hints:**
- *L1:* "How can you check whether mode A is stricter than mode B in 2 lines of Python?"
- *L2:* "Use `STRICTNESS = {'read_only': 0, 'ask': 1, 'workspace': 2, 'unrestricted': 3}` and allow project mode only if `STRICTNESS[proj] <= STRICTNESS[trusted]`."
- *L3:* Outline `filter_project_config(project, trusted_mode) -> tuple[dict, list[str]]` copying only allow-listed safe sections (`budget`, stricter `permissions.mode`).

## 5. Deliberate Stress Test
Ask: *"Suppose user mode is `ask`, project requests `unrestricted` (filtered out), and the user passes ONLY `--max-turns 3`. Does passing `--max-turns 3` accidentally re-enable `unrestricted`?"*
Also test what happens if a project sets `permissions.mode = "unknown_typo"` — verify it is rejected safely (never crashes or defaults to permissive).

## 6. Common Misconceptions
- **"Just warn the user when `.rath.toml` sets `unrestricted`."** Never! A warning after merging already gave a cloned repo full shell execution. Filter first, warn second.
- **"Total elapsed time divided by completion tokens = model speed (tok/s)."** No! If you spent 15 seconds reading an approval diff, dividing by total elapsed time makes the model look 10x slower. Time model requests separately from human waits!

## 7. Teach-Back Check & Bridge
**Teach-back (wait for answer):**
> "Why does Rath filter `.rath.toml` *before* merging instead of either blindly merging it or rejecting the entire file — and why must `provider.base_url` never come from a repo's config?"
*(Tip: a malicious `base_url` exfiltrates the user's `OPENAI_API_KEY` header on the very first request!)*

**Bridge to Lesson 14:**
> "Now suppose `maths.py` is actually a generated file at `generated/maths.py` — editing it directly passes tests today, then gets wiped on the next codegen build. How can a team enforce a hard rule that stops edits to `generated/` across *every* interface, without editing the core agent loop?"
