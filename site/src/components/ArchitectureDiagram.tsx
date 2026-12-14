export function ArchitectureDiagram() {
  return (
    <figure className="diagram-frame">
      <svg
        viewBox="0 0 880 594"
        role="img"
        aria-label="Five-layer architecture of harness: CLI package with monochrome TUI and headless runner, Agent loop runtime, Provider contracts alongside Tools, Permissions, and LocalRuntime, OpenAI and Anthropic adapters, and shared SSE wire framing"
        style={{ width: "100%", height: "auto", display: "block" }}
      >
        <defs>
          <marker
            id="arrow-down"
            viewBox="0 0 10 10"
            refX="5"
            refY="5"
            markerWidth="6"
            markerHeight="6"
            orient="auto-start-reverse"
          >
            <path d="M 0 1 L 10 5 L 0 9 z" fill="currentColor" />
          </marker>
        </defs>

        {/* Layer 5: CLI Package (Interactive TUI + Headless) */}
        <g>
          <rect
            x="24"
            y="14"
            width="832"
            height="78"
            rx="5"
            fill="var(--bg)"
            stroke="var(--ink)"
            strokeWidth="1.25"
          />
          <text
            x="44"
            y="40"
            fill="var(--ink)"
            fontFamily="var(--font-mono)"
            fontSize="13.5"
            fontWeight="600"
          >
            Layer 5: CLI Package (src/harness/cli/: app, tui, render, commands, theme, headless)
          </text>
          <text
            x="44"
            y="62"
            fill="var(--ink-secondary)"
            fontFamily="var(--font-sans)"
            fontSize="12.3"
          >
            Typer flags + piped stdin -&gt; monochrome HarnessTUI (pinned bar, Rich ANSI, inline Future approvals) or headless text/JSONL
          </text>
          <text
            x="44"
            y="80"
            fill="var(--ink-muted)"
            fontFamily="var(--font-mono)"
            fontSize="11.2"
          >
            Strictly isolated UI boundary: zero typer / rich / prompt_toolkit imports in Layers 1 to 4 (verified by pytest)
          </text>
        </g>

        {/* Arrows Layer 5 <-> Layer 4 */}
        <g color="var(--ink-muted)">
          <line
            x1="230"
            y1="92"
            x2="230"
            y2="124"
            stroke="currentColor"
            strokeWidth="1.2"
            markerEnd="url(#arrow-down)"
          />
          <text
            x="241"
            y="112"
            fill="var(--ink-muted)"
            fontFamily="var(--font-mono)"
            fontSize="11.2"
          >
            agent.run(prompt, state=state)
          </text>

          <line
            x1="645"
            y1="124"
            x2="645"
            y2="92"
            stroke="var(--accent-blue)"
            strokeWidth="1.3"
            markerEnd="url(#arrow-down)"
          />
          <text
            x="656"
            y="112"
            fill="var(--accent-blue)"
            fontFamily="var(--font-mono)"
            fontSize="11.2"
          >
            AsyncIterator[AgentEvent]
          </text>
        </g>

        {/* Layer 4: Core Agent Loop */}
        <g>
          <rect
            x="24"
            y="126"
            width="832"
            height="78"
            rx="5"
            fill="var(--bg)"
            stroke="var(--ink)"
            strokeWidth="1.4"
          />
          <text
            x="44"
            y="152"
            fill="var(--ink)"
            fontFamily="var(--font-mono)"
            fontSize="13.5"
            fontWeight="600"
          >
            Layer 4: Core Agent Loop (src/harness/agent/: loop.py, state.py, events.py)
          </text>
          <text
            x="44"
            y="173"
            fill="var(--ink-secondary)"
            fontFamily="var(--font-sans)"
            fontSize="12.3"
          >
            Multi-turn think/act loop: ExecutionBudget checks, pre-output retries, output truncation, incomplete_turn_start rollback
          </text>
          <text
            x="44"
            y="192"
            fill="var(--ink-muted)"
            fontFamily="var(--font-mono)"
            fontSize="11.2"
          >
            Forwards AgentTextDeltaEvent live while StreamAccumulator assembles tool calls &amp; usage
          </text>
        </g>

        {/* Arrows Layer 4 <-> Layer 3 */}
        <g color="var(--ink-muted)">
          <line
            x1="225"
            y1="204"
            x2="225"
            y2="236"
            stroke="currentColor"
            strokeWidth="1.2"
            markerEnd="url(#arrow-down)"
          />
          <text
            x="236"
            y="224"
            fill="var(--ink-muted)"
            fontFamily="var(--font-mono)"
            fontSize="11.2"
          >
            ModelRequest(tools=...)
          </text>

          <line
            x1="650"
            y1="204"
            x2="650"
            y2="236"
            stroke="var(--accent-blue)"
            strokeWidth="1.2"
            markerEnd="url(#arrow-down)"
          />
          <text
            x="661"
            y="224"
            fill="var(--accent-blue)"
            fontFamily="var(--font-mono)"
            fontSize="11.2"
          >
            authorize() -&gt; execute() -&gt; Runtime
          </text>
        </g>

        {/* Layer 3: Split into Provider Contracts/Types (Left) & Tools/Permissions/Runtime (Right) */}
        <g>
          <rect
            x="24"
            y="238"
            width="404"
            height="92"
            rx="5"
            fill="var(--bg)"
            stroke="var(--ink)"
            strokeWidth="1.25"
          />
          <text
            x="40"
            y="263"
            fill="var(--ink)"
            fontFamily="var(--font-mono)"
            fontSize="13"
            fontWeight="600"
          >
            Contracts &amp; Types (types.py, provider/base &amp; registry)
          </text>
          <text
            x="40"
            y="285"
            fill="var(--ink-secondary)"
            fontFamily="var(--font-sans)"
            fontSize="12"
          >
            Pydantic v2 Message, ToolSpec, 8-variant StreamEvent
          </text>
          <text
            x="40"
            y="306"
            fill="var(--ink-muted)"
            fontFamily="var(--font-mono)"
            fontSize="11.2"
          >
            ModelProvider Protocol, ProviderRegistry, 8 errors
          </text>

          <rect
            x="452"
            y="238"
            width="404"
            height="92"
            rx="5"
            fill="var(--bg)"
            stroke="var(--ink)"
            strokeWidth="1.25"
          />
          <text
            x="468"
            y="263"
            fill="var(--ink)"
            fontFamily="var(--font-mono)"
            fontSize="13"
            fontWeight="600"
          >
            Tools, Permissions &amp; Runtime (tools/, permissions, runtime/)
          </text>
          <text
            x="468"
            y="285"
            fill="var(--ink-secondary)"
            fontFamily="var(--font-sans)"
            fontSize="12"
          >
            PermissionPolicy -&gt; read_file, write_file, edit_file, shell
          </text>
          <text
            x="468"
            y="306"
            fill="var(--ink-muted)"
            fontFamily="var(--font-mono)"
            fontSize="11.2"
          >
            LocalRuntime: resolve_path, atomic writes, killpg
          </text>
        </g>

        {/* Arrows Layer 3 -> Layer 2 adapters */}
        <g color="var(--ink-muted)">
          <line
            x1="225"
            y1="330"
            x2="225"
            y2="364"
            stroke="currentColor"
            strokeWidth="1.2"
            markerEnd="url(#arrow-down)"
          />
          <line
            x1="650"
            y1="364"
            x2="650"
            y2="330"
            stroke="var(--accent-blue)"
            strokeWidth="1.2"
            markerEnd="url(#arrow-down)"
          />
          <text
            x="295"
            y="351"
            fill="var(--ink-muted)"
            fontFamily="var(--font-mono)"
            fontSize="11.2"
          >
            structural ModelProvider -&gt; StreamEvent[] -&gt; StreamAccumulator
          </text>
        </g>

        {/* Layer 2: Two side-by-side Provider Adapters */}
        <g>
          <rect
            x="24"
            y="366"
            width="404"
            height="88"
            rx="5"
            fill="var(--bg)"
            stroke="var(--ink)"
            strokeWidth="1.25"
          />
          <text
            x="40"
            y="391"
            fill="var(--ink)"
            fontFamily="var(--font-mono)"
            fontSize="13"
            fontWeight="600"
          >
            provider/openai.py (OpenAI / OpenRouter)
          </text>
          <text
            x="40"
            y="413"
            fill="var(--ink-secondary)"
            fontFamily="var(--font-sans)"
            fontSize="12"
          >
            POST /chat/completions, function.parameters, tool_calls
          </text>
          <text
            x="40"
            y="434"
            fill="var(--ink-muted)"
            fontFamily="var(--font-mono)"
            fontSize="11.2"
          >
            _StreamNormalizer: tool_calls -&gt; tool_use, [DONE]
          </text>

          <rect
            x="452"
            y="366"
            width="404"
            height="88"
            rx="5"
            fill="var(--bg)"
            stroke="var(--ink)"
            strokeWidth="1.25"
          />
          <text
            x="468"
            y="391"
            fill="var(--ink)"
            fontFamily="var(--font-mono)"
            fontSize="13"
            fontWeight="600"
          >
            provider/anthropic.py (Anthropic Messages)
          </text>
          <text
            x="468"
            y="413"
            fill="var(--ink-secondary)"
            fontFamily="var(--font-sans)"
            fontSize="12"
          >
            POST /v1/messages, input_schema, tool_result merge
          </text>
          <text
            x="468"
            y="434"
            fill="var(--ink-muted)"
            fontFamily="var(--font-mono)"
            fontSize="11.2"
          >
            _AnthropicStreamNormalizer: typed SSE + split usage
          </text>
        </g>

        {/* Arrows Layer 2 <-> Layer 1 */}
        <g color="var(--ink-muted)">
          <line
            x1="225"
            y1="454"
            x2="225"
            y2="492"
            stroke="var(--accent-green)"
            strokeWidth="1.3"
            markerEnd="url(#arrow-down)"
          />
          <line
            x1="650"
            y1="454"
            x2="650"
            y2="492"
            stroke="var(--accent-green)"
            strokeWidth="1.3"
            markerEnd="url(#arrow-down)"
          />
          <text
            x="298"
            y="478"
            fill="var(--accent-green)"
            fontFamily="var(--font-mono)"
            fontSize="11.5"
          >
            both reuse iter_sse_events(response.aiter_text())
          </text>
        </g>

        {/* Layer 1: Shared SSE Wire Framing */}
        <g>
          <rect
            x="24"
            y="494"
            width="832"
            height="82"
            rx="5"
            fill="var(--bg)"
            stroke="var(--ink)"
            strokeWidth="1.25"
          />
          <text
            x="44"
            y="521"
            fill="var(--ink)"
            fontFamily="var(--font-mono)"
            fontSize="13.5"
            fontWeight="600"
          >
            Layer 1: Shared WHATWG Wire Framing (src/harness/sse.py) + Pooled httpx.AsyncClient
          </text>
          <text
            x="44"
            y="543"
            fill="var(--ink-secondary)"
            fontFamily="var(--font-sans)"
            fontSize="12.5"
          >
            SSEEvent (frozen, slotted), stateful SSEParser (LF / CRLF / CR + trailing '\r' hold-back + flush), iter_sse_events()
          </text>
          <text
            x="44"
            y="562"
            fill="var(--ink-muted)"
            fontFamily="var(--font-mono)"
            fontSize="11.2"
          >
            Zero JSON or vendor knowledge; identical wire parser serves OpenAI, OpenRouter, Anthropic, and legacy client.py
          </text>
        </g>
      </svg>
      <figcaption className="diagram-caption">
        Current 5-layer architecture after Stage 7. All terminal UI dependencies (Typer, Rich, Prompt Toolkit) live strictly inside Layer 5 (src/harness/cli/), verified by an automated import-boundary test.
      </figcaption>
    </figure>
  );
}
