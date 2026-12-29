import { useState } from "react";
import { ArrowDown, ArrowLeft, ArrowRight, RotateCcw } from "lucide-react";
import { areas, type AreaId } from "../data/architecture";

// Each drawing uses the same 24-pixel grid as the landing page artwork.
const glyphs = {
  interface: (
    <>
      <path d="M3 3h18v1h2v14h-2v1h-7v2h4v1H6v-1h4v-2H3v-1H1V4h2z" />
      <path fill="#82959c" d="M3 4h18v13H3z" />
      <path fill="#fdf3ce" d="M3 4h17v12H3z" />
      <path fill="#19383c" d="M4 5h15v10H4z" />
      <path
        fill="#a2ebbf"
        d="M6 7h2v1h1v1h1v2H9v1H8v1H6v-2h2V9H6zm5 4h5v2h-5z"
      />
    </>
  ),
  loop: (
    <>
      <path d="M17 0h3v3h-1v3h2v2h2v10h-2v2h-3v3H6v-3H3v-2H1V8h2V6h2V5h12V3h-1V0z" />
      <path fill="#ff6a22" d="M17 1h2v1h-2zM7 19h10v3H7z" />
      <path fill="#ffba53" d="M7 19h9v1H7z" />
      <path fill="#d69159" d="M4 7h16v10H4zM5 16h14v3H5z" />
      <path fill="#fff1c3" d="M5 6h13v1h1v10H4V8h1zM2 10h1v5H2zm19 0h1v5h-1z" />
      <path d="M6 9h11v1h1v5h-1v1H6v-1H5v-5h1z" />
      <path fill="#ffcf64" d="M8 11h2v3H8zm5 0h2v3h-2z" />
    </>
  ),
  model: (
    <>
      <path d="M3 3h18v2h1v14h-1v2H3v-2H2V5h1z" />
      {[5, 10, 15].map((y, i) => (
        <g key={y} transform={"translate(0 " + y + ")"}>
          <path fill={["#c3bcf3", "#aa9cdb", "#9185c6"][i]} d="M4 0h16v4H4z" />
          <path fill="#f1edff" d="M4 0h15v1H4z" />
          <path d="M6 2h7v1H6zm9 0h1v1h-1z" />
          <path fill="#fdf6a3" d="M17 1h2v2h-2z" />
        </g>
      ))}
    </>
  ),
  tools: (
    <>
      <path
        d="M8 3h8v1h1v3h4v1h2v12h-1v1H2v-1H1V8h2V7h4V4h1zm1 2v2h6V5z"
        fillRule="evenodd"
      />
      <path fill="#c6512c" d="M3 9h18v10H3z" />
      <path fill="#ff9256" d="M3 9h17v3H3zm0 5h17v4H3z" />
      <path fill="#ffe7a7" d="M4 9h15v1H4z" />
      <path d="M2 12h20v2H2zm3-1h4v5H5zm10 0h4v5h-4z" />
      <path fill="#ffd975" d="M6 12h2v3H6zm10 0h2v3h-2z" />
    </>
  ),
  runtime: (
    <>
      <path d="M2 4h8v1h2v1h9v4h2v4h-1v4h-1v2h-1v1H2v-1H1V5h1z" />
      <path fill="#da8039" d="M3 5h6v1h2v2h8v3H5v4H3z" />
      <path fill="#fff3ce" d="M5 9h14v2H5z" />
      <path fill="#ffca61" d="M5 12h16v2h-1v4h-1v1H3v-2h1v-3h1z" />
      <path fill="#ffe99d" d="M5 12h16v1H5z" />
    </>
  ),
  session: (
    <>
      <path d="M3 2h15v1h2v2h2v16h-1v1H3v-1H2V3h1z" />
      <path fill="#4f9b94" d="M4 4h14v2h2v14H4z" />
      <path fill="#89ccc0" d="M4 4h14v3h1v12H4z" />
      <path d="M6 3h11v7H6zm-1 9h14v9H5z" />
      <path fill="#f9ebc9" d="M8 3h8v6H8zM6 13h12v7H6z" />
      <path d="M13 4h2v4h-2zM8 15h8v1H8zm0 2h6v1H8z" />
    </>
  ),
};

