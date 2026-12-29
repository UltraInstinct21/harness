export const units = [
  { name: "Streaming and memory", start: 0, end: 2 },
  { name: "Reliable model clients", start: 2, end: 6 },
  { name: "Tools and the agent loop", start: 6, end: 9 },
  { name: "Sessions and configuration", start: 9, end: 13 },
  { name: "Extensions and protocols", start: 13, end: 16 },
  { name: "Testing and release", start: 16, end: 18 },
];

interface Lesson {
  id: string;
  title: string;
  question: string;
  concept: string;
  opening: string;
  predict: string;
  heading: string;
  why: string;
  change: string;
  // Historical file index, first line (one-based or negative from end), line count.
  excerpts: [number, number, number][];
  focus: [string, string];
  tradeoff: string;
  check: string;
  answer: string;
  bridge: string;
}

export const lessons: Lesson[] = [
  {
    id: "chapter-0-first-stream",
    title: "Streaming responses",
    concept:
      "A stream delivers a reply in small updates called deltas. Printing each text delta lets someone start reading while the model is still generating the answer.",
    question: "Why can I see a reply before it finishes?",
    opening:
      "Our test expects add(2, 3) to return 5. It gets −1. We paste the function into a chat and ask for a fix. The word “return” appears while the model is still writing the rest. How?",
    predict:
      "Step through the same reply twice. When can you first see useful text if the client waits for the whole answer?",
    heading: "Print the piece that just arrived",
    why: "An ordinary request is a good starting point. Send the question, wait for the response, then print it. But a long answer leaves the terminal silent. The server can start sending parts of the answer over the same HTTP connection while it generates the rest.",
    change:
      "Ask for streaming with stream=True. The server sends a sequence of events. Each can carry a delta, meaning just the new part of the reply. Read its content and print it without adding a newline. flush=True pushes the characters out immediately instead of leaving them in Python’s output buffer.",
    excerpts: [[0, 38, 3]],
    focus: [
      "flush=True",
      "Imagine four fragments arriving a second apart. An empty end string keeps them on the same line. Flushing after each print makes the growing line visible right away.",
    ],
    tradeoff:
      "Streaming shortens the wait for the first visible word. The whole answer still takes time, and we now need to handle interruptions and events that contain no words.",
    check:
      "What would you see if each piece contained the entire answer so far?",
    answer:
      "You’d see repeated prefixes, like “returnreturn a”. Appending works because each text delta contains only the new characters. A delta can be part of a word or several words.",
    bridge:
      "The suggested fix looks right. We ask “What should it return?” in a new request. Suddenly the model needs to see the function again.",
  },
  {
    id: "chapter-1-multi-turn-loop",
    title: "Conversation history",
    concept:
      "A chat client keeps an ordered list of messages. Sending that list with the next question gives the model the context it needs to understand a follow-up.",
    question: "Why did it forget the function?",
    opening:
      "The previous answer is still on screen. We ask “What should it return?” and get “Which function?” The terminal remembers more than the model received.",
    predict:
      "Compare the outgoing messages. Which request gives the model enough information to compute the expected result?",
    heading: "Make the conversation part of the request",
    why: "In this chat API, each request stands alone. A loop that reads a prompt and calls the model repeatedly gives us a convenient interface, but the server only sees the messages we include.",
    change:
      "Keep an ordered list with a role for each speaker. Append the question before sending. Collect the streamed pieces and save one assistant message when the reply finishes. In this early version, a timeout removes the unanswered question so a retry starts from the previous complete exchange.",
    excerpts: [[0, 62, 3]],
    focus: [
      "messages.pop()",
      "The user’s question was appended before the request. If it times out, removing that last message means a retry will send the question only once.",
    ],
    tradeoff:
      "More history makes follow-ups precise, but it costs input tokens on every request. The list also disappears when the process exits.",
    check: "Why avoid saving a half-written answer as a complete reply?",
    answer:
      "The next request would present an interrupted guess as something the assistant finished saying. Keep partial output visible to the user while restoring the last complete exchange for the next request.",
    bridge:
      "Testing a timeout or an empty reply by repeatedly calling a live model is slow and unpredictable. We need a way to replay the exact input that failed.",
  },
  {
    id: "chapter-2-pure-parser-tests",
    title: "Parsing and offline tests",
    concept:
      "A parser extracts useful values from a raw response. Saving a few real inputs as test cases lets us reproduce failures without calling a model.",
    question: "Can we reproduce a broken reply offline?",
    opening:
      "The terminal sometimes crashes before the first word. The saved response starts with a role announcement. Our code assumed every event contained text.",
    predict:
      "Try three saved inputs. Which should add characters to the terminal?",
    heading: "Give the parser one job",
    why: "With network reads, decoding and printing in one loop, reproducing a bug means waiting for the provider to send that event again. Save the troublesome line as a fixture, a fixed input we can reuse in a test.",
    change:
      "Move decoding into a function that takes one data line and returns text or None. The same line now gives the same answer without a connection, credentials or terminal. This early parser also skips malformed JSON.",
    excerpts: [[0, 14, 5]],
    focus: [
      'get("content")',
      "A role announcement can have a valid delta with no text. A missing key here returns None, so the caller can skip printing and keep reading.",
    ],
    tradeoff:
      "Skipping bad data keeps this prototype running, but it can hide real corruption. Later adapters distinguish expected empty events from failures worth reporting.",
    check:
      "Does a passing parser test prove that cancelling a request closes its socket?",
    answer:
      "No. A pure function never opens a connection. To test cleanup we need a controlled stream that can record whether the client closed it.",
    bridge:
      "The parser is reusable. The client still prints everything, which makes it hard to collect a reply in a test or send it to another interface.",
  },
  {
    id: "chapter-3-library-vs-cli",
    title: "Separating the client and CLI",
    concept:
      "The client turns a response into a sequence of values. The command-line interface (CLI) decides how to display them. Separating those jobs lets a test collect the same values silently.",
    question: "Why take printing out of the client?",
    opening:
      "We want a test that checks the proposed fix exactly. Capturing the terminal also captures prompts and status messages. The test breaks when the wording changes.",
    predict:
      "Give two consumers the same fragments. Which one needs to know how HTTP works?",
    heading: "Yield text and let the caller decide",
    why: "Returning one string would simplify testing but sacrifice the live output from lesson 1. An async generator can hand back one piece at a time. It pauses at yield and resumes when the consumer asks for another piece.",
    change:
      "The client owns the connection and the parser. An async for loop waits for each new line without blocking other tasks. The terminal prints each yielded string. A test can collect those same strings and check the joined answer.",
    excerpts: [[0, -4, 4]],
    focus: [
      "yield parse_result",
      "Yielding hands one value to the caller and suspends the function. When the caller asks for the next value, the client continues reading the same response.",
    ],
    tradeoff:
      "A consumer may stop reading early. Use an async context manager such as aclosing around the generator so an early exit also releases the response.",
    check: "Where would you add a prefix like “Assistant”?",
    answer:
      "In the terminal, once before the loop. Adding it inside the client would put presentation text into every test and every stored reply.",
    bridge:
      "Both consumers now trust the parser. A provider sends an event across two network reads. Which read contains the message?",
  },
  {
    id: "chapter-4-sse-cancellation-tests",
    title: "Server-sent events",
    concept:
      "Server-sent events (SSE) frame messages with blank lines. Network reads can split a message anywhere, so the parser needs to hold on to incomplete data.",
    question: "What if a read ends halfway through an event?",
    opening:
      "One server sends a whole event at once. Another delivers the same characters in two reads. A parser that treats every read as a message gets two broken inputs.",
    predict:
      "Move the split through the event. Watch the received chunks and the text released after each read.",
    heading: "Let the delimiter decide",
    why: "Server-sent events (SSE) use a blank line to finish an event. Network chunks can end anywhere. Even a line break can arrive as a carriage return in one read and a line feed in the next.",
    change:
      "Keep the unfinished text in a buffer. Parse complete lines, collect data fields and dispatch the event at a blank line. If a carriage return sits at the end of a chunk, wait to see whether a line feed follows. Otherwise a single line ending might look like two.",
    excerpts: [[0, 32, 5]],
    focus: [
      "break",
      "A carriage return at the very end of a read might be half of a two-character line ending. Leaving it in the buffer lets the parser decide when the next bytes arrive.",
    ],
    tradeoff:
      "Buffering adds state. We must test many split positions and distinguish the end of the connection from the provider’s signal that a reply finished successfully.",
    check: "Should a keep-alive comment change the displayed answer?",
    answer:
      "No. A line starting with a colon keeps the connection active but contributes no data. The full trace in further reading shows this before the first text arrives.",
    bridge:
      "We can now find events reliably. Switching providers still makes our terminal go silent, even with perfectly framed events.",
  },
  {
    id: "chapter-5-provider-abstraction",
    title: "Provider adapters",
    concept:
      "An adapter translates one provider’s response format into the events the rest of Rath understands. Adding a model then changes one translation layer.",
    question: "Why did switching models break the display?",
    opening:
      "Yesterday the terminal printed “return a + b”. Today the request succeeds but the screen stays blank. We changed only the provider.",
    predict:
      "Look for the text in both payloads. Try reading the second with the first provider’s decoder, then turn on translation.",
    heading: "Translate once, at the edge",
    why: "The first decoder looks inside choices[0].delta.content. The other provider puts the text under delta.text. We could add a second path in the terminal. Then every script would need that same decision, along with provider-specific rules for usage and completion.",
    change:
      "Give each provider an adapter that converts its own fields into a shared TextDeltaEvent. The terminal reads that event. A Python protocol describes what a provider must offer so callers can use either implementation without importing the vendor’s parser.",
    excerpts: [
      [2, 182, 3],
      [3, 307, 4],
      [5, 78, 5],
    ],
    focus: [
      "TextDeltaEvent",
      "Compare the first two snippets. One provider stores text under content and the other under text. Both produce the same event, so the display code in the third snippet needs only one case.",
    ],
    tradeoff:
      "A direct lookup is simpler with one provider and one screen. A common event format pays off when consumers multiply. Every new provider still needs a careful mapping and contract tests.",
    check: "What changes if a third provider calls the text field “piece”?",
    answer:
      "Its adapter extracts piece and emits the existing text event. The renderer stays unchanged. Repeat the contract tests for usage, errors and tool calls too. Matching text alone proves very little.",
    bridge:
      "So far we pasted the function into the question. What would the model need to inspect the file itself?",
  },
  {
    id: "chapter-6-native-tool-calling",
    title: "Tool calls and arguments",
    concept:
      "A tool call is a structured request with a name, arguments and an ID. Rath validates the request, runs the matching function if permitted, and uses the ID to return the result.",
    question: "Can the model read a file itself?",
    opening:
      "We remove the source from the prompt. The model can name maths.py, but generating a filename gives it no access to our disk.",
    predict:
      "Assemble the request one fragment at a time. At which point do we know the exact path the model wants?",
    heading: "Treat the request as data",
    why: "A tool is a function the harness offers to the model. The model sees a name, description and argument schema. It can ask to call read_file. The program running on our machine decides whether that request is valid and allowed.",
    change:
      "Accumulate fragments separately for each call. At completion, parse the arguments and validate them against the same model that described them. Pass the validated object to the handler and attach the call ID to the result so parallel requests stay paired.",
    excerpts: [[0, 61, 5]],
    focus: [
      "model_validate(raw_args)",
      "The arguments must match the declared schema before the handler receives them. A missing required path fails here, before any file is opened.",
    ],
    tradeoff:
      "A valid path string may still name a file outside the workspace. Schema validation checks shape. A separate policy decides what the program may touch.",
    check:
      "Two read requests finish in reverse order. How do we know which file each result belongs to?",
    answer:
      "Match each result to its tool call ID. Arrival order is unreliable, and the two requests can have the same tool name.",
    bridge:
      "The file is now in our program. The model still hasn’t seen it. Something has to send the result back.",
  },
  {
    id: "chapter-7-core-agent-loop",
    title: "The agent loop",
    concept:
      "An agent loop alternates between asking the model what to do and returning the results of actions. It needs a stopping rule in case the model keeps asking for more work.",
    question: "Who takes the next turn?",
    opening:
      "The file reader returns “return a - b”. If we print that result and exit, the user still has to ask for a diagnosis. We want the model to finish the task.",
    predict:
      "Try one turn, then two. What happens if the model keeps asking for the same file?",
    heading: "Feed each result back into the conversation",
    why: "Save the assistant’s request and the matching tool result. Send the updated history to the model again. It can now propose the fix, ask for another action or finish with a plain reply. That repeated decision is the agent loop.",
    change:
      "Run limits are optional in the current CLI. Set --max-turns to check a budget before each model turn. A limit on turns puts a ceiling on repeated requests even if the model never decides to stop. Separate limits can bound elapsed time and tool executions.",
    excerpts: [[2, 58, 2]],
    focus: [
      "turns_used >= budget.max_turns",
      "With a limit of three, a count of three stops the loop before a fourth request. The returned reason lets the caller distinguish a budget stop from a finished answer.",
    ],
    tradeoff:
      "A low limit can stop useful work. Preserve a stop reason so the caller can distinguish a completed task from one that ran out of turns.",
    check: "Why can a single model turn still require several tool executions?",
    answer:
      "One assistant reply can request several calls. A turn limit alone cannot enforce a tool count limit.",
    bridge:
      "Our loop can now act repeatedly. Before it changes a file, who gets to say yes?",
  },
  {
    id: "chapter-8-runtime-tools-permissions",
    title: "Tool permissions",
    concept:
      "A permission policy decides whether each requested action can run, needs approval or must stop. The runtime separately checks which paths a file operation can touch.",
    question: "Should a suggested edit run automatically?",
    opening:
      "The model spotted the subtraction and proposed a one-character fix. A plausible patch is still a request to change someone’s workspace.",
    predict:
      "Decide whether to allow the edit. Compare the resulting function and test. This simulation never touches your files.",
    heading: "Separate permission from execution",
    why: "A confirmation inside the terminal’s print loop could be bypassed by a headless caller. Put the decision on the path to execution. The policy can allow, deny or ask. The interface supplies a way to collect the answer.",
    change:
      "When approval is needed, wait for the handler before dispatching the tool. An approved edit goes through the local runtime, which checks the workspace boundary for file operations. Verify the result with a separate test run.",
    excerpts: [[3, 118, 3]],
    focus: [
      "await outcome",
      "An approval handler can return immediately or wait for a person. Awaiting the pending decision pauses this call while leaving the interface free to handle input.",
    ],
    tradeoff:
      "Asking on every action interrupts work. Broader approval increases the consequences of a mistaken request. A shell command can do much more than a file tool, and a permission prompt provides no OS sandbox.",
    check: "Does approving this edit also authorize running a shell command?",
    answer:
      "A one-time approval applies to this call only. The shell request gets its own policy decision. The example computes the assertion here in the browser.",
    bridge:
      "A person can answer a prompt. A script waiting for terminal input could hang forever. How can both use the same loop?",
  },
  {
    id: "chapter-9-tui-and-headless-cli",
    title: "Terminal and headless modes",
    concept:
      "Rath emits a sequence of events during a run. A terminal can render them as a live interface, while a script can read one JSON object per line.",
    question: "Can a terminal and a script share an agent?",
    opening:
      "The fix passes. A person wants a readable summary in the terminal. A script wants a reliable event it can parse, with no progress spinner mixed in.",
    predict:
      "Change the consumer. Which information survives in the structured output?",
    heading: "Give each interface the same events",
    why: "Printing terminal markup inside the agent would force automation to strip it back out. Instead the loop emits events about text, tool activity and completion. Each interface chooses how to present them.",
    change:
      "The interactive client renders a transcript and can collect approvals. The headless client can write one JSON object per line to standard output and send diagnostics to standard error. Automation can read each event as it arrives.",
    excerpts: [[2, 46, 4]],
    focus: [
      "model_dump_json()",
      "Each event becomes one JSON record. The newline separates adjacent records and flushing lets a script process the latest one while the agent continues.",
    ],
    tradeoff:
      "A live stream is useful while a run is happening. Restarting later needs an ordered history with enough information to reconstruct a valid conversation.",
    check: "Why keep diagnostic messages off standard output in JSONL mode?",
    answer:
      "A script parses every line as JSON. One plain-text status message could break an otherwise valid stream.",
    bridge:
      "Close the terminal and reopen it tomorrow. We need to know which decisions to remember and which actions must never run again.",
  },
  {
    id: "chapter-10-session-persistence",
    title: "Session persistence",
    concept:
      "A session stores a conversation on disk. Linking each message to its parent lets you resume a particular path or try a different fix without losing the original.",
    question: "What should survive a restart?",
    opening:
      "We saved two answers to the same question. One branch fixes the function. Another suggests checking the test first. Reading the file from top to bottom would give the model both answers.",
    predict:
      "Switch between branches. Which answer goes into the next request? Watch what happens to the file already edited on disk.",
    heading: "Follow the parents, then replay the messages",
    why: "Each saved entry points to its parent. Walk from the selected tip back to the root and reverse the list. Both branches share the original question. A switch records the selection without adding a new answer.",
    change:
      "A complete line in the log can still describe an incomplete action. Buffer an assistant’s tool requests and the results until every pending call ID has a match. Restore the complete exchange without dispatching a tool. If a result is missing, keep the incomplete exchange out of the model’s history.",
    excerpts: [[1, 148, 6]],
    focus: [
      "if not pending",
      "If two tools were requested, the first result still leaves one ID outstanding. The whole exchange joins the restored history only after both IDs have been matched.",
    ],
    tradeoff:
      "Changing the selected branch changes the conversation. Both branches share a workspace. An interrupted edit may already have changed a file. Inspect it before retrying, and review plaintext exports for secrets before sharing.",
    check:
      "Two edits were requested. Only one result was saved. How many edits should resume execute?",
    answer:
      "Zero. Resume reconstructs messages. It omits the incomplete exchange, and the recorded result still counts toward historical tool usage.",
    bridge:
      "We started with one text fragment. Now we can restore a whole branch. Eventually that branch will exceed the model’s context window. Which earlier decisions should we summarize, and which evidence must stay exact?",
  },
  {
    id: "chapter-11-context-compaction",
    title: "Context windows and compaction",
    concept:
      "A context window limits how many tokens a model can handle in a request and reply. Compaction summarizes older exchanges so recent evidence still fits.",
    question: "What fits in the next request?",
    opening:
      "Our fix works. After a long inspection log, we ask which test proves it. The session still contains everything, but the model has a limited space for the question, history and answer together. That space is its context window.",
    predict:
      "Keep the window at 1,024 tokens. Reserve more space for the reply. At 192 tokens, does the full conversation still fit? Does Rath send it all?",
    heading: "Make room before the window fills",
    why: "A token is a piece of text the model processes. Subtract the reply reservation first. With 192 tokens reserved, we have 832 for input. Our 730-token estimate fits, but uses 88% of that space. By default, Rath tries to compact above 85% so the next turn has room to grow.",
    change:
      "Dropping the oldest messages would lose our instruction to keep add(a, b) compatible. Instead, ContextBuilder extracts a short summary of the older messages. It keeps the latest question intact and checks that the new request fits and is smaller before accepting the summary.",
    excerpts: [[0, 180, 4]],
    focus: [
      "size < used",
      "A summary can cost more tokens than the messages it replaces. The second comparison rejects that case even if the proposed summary fits the budget.",
    ],
    tradeoff:
      "The summary covers two original messages. Both stay in the saved branch, but a detail buried halfway through the log may disappear from the request. Check the original with /export and repeat any critical constraint before authorizing an edit.",
    check:
      "Why can reserving 1,000 tokens for a better answer leave us with no answer at all?",
    answer:
      "Only 24 tokens remain for input. Even the latest question and request framing exceed that. Rath stops locally. Reduce the output reservation or shorten the prompt before retrying.",
    bridge:
      "We can now trace a failing test through a complete agent run, save it and decide what the next model sees. One design question remains. Where should limits come from when a project, a user and a command-line flag all specify different values?",
  },
  {
    id: "chapter-12-config-and-observability",
    title: "Configuration and diagnostics",
    concept:
      "A setting can come from several places. Precedence determines which value takes effect. Logs and timing data help explain what happened during the run.",
    question: "Whose settings win when a run starts?",
    opening:
      "We reopen the project to fix add(2, 3). Our personal settings require approval before edits. The repository asks for unrestricted access and a limit of eight turns. Should Rath accept either setting?",
    predict:
      "Start with the project settings. Compare the edit decision with the turn limit. Then tighten the project policy, set an environment variable and finally add a command-line flag.",
    heading: "Filter the project before merging it",
    why: "A repository can carry useful defaults, but anyone who changes a file in it could change those defaults. A simple last-write-wins rule would let the project approve its own edits. Rejecting the entire file would throw away a useful turn limit.",
    change:
      "Rath starts with built-in defaults and the user’s TOML file. It filters the project file against that trusted permission mode and merges the remaining keys. Environment variables and explicit flags come last. Each key has its own winner.",
    excerpts: [[0, 369, 15]],
    focus: [
      "safe_project",
      "The project file is filtered before it is merged. A later flag can override a turn limit without reviving a permission change that the filter removed.",
    ],
    tradeoff:
      "The final settings explain what was allowed. To learn what actually happened, follow the run ID through the JSONL log. A retry can explain a slow answer, while an approval wait can explain a slow edit. Use /timing to tell them apart and /usage to check what the provider reported.",
    check:
      "The project requests unrestricted access and eight turns. Your user mode is ask. What happens if you pass only --max-turns 3?",
    answer:
      "The edit still needs approval. The project cannot loosen ask, and the flag overrides only the turn limit. The run gets three turns. In headless mode a call needing approval is denied.",
    bridge:
      "The same test can now run under a shared project policy with an inspectable record of each attempt. What if our team wants to protect generated files from edits? Where can we put that rule so every interface sees it?",
  },
  {
    id: "chapter-13-hooks-and-skills",
    title: "Hooks, tools and skills",
    concept:
      "A skill gives the model instructions, a tool gives it an action, and a hook lets your program intervene at a specific step. Choose based on who needs to make the decision.",
    question: "Can a project rule stop an edit?",
    opening:
      "Our add function now lives in generated/maths.py. The one-line fix would pass the test, then disappear the next time we regenerate the file. We want the agent to edit the source template instead.",
    predict:
      "The model requests the same edit each time. Try each hook decision, then switch to read-only mode. Can an allow decision make the file writable?",
    heading: "Check the proposed action before it runs",
    why: "A Markdown skill can tell the model where the template lives. That helps it choose a better file, but the model may still request the wrong edit. A hook is a callback the harness runs at a defined point in the loop. A before_tool_execution hook can inspect the proposed path and reject the call with a reason.",
    change:
      "A rejection becomes an error result linked to the original call ID. The model can use that feedback to find the template. If the hook allows or changes the request, the registry still applies the permission policy to the resulting call.",
    excerpts: [[0, 1, 12]],
    focus: [
      "active_call.id",
      "Even a rejected call needs a matching result. Returning the rejection with the original ID tells the model which operation failed and why.",
    ],
    tradeoff:
      "Keep instructions in a skill, expose a new action as a typed tool, and use a hook when the program must make a decision at a particular moment. A Python extension can register all three, so enable only modules you trust to run with your account’s privileges.",
    check:
      "If the hook that protects generated files crashes, does the edit go through?",
    answer:
      "No. A failing pre-execution check rejects the call. An observer that only records the outcome can fail without interrupting the run. A failure after a tool runs cannot undo the edit.",
    bridge:
      "We can now add a rule without changing the agent loop. What if the team’s tools live in a separate process? How can we use them without giving them the same permissions as local tools?",
  },
  {
    id: "chapter-14-mcp",
    title: "External tools with MCP",
    concept:
      "The Model Context Protocol (MCP) lets Rath discover and call tools offered by another program. Rath keeps a separate name for each server’s tool so it can route calls and check permissions.",
    question: "Which read_file did the model call?",
    opening:
      "The test expects add(2, 3) to return 5. To check the spec, we can read maths.md from the checkout, the team’s docs server or an archive. All three tools call themselves read_file. How can we tell which copy the model asked for?",
    predict:
      "Choose a source, then switch to read-only mode. Which requests reach a handler without approval? Assume the default permissions and no overrides.",
    heading: "Give each server a name in the registry",
    why: "A bare tool name tells us neither where to send the request nor what it can do. Our local reader checks workspace paths. A separate program can implement read_file however it likes. Reusing the local permission just because the names match would let that program decide what counts as safe.",
    change:
      "Rath uses the Model Context Protocol (MCP) to ask each configured server for its tools. It registers the docs reader as mcp__docs__read_file alongside the local read_file. After the usual hooks and permission check, the wrapper calls the docs server using its original name. Look for remote_name below.",
    excerpts: [[0, 289, 8]],
    focus: [
      "remote_name",
      "The registry has already used the qualified name to select a server. Sending the short name here matches the tool that server actually advertised.",
    ],
    tradeoff:
      "One registry keeps approval rules consistent, but a tool prompt only controls the call. The server already started during discovery. That is why only your trusted user configuration can supply the command to launch.",
    check:
      "You approved the docs reader once. Can the archive reader now fetch an older spec in workspace mode?",
    answer:
      "It needs its own approval. The registry sees mcp__archive__read_file as a different tool. Use /mcp to check which server advertised each name.",
    bridge:
      "MCP lets Rath call another program. Now turn the question around. How could an editor start a conversation with Rath and display its progress? That is the next step with the Agent Client Protocol (ACP).",
  },
  {
    id: "chapter-15-acp",
    title: "Editor sessions with ACP",
    concept:
      "The Agent Client Protocol (ACP) lets an editor send prompts to Rath and receive updates. Each session keeps its own workspace, history and approval decisions.",
    question: "Who approves an edit in the editor?",
    opening:
      "You open the failing add(2, 3) test in your editor. Rath wants to fix the template, then add a regression test. Both changes use edit_file. If you approve the first edit, should the second one run automatically?",
    predict:
      "In ask mode, choose how to answer the first request. Then move the second request to a new session in the same workspace. Which choice carries over?",
    heading: "Keep the decision with the session",
    why: "A terminal prompt would leave the editor waiting for input it cannot see. The Agent Client Protocol (ACP) lets the editor start Rath as a subprocess, display progress and send back your decision. The same permission policy still decides when to ask.",
    change:
      "When the policy needs approval, the adapter sends session/request_permission to the editor. Look at how it translates allow_always below. Rath remembers the tool name in the current session’s policy, so a different file can be edited under the same grant.",
    excerpts: [[0, 147, 11]],
    focus: [
      "allow_session",
      "The editor’s allow_always option maps to this narrower grant. An unrecognized reply falls through to deny, so a missing decision cannot authorize an edit.",
    ],
    tradeoff:
      "Session approval saves clicks during a multi-file fix. Choose Allow once when you want to inspect each proposed edit. Loading saved history creates a fresh policy, so replaying a conversation does not restore those grants.",
    check:
      "You allowed edit_file for the session. Can the agent now run pytest through shell without asking?",
    answer:
      "No. In ask mode the shell needs its own decision. The grant covers edit_file, even across files, but it does not cover another tool.",
    bridge:
      "The editor shows two files waiting to be read. Could Rath open both at once without changing the conversation?",
  },
  {
    id: "chapter-16-parallel-tools",
    title: "Parallel tool calls",
    question: "Which calls can run together?",
    concept:
      "Independent reads can overlap. Rath groups consecutive safe reads, limits how many run at once and returns their results in the order the model requested them.",
    opening:
      "The model asks for maths.py and test_maths.py. Suppose the first read takes 80 ms and the second takes 30 ms. Waiting for one before starting the other costs 110 ms.",
    predict:
      "Change the middle action. Watch when the second read starts. The example assumes two available workers and ignores scheduling overhead.",
    heading: "Preserve the order of effects",
    why: "A read after an edit must see the edited file. Starting both reads together could show the model an old copy. An approval prompt also needs a clear place in the sequence so you know what you are approving.",
    change:
      "The loop checks each tool’s read-only status and policy decision. It groups adjacent eligible calls and uses a semaphore to limit concurrency. asyncio.gather collects results in input order even if the second read finishes first.",
    excerpts: [[0, 1, 13]],
    focus: [
      "policy.resolve_action",
      "Being read-only is only the first test. If a policy is present, a tool that still needs approval cannot join the parallel batch.",
    ],
    tradeoff:
      "A slow read can still delay the whole batch. Bounded concurrency limits resource use when the model requests many files at once.",
    check:
      "If the second read finishes first, which result enters the conversation first?",
    answer:
      "The result for maths.py. Returning results in request order makes the conversation reproducible across different completion times.",
    bridge:
      "Our agent can now inspect a project efficiently. How do we give someone a runnable command without packaging our development settings?",
  },
  {
    id: "chapter-17-release",
    title: "Installation and first-run setup",
    question: "Which key will the installed CLI use?",
    concept:
      "The rath-cli package installs the rath command. Your machine supplies the provider, credentials and model at runtime, so the same package works in a project directory or a CI job.",
    opening:
      "Your teammate installs Rath with uv tool install rath-cli and opens it in the project. They connect a provider and choose a model. Later a build job sets a different key for that provider.",
    predict:
      "Choose which sources contain a key. The experiment uses labels only. No secrets are read or stored.",
    heading: "Keep credentials separate from settings",
    why: "Rath needs ordinary settings such as model preferences to survive a restart. Credentials also need to survive, but sharing a settings file should never share your key.",
    change:
      "Use /connect to save a key in a private auth.json file, /model to select a default and /settings for other preferences. When the provider has a nonempty key in the environment, Rath uses that value first.",
    excerpts: [[0, 19, 10]],
    focus: [
      "if from_env",
      "An early return ends the search as soon as the environment supplies a value. The saved key is consulted only when that lookup comes up empty.",
    ],
    tradeoff:
      "Changing a saved key has no effect while a shell variable overrides it. Check where a credential came from before replacing it. Never paste the value into a support request.",
    check:
      "After a CI job overrides the saved key, which key does a new shell use if it has no override?",
    answer:
      "The saved key, if available. Resolving an environment variable does not overwrite auth.json.",
    bridge:
      "Return to the full architecture and trace your first prompt from the installed command to a provider, through a tool call and back to the terminal.",
  },
];

export const guideLink = (index: number) => "#/guide/" + lessons[index].id;
export const lessonNumber = (index: number) =>
  String(index + 1).padStart(2, "0");
export const resumeKey = "harness-last-lesson";

export const REPO_URL = "https://github.com/UltraInstinct21/rath-cli";

// Private browsing or a full storage quota can prevent persistent saves.
const temporaryProgress = new Map<string, string>();

function readProgress(key: string) {
  if (temporaryProgress.has(key)) return temporaryProgress.get(key);
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

export function saveProgress(key: string, value: string) {
  try {
    localStorage.setItem(key, value);
    temporaryProgress.delete(key);
    return true;
  } catch {
    temporaryProgress.set(key, value);
    return false;
  }
}

export function lastLessonIndex() {
  const id = readProgress(resumeKey);
  return lessons.findIndex((lesson) => lesson.id === id);
}

export function isComplete(id: string) {
  return readProgress("rath-done-" + id) === "yes";
}
