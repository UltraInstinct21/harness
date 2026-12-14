import { ArrowRight, ExternalLink } from "lucide-react";
import { DEEP_DIVES } from "../data/deepDives";
import { BUILD_CHAPTERS, REPO_URL } from "../data/stages";
import { ArchitectureDiagram } from "./ArchitectureDiagram";
import { CodeBlock } from "./CodeBlock";

interface OverviewPageProps {
  theme: "light" | "dark";
  onNavigate: (hash: string) => void;
}

const LIBRARY_USAGE_SNIPPET = `import asyncio
from contextlib import aclosing
from pydantic import BaseModel, SecretStr
from harness import (
    Agent,
    AgentConfig,
    AgentState,
    AgentTextDeltaEvent,
    ExecutionBudget,
    ProviderConfig,
    RunCompletedEvent,
    RunFailedEvent,
    Tool,
    ToolExecutionStartedEvent,
    ToolRegistry,
    create_default_registry,
)

class AddArgs(BaseModel):
    a: int
    b: int

async def main() -> None:
    tools = ToolRegistry()
    tools.register(
        Tool(name="add", description="Add two integers", args_model=AddArgs, handler=lambda x: x.a + x.b)
    )

    provider = create_default_registry().create(
        ProviderConfig(provider="anthropic", api_key=SecretStr("..."))
    )
    agent = Agent(
        provider=provider,
        config=AgentConfig(
            model="claude-sonnet-4-20250514",
            budget=ExecutionBudget(max_turns=8, max_tool_calls=15),
        ),
        tools=tools,
    )
    state = AgentState()

    async with provider:
        async with aclosing(agent.run("What is 2 + 3 and 10 + 20?", state=state)) as events:
            async for event in events:
                match event:
                    case AgentTextDeltaEvent(text=text):
                        print(text, end="", flush=True)
                    case ToolExecutionStartedEvent(tool_call=call):
                        print(f"\\n[tool] {call.name}({call.arguments})")
                    case RunCompletedEvent(stop_reason=reason):
                        print(f"\\n[done: {reason}]")
                    case RunFailedEvent(error=err):
                        print(f"\\n[failed: {err}]")

asyncio.run(main())`;

const DEEP_DIVE_HOOKS: Record<string, string> = {
  "four-granularities":
    "Step through an interactive 6-frame trace from raw TCP packets to stdout tokens, including keep-alives, empty role frames, and dual completion signals.",
  "sse-state-machine":
    "How a single trailing '\\r' split across TCP chunks can corrupt an event stream, and the exact WHATWG rules and edge cases inside SSEParser.",
  "async-generators-aclosing":
    "Why breaking out of an async for loop leaks open HTTP sockets in Python, how nested contextlib.aclosing() unwinds them, and local vs server cancellation.",
  "errors-and-real-bugs":
    "Transport errors, HTTP-200 mid-stream failures, atomic history rollback, and a real httpx.StreamClosed crash path uncovered in Stage 2 and fixed in Stage 3.",
  "deterministic-testing":
    "How constructor-injected httpx.MockTransport, asyncio.Event gates, contract tests, and _ScriptedProvider verify 218 scenarios with zero live API calls.",
  "multi-provider-normalization":
    "Why ModelProvider.stream() must omit async in a Protocol, how OpenAI and Anthropic disagree on almost every wire detail, and how pure normalizers unify them.",
  "native-tool-calling":
    "Single-source Pydantic schemas, sync thread-pool timeouts, parallel StreamAccumulator assembly, and an honest audit of a Stage 4 HTTP-400 orphan-result trap.",
  "core-agent-loop":
    "How incomplete_turn_start rollback protects OpenAI and Anthropic history on cancellation, why retries only fire before the first token, and five Stage 5 loop bugs caught in audit.",
};

