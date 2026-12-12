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
from pydantic import BaseModel, SecretStr
from harness import (
    Message,
    ModelRequest,
    ProviderConfig,
    Tool,
    ToolRegistry,
    accumulate_stream,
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
    messages = [Message.user("What is 2 + 3?")]

    async with provider:
        turn1 = await accumulate_stream(
            provider.stream(ModelRequest(model="claude-sonnet-4-20250514", messages=messages, tools=tools.to_specs()))
        )
        messages.append(turn1.message)
        for call in turn1.tool_calls:
            result = await tools.execute(call, default_timeout=10.0)
            messages.append(Message.tool_result(result))

        turn2 = await accumulate_stream(
            provider.stream(ModelRequest(model="claude-sonnet-4-20250514", messages=messages, tools=tools.to_specs()))
        )
        print(turn2.message.text)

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
    "How constructor-injected httpx.MockTransport, asyncio.Event gates, and cross-provider contract tests verify 210 scenarios in 0.61s with zero live API calls.",
  "multi-provider-normalization":
    "Why ModelProvider.stream() must omit async in a Protocol, how OpenAI and Anthropic disagree on almost every wire detail, and how pure normalizers unify them.",
  "native-tool-calling":
    "Single-source Pydantic schemas, sync thread-pool timeouts, parallel StreamAccumulator assembly, and an honest audit of a Stage 4 HTTP-400 orphan-result trap.",
};

export function OverviewPage({ theme, onNavigate }: OverviewPageProps) {
  return (
    <article className="prose">
      <h1 className="page-title">Building an LLM agent harness from scratch</h1>
      <p className="page-lead">
        Most agent libraries hide the most interesting engineering behind a single
        method call. <code>harness</code> strips that abstraction away: built in
        Python 3.14 directly over raw HTTP, async generators, Pydantic v2 unions,
        wire protocols, and typed tool execution, documenting every design decision,
        failure mode, and line of code as the system grows into an agent runtime.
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
        When you call an LLM through a high-level SDK, distinct layers collapse into
        an opaque black box. The moment something goes wrong in production, a
        multi-byte UTF-8 sequence splits across TCP packets, an upstream provider
        emits an error JSON payload after returning HTTP 200, an early{" "}
        <code>break</code> leaves an HTTP connection pinned open, or a streamed tool
        call returns broken JSON mid-turn.
      </p>
      <p>
        This project builds the harness layer by layer so every boundary is visible,
        testable, and understood. Through Stage 4, the harness combines a
        provider-agnostic WHATWG SSE parser, immutable Pydantic v2 domain types, a
        structural <code>ModelProvider</code> protocol with OpenAI/OpenRouter and
        Anthropic adapters, a <code>ProviderRegistry</code>, native Pydantic-backed{" "}
        <code>Tool</code> / <code>ToolRegistry</code> execution, a pure{" "}
        <code>StreamAccumulator</code>, and 210 offline tests running in 0.61s.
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
        abstractions and native tool calling, with the exact code from each stage
        readable side by side.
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
        Register typed Python functions in <code>ToolRegistry</code>, pass{" "}
        <code>tools.to_specs()</code> on a <code>ModelRequest</code>, accumulate
        streamed events into a complete assistant message via{" "}
        <code>accumulate_stream()</code>, and execute tool calls safely with
        normalized <code>ToolResultBlock</code> feedback across either OpenAI or
        Anthropic.
      </p>

      <CodeBlock
        title="Provider-agnostic streaming and native tool execution (Stage 4)"
        language="python"
        code={LIBRARY_USAGE_SNIPPET}
        theme={theme}
      />

      <p>
        Curious how these modules connect and how Stage 5 will assemble them into an
        event-driven agent loop? Continue to{" "}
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