type Node = keyof typeof glyphs;
const trace: { id: Node; heading: string; detail: string; example: string }[] =
  [
    {
      id: "interface",
      heading: "Start with a question",
      detail:
        "The terminal passes your prompt to the agent. The loop returns events as it works. A terminal can print them, a script can read JSON, and an editor can update its own view.",
      example: "In maths.py, what is add(2, 3)?",
    },
    {
      id: "loop",
      heading: "Build the request",
      detail:
        "The agent combines your prompt with the instructions, recent history and available tools. It reserves space for a reply before asking the model what to do.",
      example: "ModelRequest(messages, tools)",
    },
    {
      id: "model",
      heading: "Ask for a file",
      detail:
        "The provider translates the model’s streamed reply into events. Here the model requests a tool. The agent waits for the full arguments before passing the call on.",
      example: 'read_file(path="maths.py")',
    },
    {
      id: "tools",
      heading: "Check the call",
      detail:
        "The registry finds the named tool and checks the permission policy. A read is allowed by default. If a call is denied, the agent gets an error and the file stays untouched.",
      example: "read_only + read_file → allow",
    },
    {
      id: "runtime",
      heading: "Read the workspace",
      detail:
        "The runtime checks the path and reads the file. The loop sends the result to the model on the next turn. Now it can explain why add(2, 3) returns −1 instead of 5.",
      example: "def add(a, b):\n    return a - b",
    },
    {
      id: "session",
      heading: "Keep the exchange",
      detail:
        "As events arrive, the CLI records messages and tool results in a workspace session. Resuming restores the conversation without running the file read again.",
      example: "rath --continue",
    },
  ];

function Wire({
  from,
  to,
  down = false,
  label,
  selected,
}: {
  from: Node;
  to: Node;
  down?: boolean;
  label: string;
  selected: Node;
}) {
  return (
    <div
      aria-hidden="true"
      className={"wire " + (down ? "vertical " : "") + from + "-" + to}
      data-on={selected === from || selected === to}
    >
      <span>{label}</span>
      <svg viewBox="0 0 100 12" preserveAspectRatio="none">
        <path
          d="M1 6H99M92 1L99 6L92 11M8 1L1 6L8 11"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.45"
          vectorEffect="non-scaling-stroke"
        />
      </svg>
    </div>
  );
}

export function ArchitectureDiagram({
  onInspect,
}: {
  onInspect: (id: AreaId) => void;
}) {
  const [index, setIndex] = useState(0);
  const step = trace[index];
  const { id } = step;
  return (
    <section className="arch-diagram" aria-label="Interactive system map">
      <p className="sr-only">
        The interface exchanges prompts and events with the agent loop and
        records session history. The loop talks to model providers and routes
        calls through the tool registry. Approved file operations use the local
        runtime.
      </p>
      <div className="map-paper">
        <div className="map-grid">
          <Wire from="interface" to="loop" label="Prompt" selected={id} />
          <Wire from="loop" to="model" label="Request" selected={id} />
          <Wire from="loop" to="tools" down label="Tool call" selected={id} />
          <Wire
            from="interface"
            to="session"
            down
            label="History"
            selected={id}
          />
          <Wire from="tools" to="runtime" label="File I/O" selected={id} />
          {trace.map((item, i) => (
            <button
              className={"map-node node-" + item.id}
              key={item.id}
              aria-pressed={index === i}
              onClick={() => setIndex(i)}
            >
              <svg
                aria-hidden="true"
                viewBox="0 0 24 24"
                fill="#222736"
                shapeRendering="crispEdges"
              >
                {glyphs[item.id]}
              </svg>
              {areas[item.id].name}
            </button>
          ))}
        </div>
      </div>
      <div className="trace-story">
        <div className="trace-controls">
          <span>
            Step {index + 1} of {trace.length}
          </span>
          <button
            aria-label="Previous step"
            disabled={index === 0}
            onClick={() => setIndex(index - 1)}
          >
            <ArrowLeft />
          </button>
          <button
            aria-label={
              index === trace.length - 1 ? "Replay walkthrough" : "Next step"
            }
            onClick={() => setIndex((index + 1) % trace.length)}
          >
            {index === trace.length - 1 ? <RotateCcw /> : <ArrowRight />}
          </button>
        </div>
        <div aria-live="polite" aria-atomic="true">
          <h2>{step.heading}</h2>
          <pre>{step.example}</pre>
          <p>{step.detail}</p>
        </div>
        <button className="inspect-source" onClick={() => onInspect(id)}>
          Find the source <ArrowDown size={16} />
        </button>
      </div>
    </section>
  );
}
