export function ArchitectureDiagram() {
  return (
    <figure className="diagram-frame">
      <svg
        viewBox="0 0 880 370"
        role="img"
        aria-label="Three-layer streaming architecture of harness: cli.py, client.py, sse.py, and httpx"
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

        {/* Layer 3: CLI */}
        <g>
          <rect
            x="24"
            y="14"
            width="832"
            height="76"
            rx="5"
            fill="var(--bg)"
            stroke="var(--ink)"
            strokeWidth="1.25"
          />
          <text
            x="44"
            y="42"
            fill="var(--ink)"
            fontFamily="var(--font-mono)"
            fontSize="13.5"
            fontWeight="600"
          >
            Layer 3: Consumer / CLI (src/harness/cli.py)
          </text>
          <text
            x="44"
            y="66"
            fill="var(--ink-secondary)"
            fontFamily="var(--font-sans)"
            fontSize="12.5"
          >
            Loads .env, owns in-memory messages[], wraps stream in aclosing(), renders tokens, rolls back failed turns
          </text>
        </g>

        {/* Arrows Layer 3 <-> Layer 2 */}
        <g color="var(--ink-muted)">
          <line
            x1="280"
            y1="90"
            x2="280"
            y2="132"
            stroke="currentColor"
            strokeWidth="1.2"
            markerEnd="url(#arrow-down)"
          />
          <text
            x="292"
            y="115"
            fill="var(--ink-muted)"
            fontFamily="var(--font-mono)"
            fontSize="11.5"
          >
            list[dict[str, str]]
          </text>

          <line
            x1="610"
            y1="132"
            x2="610"
            y2="90"
            stroke="var(--accent-blue)"
            strokeWidth="1.3"
            markerEnd="url(#arrow-down)"
          />
          <text
            x="622"
            y="115"
            fill="var(--accent-blue)"
            fontFamily="var(--font-mono)"
            fontSize="11.5"
          >
            AsyncIterator[str] (deltas)
          </text>
        </g>

        {/* Layer 2: LLMClient */}
        <g>
          <rect
            x="24"
            y="134"
            width="832"
            height="84"
            rx="5"
            fill="var(--bg)"
            stroke="var(--ink)"
            strokeWidth="1.25"
          />
          <text
            x="44"
            y="162"
            fill="var(--ink)"
            fontFamily="var(--font-mono)"
            fontSize="13.5"
            fontWeight="600"
          >
            Layer 2: Async HTTP &amp; Payload Layer (src/harness/client.py)
          </text>
          <text
            x="44"
            y="184"
            fill="var(--ink-secondary)"
            fontFamily="var(--font-sans)"
            fontSize="12.5"
          >
            LLMClient owns pooled httpx.AsyncClient (+ injectable transport), generate() &amp; stream(), parse_stream_payload()
          </text>
          <text
            x="44"
            y="204"
            fill="var(--ink-muted)"
            fontFamily="var(--font-mono)"
            fontSize="11.5"
          >
            Tracks completed via [DONE] or finish_reason; raises StreamError on malformed JSON, HTTP-200 error, or premature EOF
          </text>
        </g>

        {/* Arrows Layer 2 <-> Layer 1 */}
        <g color="var(--ink-muted)">
          <line
            x1="280"
            y1="218"
            x2="280"
            y2="260"
            stroke="currentColor"
            strokeWidth="1.2"
            markerEnd="url(#arrow-down)"
          />
          <text
            x="292"
            y="243"
            fill="var(--ink-muted)"
            fontFamily="var(--font-mono)"
            fontSize="11.5"
          >
            response.aiter_text() (UTF-8 str chunks)
          </text>

          <line
            x1="610"
            y1="260"
            x2="610"
            y2="218"
            stroke="var(--accent-green)"
            strokeWidth="1.3"
            markerEnd="url(#arrow-down)"
          />
          <text
            x="622"
            y="243"
            fill="var(--accent-green)"
            fontFamily="var(--font-mono)"
            fontSize="11.5"
          >
            AsyncIterator[SSEEvent]
          </text>
        </g>

        {/* Layer 1: SSEParser */}
        <g>
          <rect
            x="24"
            y="262"
            width="832"
            height="84"
            rx="5"
            fill="var(--bg)"
            stroke="var(--ink)"
            strokeWidth="1.25"
          />
          <text
            x="44"
            y="290"
            fill="var(--ink)"
            fontFamily="var(--font-mono)"
            fontSize="13.5"
            fontWeight="600"
          >
            Layer 1: Provider-Agnostic Wire Framing (src/harness/sse.py)
          </text>
          <text
            x="44"
            y="312"
            fill="var(--ink-secondary)"
            fontFamily="var(--font-sans)"
            fontSize="12.5"
          >
            SSEEvent (frozen, slotted dataclass), stateful SSEParser (LF / CRLF / CR + trailing '\r' hold-back), iter_sse_events()
          </text>
          <text
            x="44"
            y="332"
            fill="var(--ink-muted)"
            fontFamily="var(--font-mono)"
            fontSize="11.5"
          >
            Deliberately blind to JSON and [DONE]; directly reusable for OpenRouter, Anthropic, and local SSE providers
          </text>
        </g>
      </svg>
      <figcaption className="diagram-caption">
        Current 3-layer streaming architecture. Each boundary isolates a single responsibility: terminal I/O never enters client.py, and provider JSON never enters sse.py.
      </figcaption>
    </figure>
  );
}
