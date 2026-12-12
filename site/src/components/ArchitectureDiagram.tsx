export function ArchitectureDiagram() {
  return (
    <figure className="diagram-frame">
      <svg
        viewBox="0 0 880 486"
        role="img"
        aria-label="Four-layer architecture of harness: CLI consumer, Tools and StreamAccumulator alongside ProviderRegistry and ModelProvider protocol, OpenAI and Anthropic adapters, and shared SSE wire framing"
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

        {/* Layer 4: Consumer / CLI (future Stage 5 Agent Loop sits here) */}
        <g>
          <rect
            x="24"
            y="14"
            width="832"
            height="72"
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
            Layer 4: Vendor-Blind Consumer / CLI (src/harness/cli.py)
          </text>
          <text
            x="44"
            y="63"
            fill="var(--ink-secondary)"
            fontFamily="var(--font-sans)"
            fontSize="12.5"
          >
            Zero httpx imports. Drives ProviderRegistry, ModelRequest, StreamEvent matching (and Stage 5 agent loop)
          </text>
        </g>

        {/* Arrows Layer 4 <-> Layer 3 */}
        <g color="var(--ink-muted)">
          <line
            x1="225"
            y1="86"
            x2="225"
            y2="122"
            stroke="currentColor"
            strokeWidth="1.2"
            markerEnd="url(#arrow-down)"
          />
          <text
            x="236"
            y="108"
            fill="var(--ink-muted)"
            fontFamily="var(--font-mono)"
            fontSize="11.2"
          >
            ModelRequest(tools=...)
          </text>

          <line
            x1="650"
            y1="122"
            x2="650"
            y2="86"
            stroke="var(--accent-blue)"
            strokeWidth="1.3"
            markerEnd="url(#arrow-down)"
          />
          <text
            x="661"
            y="108"
            fill="var(--accent-blue)"
            fontFamily="var(--font-mono)"
            fontSize="11.2"
          >
            AccumulatedResponse / ToolResult
          </text>
        </g>

        {/* Layer 3: Split into Provider Contracts/Types (Left) & Tools/Accumulator (Right) */}
        <g>
          <rect
            x="24"
            y="124"
            width="404"
            height="92"
            rx="5"
            fill="var(--bg)"
            stroke="var(--ink)"
            strokeWidth="1.25"
          />
          <text
            x="40"
            y="150"
            fill="var(--ink)"
            fontFamily="var(--font-mono)"
            fontSize="13"
            fontWeight="600"
          >
            Contracts &amp; Types (types.py, provider/base &amp; registry)
          </text>
          <text
            x="40"
            y="173"
            fill="var(--ink-secondary)"
            fontFamily="var(--font-sans)"
            fontSize="12"
          >
            Pydantic v2 Message, ToolSpec, 8-variant StreamEvent
          </text>
          <text
            x="40"
            y="194"
            fill="var(--ink-muted)"
            fontFamily="var(--font-mono)"
            fontSize="11.2"
          >
            ModelProvider Protocol, ProviderRegistry, 8 errors
          </text>

          <rect
            x="452"
            y="124"
            width="404"
            height="92"
            rx="5"
            fill="var(--bg)"
            stroke="var(--ink)"
            strokeWidth="1.25"
          />
          <text
            x="468"
            y="150"
            fill="var(--ink)"
            fontFamily="var(--font-mono)"
            fontSize="13"
            fontWeight="600"
          >
            Tools &amp; Accumulation (src/harness/tools/)
          </text>
          <text
            x="468"
            y="173"
            fill="var(--ink-secondary)"
            fontFamily="var(--font-sans)"
            fontSize="12"
          >
            Tool (args_model -&gt; JSON Schema), ToolRegistry.execute()
          </text>
          <text
            x="468"
            y="194"
            fill="var(--ink-muted)"
            fontFamily="var(--font-mono)"
            fontSize="11.2"
          >
            StreamAccumulator: parallel tool calls + usage merge
          </text>
        </g>

        {/* Arrows Layer 3 -> Layer 2 adapters */}
        <g color="var(--ink-muted)">
          <line
            x1="225"
            y1="216"
            x2="225"
            y2="254"
            stroke="currentColor"
            strokeWidth="1.2"
            markerEnd="url(#arrow-down)"
          />
          <line
            x1="650"
            y1="254"
            x2="650"
            y2="216"
            stroke="var(--accent-blue)"
            strokeWidth="1.2"
            markerEnd="url(#arrow-down)"
          />
          <text
            x="286"
            y="240"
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
            y="256"
            width="404"
            height="92"
            rx="5"
            fill="var(--bg)"
            stroke="var(--ink)"
            strokeWidth="1.25"
          />
          <text
            x="40"
            y="282"
            fill="var(--ink)"
            fontFamily="var(--font-mono)"
            fontSize="13"
            fontWeight="600"
          >
            provider/openai.py (OpenAI / OpenRouter)
          </text>
          <text
            x="40"
            y="305"
            fill="var(--ink-secondary)"
            fontFamily="var(--font-sans)"
            fontSize="12"
          >
            POST /chat/completions, function.parameters, tool_calls
          </text>
          <text
            x="40"
            y="326"
            fill="var(--ink-muted)"
            fontFamily="var(--font-mono)"
            fontSize="11.2"
          >
            _StreamNormalizer: tool_calls -&gt; tool_use, [DONE]
          </text>

          <rect
            x="452"
            y="256"
            width="404"
            height="92"
            rx="5"
            fill="var(--bg)"
            stroke="var(--ink)"
            strokeWidth="1.25"
          />
          <text
            x="468"
            y="282"
            fill="var(--ink)"
            fontFamily="var(--font-mono)"
            fontSize="13"
            fontWeight="600"
          >
            provider/anthropic.py (Anthropic Messages)
          </text>
          <text
            x="468"
            y="305"
            fill="var(--ink-secondary)"
            fontFamily="var(--font-sans)"
            fontSize="12"
          >
            POST /v1/messages, input_schema, tool_result merge
          </text>
          <text
            x="468"
            y="326"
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
            y1="348"
            x2="225"
            y2="386"
            stroke="var(--accent-green)"
            strokeWidth="1.3"
            markerEnd="url(#arrow-down)"
          />
          <line
            x1="650"
            y1="348"
            x2="650"
            y2="386"
            stroke="var(--accent-green)"
            strokeWidth="1.3"
            markerEnd="url(#arrow-down)"
          />
          <text
            x="298"
            y="372"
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
            y="388"
            width="832"
            height="82"
            rx="5"
            fill="var(--bg)"
            stroke="var(--ink)"
            strokeWidth="1.25"
          />
          <text
            x="44"
            y="415"
            fill="var(--ink)"
            fontFamily="var(--font-mono)"
            fontSize="13.5"
            fontWeight="600"
          >
            Layer 1: Shared WHATWG Wire Framing (src/harness/sse.py) + Pooled httpx.AsyncClient
          </text>
          <text
            x="44"
            y="437"
            fill="var(--ink-secondary)"
            fontFamily="var(--font-sans)"
            fontSize="12.5"
          >
            SSEEvent (frozen, slotted), stateful SSEParser (LF / CRLF / CR + trailing '\r' hold-back + flush), iter_sse_events()
          </text>
          <text
            x="44"
            y="456"
            fill="var(--ink-muted)"
            fontFamily="var(--font-mono)"
            fontSize="11.2"
          >
            Zero JSON or vendor knowledge; identical wire parser serves OpenAI, OpenRouter, Anthropic, and legacy client.py
          </text>
        </g>
      </svg>
      <figcaption className="diagram-caption">
        Current 4-layer architecture after Stage 4. ToolRegistry exports deterministic ToolSpecs into ModelRequest, providers serialize them to OpenAI or Anthropic wire formats, and StreamAccumulator reassembles streamed events into executable ToolCallBlocks.
      </figcaption>
    </figure>
  );
}
