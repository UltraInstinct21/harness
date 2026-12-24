# From first token to coding agent

## What a reader should be able to do

A Python developer who has used a chat model should be able to follow one request through Harness, predict what happens when a step fails, and explain why the code is split where it is. Assume basic Python and HTTP. Introduce async iteration, event streams and tool calls at the first point where each solves a visible problem.

Use one running task throughout. A Python function called `add(2, 3)` returns `-1`. Ask Harness to find the problem, propose a change, get permission, and check the result. Early lessons give the model the relevant line in the prompt. Later lessons let it read the file and verify its own suggestion. This gives readers a reason to care about the difference between suggesting a fix and applying one.

## What gets in the way today

| Observed on the live site | Change |
| --- | --- |
| [Overview](https://ultrainstinct21.github.io/harness/) offers two starting points. The full stack and featured deep dives precede the build sequence. | Demonstrate one request, define the harness, then give one clear first lesson. Keep a quiet link for people who just want to run the CLI. |
| [First stream](https://ultrainstinct21.github.io/harness/#/guide/chapter-0-first-stream) lists dependencies and setup before the reader sees any output. The interactive frames live on another page. | Show the first text fragment arriving. Let the reader step through three frames before introducing the HTTP client. |
| [Providers](https://ultrainstinct21.github.io/harness/#/guide/chapter-5-provider-abstraction) opens with protocols, immutable models, normalizers and a registry. Its seven snapshot tabs contain 1,483 lines in total. | Start with one renderer that goes silent when the wire format changes. Reveal a small adapter, then explain what the protocol guarantees. Put the registry in further reading. |
| [Sessions](https://ultrainstinct21.github.io/harness/#/guide/chapter-10-session-persistence) is Part 10 and Stage 8. The most useful example is in a separate deep dive. | Use one lesson number in navigation. Keep the development stage in the source notes. Bring the two-answer experiment into the lesson. |
| [Architecture](https://ultrainstinct21.github.io/harness/#/architecture) shows the entire stack, module inventory, tooling and roadmap together. | Reveal the part of the system each lesson adds. Keep the complete map available for lookup. |

[Two Times Pi](https://twotimespi.dev/) teaches the agent loop near the top and gives readers a [specific reading order](https://twotimespi.dev/#syllabus). Its [architecture page](https://twotimespi.dev/internals/architecture/) leads with a design decision. Borrow those editorial choices. Harness has an additional advantage in its historical snapshots. Show the working version immediately before each change so the reader can discover why the next design was worth building.

## How the site should read

**Home** opens with “How does a chatbot fix a failing test?” Show the failing assertion and a compact, manually stepped transcript. Label who acts at each step. The model requests a file, Harness reads it, the model proposes an edit, the user approves, and Harness runs the test. End with the passing assertion. Define a harness as the program that gives a model context, runs permitted actions, and sends the results back. Put “Start with one reply” directly below. A compact syllabus follows.

**Learn** is the primary route. Group lessons under four questions. Keep the current group expanded in the desktop rail. On mobile, show the current lesson and a single syllabus control. A returning visitor can resume the last lesson locally or start over. End every lesson with a specific unresolved question linked to the next one.

**Reference** holds CLI setup, commands, the complete architecture, source snapshots, test counts and roadmap. Keep individual deep dives addressable. Link to the relevant section beside the decision it explains, with a return link to the exact lesson section. Preserve existing guide, deep dive and architecture hashes. Keep GitHub and theme controls.

Retain the monochrome typography and code viewer. Use a narrow reading column with room for side-by-side comparisons on wide screens. Stack comparisons in reading order on mobile. Move the screenshot carousel to the CLI walkthrough where readers can inspect each step at their own pace. Keep the original engineering journal accessible from each lesson.

## Proposed syllabus

The middle column names the old build part for migration only. These lessons follow the running task, with the trickier streaming details introduced after the basic chat loop works.

| Lesson and question | Old part | Experiment and decision |
| --- | --- | --- |
| **I. How does a model reply?** | | |
| 1. Why can I see a reply before it finishes? | 0 | Step through fragments of a proposed fix. Compare waiting for the whole response with displaying each text delta. |
| 2. Why did it forget the function? | 1 | Send “What should it return?” alone, then with history. Interrupt a reply and decide which messages to keep. |
| **II. How do we make replies reliable?** | | |
| 3. Can we reproduce a broken reply without an API key? | 2 | Replay a saved frame with no text. Extract a parser and test its output offline. |
| 4. Why is printing inside the client a problem? | 3 | Feed the same reply to a terminal and a test. Yield pieces so each consumer chooses what to do. |
| 5. What if a network read ends halfway through an event? | 4 | Move a chunk boundary and keep the output identical. Stop early and check that the stream closes. |
| 6. Why did switching models break the display? | 5 | Compare two provider payloads for the same text. Translate once at each provider boundary. |
| **III. How does a chat become an agent?** | | |
| 7. Can the model read the file itself? | 6 | Assemble a fragmented read request. Validate arguments and match the result to the call ID. |
| 8. Who decides what happens after a tool returns? | 7 | Feed the file back to the model. Simulate a repeated request and use a budget to stop the loop. |
| 9. Should a suggested edit run automatically? | 8 | Deny the edit, then approve it in a temporary workspace. Compare the diff and the failing and passing test output. |
| **IV. How do people use it again tomorrow?** | | |
| 10. Can a terminal and a script use the same agent? | 9 | Render the same events as a human transcript and JSONL. Identify which consumer can ask for approval. |
| 11. What should survive a restart? | 10 | Fork from the original question and switch back. Predict which messages return and which file edits remain. End by asking what happens when the history exceeds the model window. |

## Worked lesson 6

**Why did switching models break the display?**

Yesterday the terminal printed the proposed fix, `return a + b`. Today the request succeeds, but the terminal is blank. The only change was the provider. Here are two simplified excerpts from the responses.

```json
{"choices":[{"delta":{"content":"return a + b"}}]}
{"type":"content_block_delta","delta":{"type":"text_delta","text":"return a + b"}}
```

**Predict.** Our renderer reads `choices[0].delta.content`. Which response can it display? Point to the same text in the other response before revealing the answer.

**Reveal.** The first response has a list of choices. The second puts the text under `delta.text`. The model answered in both cases. A reader that skips frames without choices silently drops the second answer.

**Try the obvious fix.** Add a second path in the terminal. That works for this screen. Now add a headless client. Where would you have to repeat the same decision? What about usage counts or the signal that the response ended?

**Make one change.** Put each translation beside the provider that understands it. Both adapters emit the same text event. Show the two real extraction lines and the single consumer side by side, linked to the historical source. Introduce the word *protocol* here, after the reader can say what both adapters must provide.

**Check it.** Toggle providers. The raw frame changes and the displayed fix stays the same. Turn off translation to see the original failure again. Pair this with a small offline contract test. A passing text test proves only text equivalence. It says nothing about whether tool requests are complete.

**Tradeoff.** For one provider and one display, a direct field lookup is simpler. A shared event format earns its cost when another consumer or provider would duplicate that logic. Provider-specific details still need a deliberate mapping.

**Next.** “The model says it needs to see the file. How can it ask our program to read it?” Link straight to lesson 7. Offer the full provider comparison and registry separately.

## Reusable lesson structure

1. Start with something the previous version could do and change one condition.
2. Show the surprising output. Ask for a prediction before explaining it.
3. Explain why the previous approach was reasonable, where it fails and the smallest useful change.
4. Show a short, real excerpt beside the changed output. Label simplified payloads or pseudocode explicitly.
5. Give a repeatable check with an expected result and a hint. Provide a no-key path using fixtures. Clearly mark optional live calls, costs and file changes.
6. State the tradeoff and one remaining limitation. Turn that limitation into the next lesson link.

A prediction can be a sentence with a reveal. Reserve custom controls for cases where varying an input teaches something, such as moving a chunk boundary or choosing a branch. Provide keyboard controls and an equivalent static explanation.

## Delivery order

1. **Pilot a complete route.** Build the home demonstration, lesson 1 and lesson 2. Reuse the frames in `PipelineExplorer` with a simpler initial view. Ask a new reader to explain who remembers the function and why an interrupted reply matters. Adjust the sequence before converting the other chapters.
2. **Test the pattern against a harder topic.** Implement lesson 6 above with fixture data from the provider contract tests. Confirm that the reader can predict what changes when adding a third provider. Then finish lessons 3 through 5.
3. **Complete the coding task.** Build lessons 7 through 11. Reuse the approval and diff captures where they match the example. Use a small parent-linked tree for the restart exercise. Keep a text transcript for every interaction.
4. **Finish reference and navigation.** In `site/src/App.tsx`, preserve existing hashes and support lesson section links. Keep `stages.ts` as the historical snapshot source. Add separate lesson content keyed by chapter ID, with links to sections in `deepDives.ts`. Render the lesson in `StagesPage.tsx` and load large source tabs on demand. Keep the old pages reachable throughout migration.

## How to tell whether the redo works

- From home, a first-time visitor can identify what Harness does and start without choosing between two reading tracks.
- After lesson 2, they can predict what the model sees when history is omitted. After lesson 6, they can locate the provider-specific decision. After lesson 11, they can explain why a branch switch leaves a file unchanged.
- Each lesson has a working offline exercise, visible expected output and a meaningful next question. No full source listing is required to understand the main idea.
- Verify old links, browser back navigation, mobile reading order, keyboard access, reduced motion, and the production build. Run the displayed examples against their matching stage or fixture before publishing.
