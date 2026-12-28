# Harness TUI audit and implementation plan

Tested 28 December 2026 on the local working tree based on `266517d`, including the existing uncommitted changes. The reference was OpenCode v2.6.7. Both interactive clients used Zen's `deepseek-v4.1-flash-free` in separate scratch workspaces. No application code changed during the audit.

**Start with decisions that depend on accurate information.** A user should be able to review the full proposed change, trust a failure indicator, cancel a request, and understand how long the response took. Then make the transcript easier to navigate.

## Implementation and live verification

The comparisons and proposed sequence below describe the original build. See the [interactive workflow](../README.md#interactive-workflow) for the current controls. The implementation adds a live checklist above the prompt and a full checklist that refreshes while open.

Follow-up tests on the same free Zen model used a disposable Git workspace. The checklist advanced from 0/2 through 1/2 to 2/2, survived session replay and disappeared when cleared. Changing the file during approval triggered a fresh review. The approved edit preserved the concurrent change. A separate command exiting 7 displayed the exit code and stderr as a failure. Cancelling a prompt and explicitly retrying it worked in the same session.

In one run, 147 reported output tokens over 7.545 seconds of successful model requests yielded 19.5 tok/s. The 13.3-second elapsed time included 5.656 seconds waiting for approval and 17 ms of tool execution. In a separate 80-column run, 203 tokens over 7.994 seconds yielded 25.4 tok/s. These figures verify the calculation for individual requests and do not measure server decode speed.

## What appeared on screen

Both agents produced identical edits to a 16-line Python file and ran the same two passing checks. The following excerpts omit unrelated rows and terminal borders.

### Before approval

Harness at 112 columns showed the start of the old text. The replacement and even the change of sign were invisible.

```text
approval required
edit_file
path='cart.py', edits=[{'old_text': '    """Return the amount due."""\n    retu...
allow [y/s/n] ›
```

OpenCode showed a scrollable patch. Ctrl+F expanded the short preview to show both changed lines and their context.

```diff
  8   def total(prices, fee=0):
  9 -     """Return the amount due."""
 10 -     return subtotal(prices) - fee
  9 +     """Return the subtotal plus the fee."""
 10 +     return subtotal(prices) + fee
```

OpenCode offered **Allow once**, **Always allow**, and **Reject**. Harness's `s` grants permission for every call to that tool in this session. Its approval box also clipped a long shell command before the final marker. Denying that command worked.

### After execution

| Interaction | Harness | OpenCode |
| --- | --- | --- |
| Scan completed work | Separate start, approval and result rows remained. The edit appeared three times. Each result repeated the shortcut hint. | One expandable summary read `+ 1 command, 1 edit, 1 thought, 1 read`. |
| Inspect an edit | The collapsed row correctly reported `+2 -2` here. Expanding showed 11 lines of escaped argument JSON before a unified diff. Clicking the earlier edit while pinned to the bottom left its heading above the viewport. | Clicking the summary revealed a numbered patch, a nested exploration group, and a command with output. Expanding exploration showed the filename. A jump-to-latest action appeared. |
| Review the workspace | No dedicated change viewer in the command list. `/tree` navigates conversation history. | Ctrl+P → Open diff viewer used the full terminal at 80 columns and a pane beside chat at 170. The scratch repository had no base commit, so this view listed whole files as additions. The inline edit showed the actual two-line change. |
| Inspect a command | The compact preview showed `exit_code: 0`, hiding `2 checks passed`. A second command showed `✓ shell(…) · 8.1s ▸ exit_code: 7`. Expanding repeated the command in JSON above stderr. | The expanded block showed the command, `test-failure`, and `Exit code: 7`. |
| Navigate long output | Expanding a 225-line read stopped at line 199 with `... (26 more lines)`. The file header consumed one of 200 display rows. The assistant correctly answered 225. | The nested read summary was compact. The 225-line limit test was Harness-only. |
| Read the footer | Hint strings ended mid-word at 112 columns. At 80 columns a busy footer ended at `click/`. The session picker showed `14m` for 14 messages and cut off the timestamp. | The narrow footer kept the command palette shortcut, context size, percentage and cache indicator. |
| Restore a session | The assistant text, tool results and cumulative usage survived. Start and approval rows disappeared, along with tool durations and per-answer footers. | Session export contained individual request timestamps and token breakdowns. OpenCode replay was not tested. |

Keep Harness's existing slash completion, model and session pickers, copy selection, scroll controls, inline Markdown, keyboard toggles and monochrome theme. Ctrl+O toggled the latest result, clicking selected an older result, and Ctrl+X then Shift+D toggled all. A repeated “Ctrl+O expand” on each row suggests it targets that row, which is misleading.

### Two failures outside the renderer

- **Cancelled work resurfaced.** I cancelled a tutorial before any text arrived, then requested only a shell exit code. The next answer gave the exit code and continued with the cancelled tutorial. The log contained the first user message, a cancelled run boundary, then the next user message. The request builder includes the old prompt. The draft survived cancellation, but the idle footer still said to wait for the stream.
- **Zen made an extra request.** Twice the first read used `read`, which the registry rejected, followed by a successful `read_file`. The first failed attempt cost about 2.0 seconds of model time. Investigate the mismatch between provider-visible tools and the executable registry separately from rendering. Keep unknown tools fail-closed.

## Are the numbers trustworthy?

**Zen's token totals reconciled. The displayed speed did not measure the whole response.** The final rate divides the last text-producing request's full completion count by its first-to-last visible text interval, with a 10 ms minimum. Zen includes reasoning in that count. Tool-only requests have no text interval. The live display uses characters divided by four and a 50 ms minimum. A previous rate remains visible during the next request.

| Prompt | Harness wall time | First visible answer text in Harness | Harness displayed | Model-request average¹ | OpenCode displayed |
| --- | ---: | ---: | ---: | ---: | ---: |
| Read, edit, run | 27.43 s | 27.08 s | 249 tok/s | 47.9 tok/s | 28.8 s · 41.9 tok/s |
| Reply only OK | 1.92 s | 1.82 s | 300 tok/s | 1.7 tok/s | 1.8 s · 1.7 tok/s |
| Rounding explanation | 10.11 s | 7.54 s | 589 tok/s | 147.0 tok/s | 10.0 s · 166.1 tok/s |

¹ Diagnostic for Harness, calculated as total reported completion tokens divided by the sum of intervals from each model turn start to its usage chunk. Includes initial latency, reasoning and tool arguments. Excludes approval and tool time. This is an approximation of request throughput. It cannot establish server decode speed. The two clients had different system prompts, tool definitions, histories, cache hits and approval delays. These are individual traces, unsuitable for ranking provider speed.

- **Coding task.** The five requests returned 46, 99, 259, 41 and 58 completion tokens over 10.51 s of model time. Only the last request emitted visible text, in five chunks spanning 0.233 s. The footer combined that rate with all 503 output tokens and 45,758 input tokens, including 37,376 cache reads. The first tool started at 2.20 s. The observed 7.6 s edit and 8.6 s shell included 7.54 s and 8.55 s respectively before the approval keystrokes. Only 86 ms and 76 ms elapsed from approval submission to completion, including dispatch and UI overhead.
- **OK.** Zen reported three completion tokens, including one reasoning token. One visible chunk gives a zero-length interval. The artificial floor produced `3 / 0.01 = 300`. The footer's 506 output tokens were the session total, including 503 from the prior prompt. The next prompt continued to show 300 while waiting.
- **Longer reply.** The first reasoning chunk arrived at 1.60 s. Visible text spanned 7.536–10.020 s. Zen reported 1,462 completion tokens, including 1,227 reasoning tokens. Dividing all 1,462 by 2.483 s gave 589. The live estimate started at 1,760 and fell below 50 before jumping to 589. In a separate one-chunk read answer, 13 reported tokens produced 1,300 tok/s.
- **Rendering delay.** Sampled terminal frames first showed OK at approximately 1.94 s in Harness and 1.91 s in OpenCode. The longer heading appeared at 7.56 s and 10.05 s respectively. Harness started painting within roughly one polling interval of the first text event. These samples give no reason to prioritize a Markdown rewrite.
- **OpenCode cross-check.** Exported durations and tokens reproduce the displayed values. For the coding run, 247 output-plus-reasoning tokens divided by 7.509 s of request intervals less 1.616 s to the first token gives 41.9. For the longer reply, 1,390 divided by (9.955 − 1.585) gives 166.1. OK matches three tokens divided by the full 1.774 s request. This describes the samples. The exact fallback threshold is unknown.
- **Context.** After the third answer, `/usage` correctly showed 64,807 input, 1,968 output and 66,775 total. `/context` estimated the next input at 4,598 of 119,808 tokens. Zen reported 9,544 input on the preceding request. These are different snapshots. The local estimate precedes provider-specific prompt and tool additions, and the window uses a family fallback. Label the estimate and show the last actual input separately.

## Implementation sequence

### 1. P0 — Make approvals reviewable and outcomes reliable

- In `tools/builtin.py`, extract a pure edit planner shared by preview and execution. Apply ordered replacements to the same original text. Preview through the workspace runtime under the existing read policy. Never run a tool or mutate a file to generate the preview. Check for a changed source before applying an approved edit and require a fresh review if it drifted.
- In `cli/tui.py`, `cli/render.py` and `cli/tui_dialogs.py`, replace the permanent approval box with a scrollable, focusable review. Show a numbered edit or overwrite diff, the complete shell command and working directory, or source and destination for file operations. Support Ctrl+F, paging and explicit once/session/deny choices. State the session grant's tool-wide scope. Preserve drafts and safe denial. If a preview fails, explain why and allow full argument inspection.
- Give shell results structured exit, timeout and stderr metadata through `tools/registry.py` and the tool completion event. Distinguish handler success from command success. Preserve provider-facing text, redaction, output limits and headless permission behavior. Show nonzero status and the relevant stderr line even when collapsed.
- Fix diff generation and counts together. Direct probes of `_build_unified_diff` and `_diff_stats` produced `-old+new` for a replacement without final newlines and treated added content beginning with `++` as a file header. Both incorrectly reported `+0 -1`. Count from structured hunks before clipping and preserve missing-newline markers.

**Acceptance** — At 80×24 the reviewer can reach both changed lines and the last character of a long command before deciding. Denial writes nothing. A stale preview cannot silently apply. A command exiting 7 never shows a success checkmark. Test new files, overwrites, repeated replacements, missing trailing newlines, header-like content, control characters and truncated patches.

### 2. P0 — Separate cancelled history from active instructions

- In `agent/loop.py`, `context.py`, `cli/sessions.py` and `session/models.py`, retain the cancelled prompt in transcript history while excluding an unanswered cancelled request from future model input and summaries. Apply the same rule on resume and branch selection. Preserve completed tool exchanges and describe any side effects if cancellation happened later. Never re-execute tools during replay.
- Clear pending tool state, rates and busy hints on cancel, failure and retry. Keep the input draft. Offer an explicit retry for a cancelled request. Diagnose Zen tool-name mismatches using recorded, sanitized provider fixtures and registry validation.

**Acceptance** — A deterministic fake provider sees only the new instruction after a pre-output cancel, including after resume. Cancellation during a tool leaves no unmatched tool calls. The next run can complete independently. Invalid tool names remain visible failures and cannot dispatch an unrelated handler.

### 3. P0 — Give each number a defined scope

- Collect monotonic timings around each provider attempt in `agent/loop.py` and actual handler execution in `tools/registry.py`. Emit optional durations through `agent/events.py`. Capture first provider activity, first visible text, and first tool separately. Record only counts and timestamps for reasoning. Track approval, retries, backoff and user questions independently.
- Extend `types.Usage` and provider normalizers with optional cached and reasoning counts. Preserve provider-specific inclusion rules to avoid double counting. Roll up per-run usage separately from session usage. Keep `/usage` cumulative and label estimated context as approximate.
- Replace `ThroughputTracker` in `cli/tui_state.py` with per-run accounting. Default to **model average** = sum of completion tokens / sum of matching successful request durations, including time to first token. Hide the rate when usage or timing is incomplete. Suppress the live rate until reliable data exists. Never present a character estimate as measured tokens. Keep end-to-end elapsed time visible after completion, including approval waits.
- Store optional run summaries and tool durations in versioned session records. Read legacy logs without inventing timings. Render the same summary on replay. Keep UI imports out of core code.

Proposed summary for the coding run, with the second line available on expansion.

```text
27.4s elapsed · 503 out · 47.9 tok/s model avg
10.5s model · 16.1s awaiting approval · first tool 2.2s · first text 27.1s
```

**Acceptance** — Replay the three traces above with a fake clock. Verify one chunk, delayed usage, missing usage, tool-only output, reasoning-heavy streams, repeated attempts, cancellation and a second prompt. A ten-second approval delay adds ten seconds to elapsed time, zero to execution time and zero to model time.

### 4. P1 — Make expanded tools useful

- In `cli/tui_transcript.py` and `cli/tui.py`, update one block per call ID from pending to approval to outcome. Group adjacent successful reads/searches under a count. Keep edits, failures and pending approvals visible. Put JSON behind a separate raw-details action. Show file and range for reads, match excerpts for searches, command and meaningful output for shell, and a numbered hunk for edits.
- Keep Ctrl+O for the latest call. Add previous/next tool focus, Enter to toggle the focused row, and one context-sensitive hint. Anchor the expanded header within the viewport. Preserve scroll position, mouse selection, Ctrl+G and the existing expand-all action across resize and reflow.
- Page through all retained output in a detail view. Distinguish a collapsed preview from data truncated by the runtime. Surface an available spill path explicitly. Never silently reread a changed file to reconstruct historical output.

**Acceptance** — The sample task shows one entry per call. The older edit opens at its heading, and lines 200–225 are reachable by keyboard. Repeated expand, resize and collapse keep the same logical position. Existing transcript memory bounds and performance tests still pass.

### 5. P2 — Add workspace review and improve discovery

- Add `/diff` through `cli/commands.py` and a shared diff renderer. Distinguish recorded session edits from current Git changes, including pre-existing changes, staged files and untracked paths. Label the base explicitly. Provide a full-screen view on narrow terminals and a side pane when both columns fit. Handle non-Git workspaces, binaries and missing baselines gracefully.
- Prioritize phase, elapsed time, active control and scroll state in the footer. Drop whole optional items when space runs out. Move shortcuts into a searchable action palette backed by the same registry as slash commands. Replace `14m` with `14 msgs`. Keep busy drafts editable and make queuing explicit if added.
- Test 80×24, 112×36 and 170×42, including resizing while reviewing a patch, long model IDs, Unicode paths, keyboard-only navigation, blank output and failed streams.

## Reproduction and test baseline

1. Use separate temporary workspaces with an identical Python fixture. Define `subtotal(prices)` as `sum(prices)`. Give `total(prices, fee=0)` the docstring `Return the amount due.` and the expression `subtotal(prices) - fee`. Assert `total([2, 3], 1) == 6` and `total([]) == 0`, then print `2 checks passed`.
2. Launch Harness with `--provider opencode_zen --model deepseek-v4.1-flash-free --permission-mode ask`. Select the same free model in OpenCode and require approval for edits and shell commands. Use the same prompt in each.

   > Read cart.py with the read tool. Use the edit tool to fix the fee sign in total and change its docstring to "Return the subtotal plus the fee." Then run exactly python3 cart.py in the shell. Report the change and result in two sentences.

3. Inspect the pending edit, allow once, inspect the command, then allow once. Compare the files, expand results, resize and resume. Continue in the same conversation with each prompt below.

   > Reply with just the uppercase word OK. No tools.

   > Without tools, explain how to test checkout rounding in 120 words. Start with the heading "Rounding tests" and use a numbered list with a short Python example.

4. For measurements, timestamp input submission, normalized stream chunks and TUI event delivery with a monotonic clock. Sample terminal frames roughly every 25 ms plus capture overhead. Compare against OpenCode's session export. Keep private session data, credentials and reasoning text out of fixtures.
5. Run the existing CLI and TUI tests with a fresh `HARNESS_SESSION_DIR`. All **45 passed** in the isolated run. With the default store, the picker test found four options instead of two because a reused pytest workspace path had old sessions. Give that test its own temporary store. Add offline event fixtures and terminal assertions for the acceptance cases above before refactoring.
