# Optional Live-Provider Bridge (Real or Local LLMs)

All 18 lessons work **100% offline** with bundled fixtures. Use this optional bridge right after **Lesson 06** (first real streaming reply) or **Lesson 09** (watching your own coding agent inspect `sandbox/maths.py`, ask `[y/n]`, patch the bug, and pass `pytest` against a live model!).

---

## 1. Choose a Live Backend

Remind the learner: **never paste real API keys into chat, tests, or git commits.** Load keys from shell environment variables (or a gitignored `.env`).

| Backend | Required Env Vars | Endpoint | Cost |
| :--- | :--- | :--- | :--- |
| **Local `llama.cpp`** *(Zero cost!)* | `LLAMA_CPP_BASE_URL=http://127.0.0.1:8000/v1` | OpenAI-compatible Chat Completions | Free (local) |
| **OpenAI** | `OPENAI_API_KEY` | `https://api.openai.com/v1/chat/completions` | Paid API |
| **OpenRouter** | `OPENROUTER_API_KEY` | `https://openrouter.ai/api/v1/chat/completions` | Free & paid models |
| **Anthropic** | `ANTHROPIC_API_KEY` | `https://api.anthropic.com/v1/messages` | Paid API |

---

## 2. Checkpoint A — Live Streaming Reply (After Lesson 06)

Add `httpx` (`uv add httpx` or `pip install httpx`) and ask the learner to wire **one thin transport wrapper** around the `SSEParser` and normalizer they ALREADY built — without touching downstream consumers!

### Key Transport Details to Teach (Let Learner Implement)
1. **OpenAI-compatible (`OpenAI` / `OpenRouter` / `llama.cpp`):**
   - `POST {base_url}/chat/completions`
   - Headers: `{"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}`
   - Body: `{"model": model_id, "messages": [...], "stream": True, "stream_options": {"include_usage": True}}`
   - Feed `response.aiter_bytes()` through `codecs.getincrementaldecoder("utf-8")()` → `SSEParser` → `OpenAINormalizer`!
2. **Anthropic:**
   - `POST https://api.anthropic.com/v1/messages`
   - Headers: `{"x-api-key": api_key, "anthropic-version": "2023-06-01", "Content-Type": "application/json"}`
   - Body: `{"model": model_id, "max_tokens": 1024, "messages": [...], "stream": True}`
   - Feed `response.aiter_bytes()` through incremental UTF-8 decoder → `SSEParser` → `AnthropicNormalizer`!
3. **Check `response.status_code != 200` BEFORE streaming SSE**, reading the error body and raising a typed `ProviderError` (`401` → `AuthenticationError`, `429` → `RateLimitError`).

**Verification:** Run their CLI once against `sandbox/maths.py` pasted in the prompt. Notice that **zero lines** of their terminal renderer changed when swapping between mock fixture transport, OpenAI, Anthropic, and local `llama.cpp`!

---

## 3. Checkpoint B — Live End-to-End Agent Fix (After Lesson 09)

Once they finish **Lesson 09** (tools + agent loop + permissions), let them watch their own harness solve `sandbox/maths.py` live!

### Safety Checklist Before Running Live Tools
1. Point `LocalRuntime(workspace=Path("sandbox"))` **only at `sandbox/`**, never at `src/my_harness/`.
2. Set `PermissionPolicy(mode="ask")` so every `edit_file` and `shell` call pauses for their `[y/n]` approval.
3. Set `ExecutionBudget(max_turns=6, max_tool_calls=10)` to cap spend and prevent runaway loops.
4. Keep a clean copy of the broken `sandbox/maths.py` (`python3 <skill_dir>/scripts/scaffold_sandbox.py --force --workspace .` resets it anytime!).

### Prompt to Run
> `"Run pytest on test_maths.py, inspect maths.py, fix the bug in add(), and re-run pytest to verify."`

**Watch what happens:**
1. Turn 1: Model calls `read_file("maths.py")` and `read_file("test_maths.py")` (auto-allowed in `ask` mode).
2. Turn 2: Model proposes `edit_file("maths.py", old="return a - b", new="return a + b")` → harness pauses for `[y/n]` → learner approves → `maths.py` updates atomically!
3. Turn 3: Model requests `shell("pytest -q")` → learner approves → `1 passed`!
4. Turn 4: Model returns a concise summary and the loop terminates cleanly with `stop_reason="completed"`.

**Teach-back after Checkpoint B:**
> "Look at the trace you just ran: which parts were decided by the LLM, and which parts were enforced deterministically by your harness?"
