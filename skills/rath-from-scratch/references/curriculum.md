# Rath from Scratch — Curriculum & Learning Tracks

This curriculum mirrors the 18-lesson interactive course at `https://ultrainstinct21.github.io/rath-cli/` and the reference Python implementation in `https://github.com/UltraInstinct21/rath-cli`.

All 18 lessons revolve around **one concrete task**: a Python file `maths.py` containing `def add(a, b): return a - b`, and `test_maths.py` expecting `add(2, 3) == 5`. Early lessons paste the code into a prompt; middle lessons let the model inspect, patch (with approval), and verify it; later lessons make the agent persistent, context-bounded, configurable, extensible, editor-ready, concurrent, and distributable.

---

## Learning Tracks

Help the learner choose a track during onboarding (they can switch anytime):

| Track (`--track`) | Lessons | Outcome | Best For |
| :--- | :--- | :--- | :--- |
| **Core Agent** (`core`) | `00`–`09` | Empty folder to a working, multi-provider coding agent with streaming, SSE parsing, validated tools, budgeted agent loop, and permission gates. | Anyone who wants to understand what turns a chatbot into a real coding agent fast. |
| **Production Harness** (`production`) | `00`–`13` | Adds TUI + headless JSONL modes, parent-linked branched session persistence, context compaction, trust-filtered layered config, and structured observability. | Engineers building reliable daily-driver or CI agents. |
| **Full Mastery** (`full`) | `00`–`18` | Complete Rath architecture: hooks/skills, MCP external tools, ACP editor protocol, parallel read execution, and clean packaging/auth. | Learners aiming for deep systems mastery of modern coding agents. |
| **Targeted Deep Dive** (`custom`) | Any subset | Jump straight to a topic (e.g., `05` SSE, `06` Providers, `11` Sessions, `12` Compaction, `15` MCP, `16` ACP) after verifying prerequisites. | Experienced devs fixing a specific gap or auditing their own harness. |

Use [references/project-layout.md](project-layout.md) to grow one cohesive `src/my_harness/` package from Lesson 00 through Lesson 18, and [references/live-provider-bridge.md](live-provider-bridge.md) whenever the learner wants an optional live-model checkpoint (after Lesson 06 or Lesson 09).

---

## Full Syllabus (Setup + 18 Lessons)

### Unit 0 — Getting Started
| # | Lesson File | Driving Question | Core Invariant Built | Interactive Site Anchor |
| :-: | :--- | :--- | :--- | :--- |
| 00 | `references/lessons/00-project-setup.md` | How do we set up a clean workspace from an empty folder? | Isolated `src/my_harness/`, `.gitignore`, `pyproject.toml`, failing `sandbox/test_maths.py` | `#/guide/chapter-0-first-stream` |

### Unit I — Streaming and Memory
| # | Lesson File | Driving Question | Core Invariant Built | Interactive Site Anchor |
| :-: | :--- | :--- | :--- | :--- |
| 01 | `references/lessons/01-streaming.md` | Why can I see a reply before it finishes? | Incremental text deltas + immediate flush | `#/guide/chapter-0-first-stream` |
| 02 | `references/lessons/02-conversation-memory.md` | Why did it forget the function? | Stateless HTTP + atomic history rollback on failure | `#/guide/chapter-1-multi-turn-loop` |

### Unit II — Reliable Model Clients
| # | Lesson File | Driving Question | Core Invariant Built | Interactive Site Anchor |
| :-: | :--- | :--- | :--- | :--- |
| 03 | `references/lessons/03-parsing-and-testing.md` | Can we reproduce a broken reply offline? | Pure parsing separated from I/O + saved fixtures | `#/guide/chapter-2-pure-parser-tests` |
| 04 | `references/lessons/04-client-and-cli.md` | Why take printing out of the client? | Async generator yielding data + `aclosing` cleanup | `#/guide/chapter-3-library-vs-cli` |
| 05 | `references/lessons/05-sse-framing.md` | What if a read ends halfway through an event? | WHATWG SSE stateful buffering, split `\r\n`, cancellation | `#/guide/chapter-4-sse-cancellation-tests` |
| 06 | `references/lessons/06-provider-adapters.md` | Why did switching models break the display? | `ModelProvider` Protocol + edge normalization to shared events | `#/guide/chapter-5-provider-abstraction` |

### Unit III — Tools and the Agent Loop
| # | Lesson File | Driving Question | Core Invariant Built | Interactive Site Anchor |
| :-: | :--- | :--- | :--- | :--- |
| 07 | `references/lessons/07-tool-calling.md` | Can the model read a file itself? | Fragmented JSON accumulation, schema validation, call-ID pairing | `#/guide/chapter-6-native-tool-calling` |
| 08 | `references/lessons/08-agent-loop.md` | Who takes the next turn? | Multi-turn tool feedback loop + explicit budgets & stop reasons | `#/guide/chapter-7-core-agent-loop` |
| 09 | `references/lessons/09-permissions-runtime.md` | Should a suggested edit run automatically? | Policy gate (`allow`/`ask`/`deny`) + workspace path boundary | `#/guide/chapter-8-runtime-tools-permissions` |

