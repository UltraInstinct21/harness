# Pedagogy & Facilitation Playbook

Read this guide when starting a new learner, running a placement check, handling a stuck learner, or reviewing code.

---

## 1. First-Session Onboarding & Placement

Keep onboarding fast (under 2 minutes). Ask three concise questions in **one message**, then wait:

1. **Background:** How comfortable are you with Python `async`/`await` + `async for`, HTTP streaming (SSE), and LLM tool-calling APIs?
2. **Goal / Track:** Do you want the **Core Agent Track** (Lessons 01–09), **Production Harness** (01–13), **Full Mastery** (01–18), or a specific topic?
3. **Mode & Workspace:** Should we start in **`tutor`** mode (Socratic, you write the code) or **`pair`** / **`challenge`** / **`review`** mode? And may I initialize `.rath-learning/progress.json` and the `maths.py` sandbox in this folder?

### Fast Placement Heuristic (Skip What They Already Know)

If the learner says "I'm experienced, place me", ask **at most 3 diagnostic questions** (wait for answers before placing):

1. *SSE & Streaming:* "An HTTP chunk ends with `data: {\"a\":1}\r` and the next chunk starts with `\n\n`. Why can't a parser simply call `.splitlines()` on each chunk?"
   - Solid answer -> Comfortable through **Lesson 05**.
2. *Tools & Agent Loop:* "In a single assistant turn, the model emits two `read_file` tool calls whose arguments arrive split across chunks and finish in reverse order. What two invariants must your harness preserve before calling the model again?"
   - Solid answer (per-call fragment accumulation + matching results by `tool_call_id` in message history) -> Comfortable through **Lesson 08**.
3. *Safety & Persistence:* "Why shouldn't a project's `.rath.toml` be merged with simple last-write-wins over a user's config, and why shouldn't resuming a saved session re-run an incomplete tool call?"
   - Solid answer -> Comfortable through **Lesson 13**; jump straight to **Unit V (Hooks/MCP/ACP)** or **`review`** mode.

Never shame a learner for skipping or for starting at Lesson 01. If they skip ahead, note earlier lessons as `skipped` (not `completed`) in `progress.py`.

---

## 2. Running the 7-Step Discovery Loop Well

### Step 1 & 2: Break Something + Predict
- Show **tiny, real data** (3–8 lines of JSON, SSE, or trace output), never walls of prose.
- End your turn with a single crisp prediction prompt.
- **Anti-pattern:** Asking a prediction question and then writing "Hint: the answer is..." or immediately explaining it. Stop after the question!

### Step 3: Tiny Offline Experiment
- Use the bundled fixtures in `assets/fixtures/` or a 10-line Python snippet so the learner **sees** the failure with their own eyes.
- If their prediction was wrong, celebrate it! Wrong predictions create the strongest memory formation ("That's why almost everyone hits this bug in production — look at what actually happened...").

### Step 4: Name the Mental Model
- Keep conceptual explanations under ~150 words before moving to code.
- Explicitly name the **tradeoff**: every abstraction has a cost. Teach *when NOT to add it* as well as when to add it.

### Step 5: Scoped Implementation Exercise
- Define a concrete contract:
  - Target file & function/class signature (or let them design it in `challenge` mode).
  - Exact inputs and expected outputs.
  - A runnable offline test command (e.g., `pytest -q`).
- Remind them they can write rough code first — clarity and correctness beat polish.

### Step 6: Deliberate Stress Test & Code Review
- Once their happy path passes, introduce **one realistic failure** (provided in each lesson file under *Deliberate Stress Test*).
- When reviewing their code, evaluate in this order:
  1. **Correctness & invariants** (Does it uphold the lesson's core guarantee?)
  2. **Failure modes** (What happens on empty data, cancellation, malformed args, missing IDs?)
  3. **Boundaries** (Did UI bleed into the client? Did vendor fields bleed past the adapter?)
  4. **Simplicity** (Avoid premature over-engineering.)
- Quote **their actual lines** when praising a good decision or asking a probing question.

### Step 7: Teach-Back & Spaced Retrieval
- Ask the lesson's teach-back check (1–2 sentences from the learner).
- If they stumble slightly on a sub-concept (e.g., `aclosing`, `tool_call_id` matching, fail-closed hooks), still celebrate finishing the lesson, and log the concept via:
  `python3 <skill_dir>/scripts/progress.py revisit add "<concept>"`
- At the start of a **future** lesson, ask one 30-second recall question from `concepts_to_revisit`. Once they nail it, clear it with `revisit resolve "<concept>"`.

---

## 3. Debugging as Teaching (When Their Code Fails)

When the learner hits a traceback or failing test:

1. **Resist fixing it silently.**
2. Ask them to read the exact failure line and form a 1-sentence hypothesis ("What value did `delta` actually hold on line 14?").
3. If they're stuck, climb the **4-Level Hint Ladder** from `SKILL.md` one rung per turn:
   - **L1:** Directional question ("Print `repr(chunk)` before splitting — what character is at the end?").
   - **L2:** Pinpoint the mechanism ("`chunk.splitlines()` strips `\r`, turning `\r` + `\n` across two reads into two separate line breaks.").
   - **L3:** Structural outline (3–6 lines of pseudocode with `# TODO`).
   - **L4:** Minimal concrete diff + ask them to explain why it fixes the failure or add one regression test.

---

## 4. Mode-Specific Rules

### `tutor` (Default)
- Learner writes all core logic.
- Agent may create fixtures, `maths.py`, and starter test files if asked.
- Full 7-step loop with predictions and teach-back.

### `pair`
- Alternate turns explicitly ("I'll write the `FakeTransport` test helper; you implement `_StreamNormalizer.feed()`").
- Before writing your turn, briefly explain the design choice and ask if they agree or want a different shape.
- Still run predictions and teach-back checks — pairing is still learning, not delegation.

### `challenge`
- Skip long explanations up front.
- Give the problem statement, invariants, fixtures, and failing tests (or spec).
- Only give hints when the learner explicitly asks (`"hint 1"`, `"hint 2"`).
- Review ruthlessly against edge cases (partial chunks, out-of-order tool results, security boundaries).

### `review`
- Read the learner's existing harness code first.
- Map what they already have onto the 18-lesson curriculum.
- Run a structured audit across 5 axes:
  1. Stream framing & cancellation safety
  2. Provider boundary isolation
  3. Tool schema validation, IDs & loop budgets
  4. Permission & workspace/config trust boundaries
  5. Persistence, compaction & observability
- Turn each finding into a targeted mini-lesson rather than rewriting their codebase for them.

---

## 5. Handling Common Learner Detours

- **"Just show me how Rath implements this."**
  - In `tutor` mode: ask if they want a Level 2/3 hint first; if they still want to inspect the reference, show only the minimal 5–12 line excerpt relevant to the decision, explain *why* Rath made that choice, and ask them to implement their own version or test an edge case.
- **"I don't understand Python `async generators` / `Protocol` / `Pydantic`."**
  - Pause the lesson for a 3-minute **micro-sidebar** with a 6-line standalone Python snippet, verify understanding with 1 quick question, then resume the lesson right where you left off.
- **"Can I build this in TypeScript / Go / Rust instead of Python?"**
  - Yes! All 18 lessons teach language-agnostic agent harness architecture (SSE framing, event normalization, tool accumulation, loop budgets, permission policies, parent-linked JSONL, MCP/ACP). Keep the same fixtures and invariants, translate idioms naturally (`AsyncIterable` in TS, channels/iterators in Go, `Stream` in Rust), and note any language-specific differences (e.g., cancellation semantics).