export function OverviewPage({ theme, onNavigate }: OverviewPageProps) {
  return (
    <article className="prose">
      <h1 className="page-title">Building an LLM agent harness from scratch</h1>
      <p className="page-lead">
        Most agent libraries hide the most interesting engineering behind a single
        method call. <code>harness</code> strips that abstraction away: built in
        Python 3.14 directly over raw HTTP, async generators, Pydantic v2 unions,
        wire protocols, typed tool execution, and an event-driven agent loop,
        documenting every design decision, failure mode, and line of code.
      </p>

      <div className="hero-actions">
        <button
          type="button"
          className="btn-primary"
          onClick={() => onNavigate("#/guide/chapter-0-first-stream")}
        >
          Start the build guide
          <ArrowRight size={15} strokeWidth={1.6} aria-hidden="true" />
        </button>
        <button
          type="button"
          className="btn-secondary"
          onClick={() => onNavigate("#/deep-dives/four-granularities")}
        >
          Jump to deep dives
        </button>
        <a
          className="btn-secondary"
          href={REPO_URL}
          target="_blank"
          rel="noreferrer"
        >
          Source on GitHub
          <ExternalLink size={14} strokeWidth={1.6} aria-hidden="true" />
        </a>
      </div>

      <h2 className="section-heading">Why build it from first principles</h2>
      <p>
        When you call an LLM through a high-level framework, five distinct layers
        collapse into an opaque black box. The moment something goes wrong in
        production, a multi-byte UTF-8 sequence splits across TCP packets, an
        upstream provider emits an error JSON payload after returning HTTP 200, an
        early <code>break</code> leaks an HTTP socket, or a cancelled tool leaves a
        dangling <code>tool_call_id</code> that poisons every future turn.
      </p>
      <p>
        This project builds the harness layer by layer so every boundary is visible,
        testable, and understood. Through Stage 5, the harness connects a
        provider-agnostic WHATWG SSE parser, immutable Pydantic v2 domain types, a
        structural <code>ModelProvider</code> protocol with OpenAI/OpenRouter and
        Anthropic adapters, Pydantic-backed <code>Tool</code> /{" "}
        <code>ToolRegistry</code> execution, a pure <code>StreamAccumulator</code>,
        and an event-driven <code>Agent</code> runtime with execution budgets, safe
        retries, rollback invariants, and 218 offline tests.
      </p>

      <ArchitectureDiagram />

      <h2 className="section-heading">Explore the deep dives</h2>
      <p>
        If you want to go straight under the hood, each technical monograph dissects
        one subtle problem encountered while building the harness, grounded directly
        in the real source files.
      </p>

      <div className="editorial-list">
        {DEEP_DIVES.map((dive, idx) => (
          <button
            key={dive.id}
            type="button"
            className="editorial-row"
            onClick={() => onNavigate(`#/deep-dives/${dive.id}`)}
          >
            <div className="editorial-row-main">
              <div className="editorial-row-title">
                <span>
                  {idx + 1}. {dive.title}
                </span>
                <ArrowRight
                  size={15}
                  strokeWidth={1.6}
                  className="editorial-arrow"
                  aria-hidden="true"
                />
              </div>
              <p className="editorial-row-desc">
                {DEEP_DIVE_HOOKS[dive.id] ?? dive.subtitle}
              </p>
            </div>
            <div className="editorial-row-meta mono">
              <span>{dive.readingTime}</span>
              <span>{dive.sourceFiles.slice(0, 2).join(", ")}</span>
            </div>
          </button>
        ))}
      </div>

      <h2 className="section-heading">Follow the progressive build guide</h2>
      <p>
        Prefer to watch the codebase evolve one constraint at a time? The build guide
        walks sequentially from the first raw streaming request through multi-provider
        abstractions, native tool calling, and the core agent loop, with the exact
        code from each stage readable side by side.
      </p>

      <div className="editorial-list">
        {BUILD_CHAPTERS.map((chapter) => (
          <button
            key={chapter.id}
            type="button"
            className="editorial-row"
            onClick={() => onNavigate(`#/guide/${chapter.id}`)}
          >
            <div className="editorial-row-main">
              <div className="editorial-row-title">
                <span>
                  <span className="mono chapter-tag">{chapter.chapterNumber}</span>{" "}
                  {chapter.title}
                </span>
                <ArrowRight
                  size={15}
                  strokeWidth={1.6}
                  className="editorial-arrow"
                  aria-hidden="true"
                />
              </div>
              <p className="editorial-row-desc">{chapter.tagline}</p>
            </div>
            <div className="editorial-row-meta mono tabular">
              <span>{chapter.files.length} files</span>
              <span>{chapter.testCount} tests</span>
            </div>
          </button>
        ))}
      </div>

      <h2 className="section-heading">What the library looks like today</h2>
      <p>
        Wire any registered <code>ModelProvider</code> and <code>ToolRegistry</code>{" "}
        into <code>Agent</code>, attach an <code>ExecutionBudget</code>, and iterate
        structured <code>AgentEvent</code>s while conversation history, tool calls,
        retries, and cancellation rollback stay encapsulated inside the loop.
      </p>

      <CodeBlock
        title="Running the event-driven Agent loop (Stage 5)"
        language="python"
        code={LIBRARY_USAGE_SNIPPET}
        theme={theme}
      />

      <p>
        Curious how all 5 layers fit together and what comes next in Stage 6 (local
        execution runtime with workspace confinement and built-in coding tools)?
        Continue to{" "}
        <a
          href="#/architecture"
          onClick={(e) => {
            e.preventDefault();
            onNavigate("#/architecture");
          }}
        >
          Architecture and roadmap
        </a>
        .
      </p>
    </article>
  );
}