### Unit IV — Sessions and Configuration
| # | Lesson File | Driving Question | Core Invariant Built | Interactive Site Anchor |
| :-: | :--- | :--- | :--- | :--- |
| 10 | `references/lessons/10-tui-and-headless.md` | Can a terminal and a script share an agent? | UI-free `AgentEvent` stream feeding TUI and clean stdout JSONL | `#/guide/chapter-9-tui-and-headless-cli` |
| 11 | `references/lessons/11-session-persistence.md` | What should survive a restart? | Parent-linked JSONL branch tree + non-re-executing safe replay | `#/guide/chapter-10-session-persistence` |
| 12 | `references/lessons/12-context-compaction.md` | What fits in the next request? | Output reservation + threshold compaction + `size < used` guard | `#/guide/chapter-11-context-compaction` |
| 13 | `references/lessons/13-config-observability.md` | Whose settings win when a run starts? | Trust-filtered project config + correlated JSONL run diagnostics | `#/guide/chapter-12-config-and-observability` |

### Unit V — Extensions and Protocols
| # | Lesson File | Driving Question | Core Invariant Built | Interactive Site Anchor |
| :-: | :--- | :--- | :--- | :--- |
| 14 | `references/lessons/14-hooks-and-skills.md` | Can a project rule stop an edit? | Choosing skills vs tools vs fail-closed pre-execution hooks | `#/guide/chapter-13-hooks-and-skills` |
| 15 | `references/lessons/15-mcp-external-tools.md` | Which `read_file` did the model call? | Deterministic `mcp__<server>__<tool>` namespacing + trust isolation | `#/guide/chapter-14-mcp` |
| 16 | `references/lessons/16-acp-editor-sessions.md` | Who approves an edit in the editor? | ACP JSON-RPC over stdio + session-scoped permission grants | `#/guide/chapter-15-acp` |

### Unit VI — Concurrency and Release
| # | Lesson File | Driving Question | Core Invariant Built | Interactive Site Anchor |
| :-: | :--- | :--- | :--- | :--- |
| 17 | `references/lessons/17-parallel-tool-calls.md` | Which calls can run together? | Adjacent safe-read batching, semaphore cap, request-order results | `#/guide/chapter-16-parallel-tools` |
| 18 | `references/lessons/18-release-and-auth.md` | Which key will the installed CLI use? | Separated settings vs `0600` credentials + env-first precedence | `#/guide/chapter-17-release` |

---

## Reference Codebase Pointers (Inspect Only After Learner Attempts)

When a learner finishes a lesson or asks "how does production Rath do this?", point them to the exact module in `UltraInstinct21/rath-cli`:

- **SSE framing:** `src/rath_cli/sse.py` (`SSEParser`, `iter_sse_events`)
- **Providers & Protocol:** `src/rath_cli/provider/base.py`, `openai.py`, `anthropic.py`, `registry.py`
- **Tools & Accumulation:** `src/rath_cli/tools/accumulator.py`, `registry.py`, `fs.py`, `builtin.py`
- **Agent Loop & Budgets:** `src/rath_cli/agent/loop.py`, `state.py`, `events.py`
- **Permissions & Runtime:** `src/rath_cli/permissions.py`, `src/rath_cli/runtime/local.py`
- **CLI & TUI:** `src/rath_cli/cli/headless.py`, `tui.py`, `app.py`
- **Sessions:** `src/rath_cli/session/jsonl.py`, `models.py`, `redaction.py`
- **Context & Compaction:** `src/rath_cli/context.py`
- **Config & Observability:** `src/rath_cli/config.py`, `observability.py`, `accounting.py`
- **Hooks & Skills:** `src/rath_cli/hooks.py`, `skills.py`, `extensions.py`
- **MCP & ACP:** `src/rath_cli/mcp/client.py`, `src/rath_cli/acp/agent.py`, `mapping.py`
- **Auth & Packaging:** `src/rath_cli/auth.py`, `pyproject.toml`

---

## Capstone Challenge (After Lesson 09 or Lesson 18)

When the learner completes their chosen track, offer an unguided capstone:

- **Core Capstone (post-Lesson 09):** Build a fresh 1-file or small-package agent that starts on a broken 2-file Python repo, reads both files, proposes a fix, asks the user `[y/n]`, applies the patch, runs `pytest`, and stops cleanly under `--max-turns 5` — verified against a deterministic offline mock provider and optionally one live model call.
- **Full Capstone (post-Lesson 18):** Add one custom capability to their own harness (e.g., a new provider adapter, a fail-closed `before_tool_execution` secret guard, or a tiny custom MCP tool server) with full offline tests and zero edits to the core loop.
