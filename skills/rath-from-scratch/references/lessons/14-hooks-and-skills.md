# Lesson 14 — Hooks, Tools, and Skills

- **Unit:** V. Extensions and Protocols
- **Driving question:** Can a project rule stop an edit?
- **Interactive site:** `https://ultrainstinct21.github.io/rath-cli/#/guide/chapter-13-hooks-and-skills`
- **Reference code (reveal only after attempt):** `src/rath_cli/hooks.py`, `src/rath_cli/skills.py`, `src/rath_cli/extensions.py`

## Learning Objectives
- Distinguish the three extension mechanisms by **who makes the decision**:
  - **Skills** (Markdown instructions loaded progressively -> guide the *model*).
  - **Custom Tools** (typed functions -> give the model a new *action*).
  - **Lifecycle Hooks** (code callbacks -> let the *program* deterministically inspect, modify, or reject steps).
- Implement **fail-closed** `before_tool_execution` hooks that still respect the permission policy afterwards.
- Explain why Markdown skills use **progressive disclosure** (metadata index first, full body on demand).

## Prerequisites
- Lesson 13 completed (config trust boundaries).

## 1. Opening Problem & Prediction (Ask, Then Wait)
Suppose `maths.py` moved to `generated/maths.py` (built from `templates/maths.py.tmpl`).
We add a Markdown skill saying: *"Never edit files inside `generated/`; edit `templates/` instead."*
Yet on a busy turn, the model forgets and emits `edit_file(path="generated/maths.py", ...)`.

**Ask and wait:**
> "Why wasn't a Markdown skill enough to *guarantee* `generated/maths.py` stays untouched? And if we instead write a `before_tool_execution` Python hook that checks the path, two questions: (1) If the hook returns `allow`, should that bypass `read_only` permission mode? (2) If the hook itself raises an unexpected exception (crashes), should the edit go through or be rejected?"

## 2. Offline Experiment
Trace a single `edit_file("generated/maths.py")` call through two pipelines:
1. Hook returns `HookDecision.reject("Edit templates/maths.py.tmpl instead")` -> converted into `ToolResult(tool_call_id=call.id, is_error=True, output=...)` so the model immediately pivots to the template!
2. Hook returns `HookDecision.allow()` while `permission_mode="read_only"` -> `PermissionPolicy` **still** denies it! Hooks can tighten or transform, never weaken permissions.

## 3. Core Concept & Tradeoff
- **Mental model — Choose by decision-maker:**
  - Need to teach the model *how/why* to follow a workflow? -> **Skill** (`SKILL.md` metadata indexed lazily; full body loaded on demand via `load_skill` or `/skill`, keeping context lean!).
  - Need a new deterministic *capability*? -> **Tool** (`@tool` + Pydantic schema).
  - Need a deterministic *policy gate or audit point* in the loop? -> **Hook** (`before_tool_execution` is **fail-closed** — an exception rejects the call; `after_tool_execution` observer errors are logged without breaking the run).
- **Tradeoff:** Python extensions (hooks + custom tools) run with your full process privileges, so only trusted user config may load them — never auto-execute Python extensions from a cloned repository!

## 4. Scoped Implementation Exercise
Ask the learner to build a minimal `HookRegistry` in `hooks.py`:
1. `HookDecision(action: Literal["allow", "modify", "reject"], reason: str = "", updated_args: dict | None = None)`.
2. `run_before_tool(call) -> HookDecision`: runs registered hooks in order; stops on first `"reject"`; catches any exception raised by a hook and converts it to `HookDecision(action="reject", reason="Hook error: ...")` (**fail-closed**).
3. Write a `protect_generated_files` hook that rejects any `write_file`/`edit_file` targeting `generated/`, and wire it *before* `PermissionPolicy` in `ToolRegistry`.

**Acceptance check (`pytest`):**
- `edit_file("generated/maths.py")` is rejected with `tool_call_id` preserved and helpful message pointing to `templates/`.
- A crashing hook (`raise RuntimeError("boom")`) **rejects** the edit (fail-closed), never lets it slip through!
- A hook returning `allow` in `read_only` mode is **still denied** by `PermissionPolicy`.

**Graduated Hints:**
- *L1:* "When a hook rejects a call, what must still be returned to the agent loop so the model's conversation history stays valid?"
- *L2:* "Wrap each hook call in `try / except Exception as exc: return HookDecision('reject', f'Hook failed: {exc}')`."
- *L3:* Outline the 10-line `for hook in self._before_tool:` loop chaining `modify` args and short-circuiting on `reject`.

## 5. Deliberate Stress Test
Register a `modify` hook that rewrites `edit_file("generated/maths.py")` into `edit_file("../../etc/passwd")`!
Verify that **PermissionPolicy AND LocalRuntime path validation run AFTER `before_tool_execution`**, catching the rewritten path!

## 6. Common Misconceptions
- **"Skills are guaranteed guardrails."** Clarify: skills are prompt instructions (probabilistic guidance); hooks + permissions are deterministic enforcement.
- **"Every skill's full text should be pasted into the system prompt at startup."** Clarify: that bloats context! Inject only `{name, description}` metadata and load the full body on demand (progressive disclosure — just like *this* skill you are using right now!).

## 7. Teach-Back Check & Bridge
**Teach-back (wait for answer):**
> "If a `before_tool_execution` hook protecting `generated/` crashes with a `KeyError`, does the edit proceed? What about an `after_tool_execution` logging hook that crashes?"

**Bridge to Lesson 15:**
> "Hooks and custom tools let us extend our agent inside Python. Now what if your team already maintains a separate docs server or database tool running in Node or Go as another process — and that server ALSO exports a tool named `read_file`? How do we integrate external tools without name collisions or privilege confusion?"
