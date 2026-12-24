import { useState } from "react";
import * as Tabs from "@radix-ui/react-tabs";
import { ArrowRight, ChevronDown, ChevronUp } from "lucide-react";
import { DEEP_DIVES } from "../data/deepDives";
import { BUILD_CHAPTERS } from "../data/stages";
import { ArchitectureDiagram } from "./ArchitectureDiagram";
import { CliShowcase } from "./CliShowcase";
import { CodeBlock } from "./CodeBlock";

interface OverviewPageProps {
  theme: "light" | "dark";
  onNavigate: (hash: string) => void;
}

const CLI_USAGE_SNIPPET = `# Launch the pinned-bar monochrome TUI
uv run harness --model anthropic/claude-sonnet-4-20250514 --workspace .

# Run one prompt headlessly with text stdout / diagnostic stderr
uv run harness -p "Summarize pyproject.toml" --permission-mode read_only

# Resume the latest session in this workspace
uv run harness --continue

# Stream structured JSONL AgentEvents from piped stdin (CI / scripting)
echo "List every dependency in pyproject.toml" | uv run harness --output jsonl`;

const LIBRARY_USAGE_SNIPPET = `import asyncio
from contextlib import aclosing
from pathlib import Path
from pydantic import SecretStr
from harness import (
    Agent, AgentConfig, AgentState, AgentTextDeltaEvent,
    LocalRuntime, PermissionPolicy, ProviderConfig,
    RunCompletedEvent, ToolExecutionStartedEvent,
    ToolRegistry, create_default_registry, register_builtin_tools,
)

async def main() -> None:
    runtime = LocalRuntime(Path.cwd())
    tools = register_builtin_tools(ToolRegistry(), runtime)
    provider = create_default_registry().create(
        ProviderConfig(provider="anthropic", api_key=SecretStr("..."))
    )
    agent = Agent(
        provider=provider,
        config=AgentConfig(model="claude-sonnet-4-20250514"),
        tools=tools,
        permission_policy=PermissionPolicy(mode="workspace"),
    )

    async with provider:
        stream = agent.run("Summarize pyproject.toml.", state=AgentState())
        async with aclosing(stream) as events:
            async for event in events:
                match event:
                    case AgentTextDeltaEvent(text=text):
                        print(text, end="", flush=True)
                    case ToolExecutionStartedEvent(tool_call=call):
                        print(f"\\n[tool] {call.name}")
                    case RunCompletedEvent(stop_reason=reason):
                        print(f"\\n[done: {reason}]")

asyncio.run(main())`;

const FEATURED_DIVE_IDS = new Set([
  "four-granularities",
  "multi-provider-normalization",
  "core-agent-loop",
  "session-replay",
  "monochrome-tui-headless-cli",
]);

const DEEP_DIVE_HOOKS: Record<string, string> = {
  "four-granularities":
    "Interactive 6-frame trace from raw TCP packets to stdout tokens, keep-alives, and dual completion signals.",
  "sse-state-machine":
    "How a trailing '\\r' split across TCP chunks breaks streaming, and the exact WHATWG rules inside SSEParser.",
  "async-generators-aclosing":
    "Why breaking out of an async for loop leaks open sockets, and how nested aclosing() unwinds them cleanly.",
  "errors-and-real-bugs":
    "Transport errors, HTTP-200 mid-stream failures, atomic rollback, and a real httpx.StreamClosed crash path.",
  "deterministic-testing":
    "Constructor-injected MockTransport, asyncio.Event gates, and 263 offline tests.",
  "multi-provider-normalization":
    "How OpenAI and Anthropic disagree on nearly every wire detail, and how pure normalizers unify them.",
  "native-tool-calling":
    "Single-source Pydantic schemas, sync thread-pool timeouts, parallel StreamAccumulator, and orphan-result traps.",
  "core-agent-loop":
    "How incomplete_turn_start rollback protects provider history on cancellation, pre-output retries, and loop audits.",
  "local-runtime-permissions":
    "Atomic same-directory writes, process-group SIGTERM/SIGKILL cleanup, and permission modes vs sandboxing.",
  "monochrome-tui-headless-cli":
    "Off-screen Rich ANSI inside prompt_toolkit without rich.live.Live, inline Future approvals, and Stage 7 audits.",
};

export function OverviewPage({ theme, onNavigate }: OverviewPageProps) {
  const [showAllDives, setShowAllDives] = useState(false);

  const visibleDives = showAllDives
    ? DEEP_DIVES
    : DEEP_DIVES.filter((d) => FEATURED_DIVE_IDS.has(d.id));

  return (
    <article className="editorial-shell prose">
      <header className="hero-block">
        <h1 className="page-title">Building an LLM agent harness from scratch</h1>
        <p className="page-lead">
          Follow a Python 3.14 coding agent from its first streamed token to a
          terminal session you can close, resume, and branch. Each chapter pairs
          the working code with the failures that shaped it.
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
            Explore deep dives
          </button>
        </div>

        <div className="spec-line mono tabular">
          <span>Python 3.14</span>
          <span className="spec-dot" aria-hidden="true">
            /
          </span>
          <span>5 isolated layers</span>
          <span className="spec-dot" aria-hidden="true">
            /
          </span>
          <span>{BUILD_CHAPTERS.length} build parts</span>
          <span className="spec-dot" aria-hidden="true">
            /
          </span>
          <span>{DEEP_DIVES.length} deep dives</span>
          <span className="spec-dot" aria-hidden="true">
            /
          </span>
          <span>{BUILD_CHAPTERS[BUILD_CHAPTERS.length - 1].testCount} offline tests</span>
        </div>
      </header>

      <CliShowcase />

      <section className="content-section">
        <h2 className="section-heading first">Why build it from first principles</h2>
        <p>
          High-level agent frameworks collapse five distinct engineering layers
          into one opaque call. The moment a multi-byte UTF-8 sequence splits
          across TCP packets, a provider returns an error payload after HTTP 200,
          a cancelled tool leaves a dangling <code>tool_call_id</code>, or a
          terminal renderer fights interactive approval prompts, the abstraction
          breaks.
        </p>
        <p>
          Building <code>harness</code> one boundary at a time keeps every layer
          visible, testable offline, and strictly decoupled: terminal UI
          libraries stay confined to Layer 5 while the core library runs cleanly
          anywhere.
        </p>

        <ArchitectureDiagram />

        <p className="section-link-row">
          <a
            href="#/architecture"
            onClick={(e) => {
              e.preventDefault();
              onNavigate("#/architecture");
            }}
          >
            Explore the modules and Stage 9 roadmap
          </a>
        </p>
      </section>

      <section className="content-section">
        <div className="section-header-row">
          <div>
            <h2 className="section-heading first">Deep dives</h2>
            <p className="section-intro">
              Focused technical monographs dissecting subtle engineering problems
              directly from the source files.
            </p>
          </div>
          <button
            type="button"
            className="text-toggle-btn"
            onClick={() => setShowAllDives((prev) => !prev)}
          >
            {showAllDives ? (
              <>
                Show curated 5
                <ChevronUp size={14} strokeWidth={1.6} aria-hidden="true" />
              </>
            ) : (
              <>
                Show all {DEEP_DIVES.length}
                <ChevronDown size={14} strokeWidth={1.6} aria-hidden="true" />
              </>
            )}
          </button>
        </div>

        <div className="editorial-list">
          {visibleDives.map((dive) => {
            const index = DEEP_DIVES.findIndex((d) => d.id === dive.id);
            return (
              <button
                key={dive.id}
                type="button"
                className="editorial-row"
                onClick={() => onNavigate(`#/deep-dives/${dive.id}`)}
              >
                <span className="editorial-index mono tabular">
                  {String(index + 1).padStart(2, "0")}
                </span>
                <div className="editorial-row-main">
                  <div className="editorial-row-title">
                    <span>{dive.title}</span>
                    <ArrowRight
                      size={14}
                      strokeWidth={1.6}
                      className="editorial-arrow"
                      aria-hidden="true"
                    />
                  </div>
                  <p className="editorial-row-desc">
                    {DEEP_DIVE_HOOKS[dive.id] ?? dive.subtitle}
                  </p>
                </div>
                <span className="editorial-row-meta mono">{dive.readingTime}</span>
              </button>
            );
          })}
        </div>
      </section>

      <section className="content-section">
        <div className="section-header-row">
          <div>
            <h2 className="section-heading first">Progressive build guide</h2>
            <p className="section-intro">
              Follow the codebase from the first raw HTTP stream to a CLI with
              persistent conversations, with verbatim stage snapshots.
            </p>
          </div>
          <button
            type="button"
            className="text-toggle-btn"
            onClick={() =>
              onNavigate(`#/guide/${BUILD_CHAPTERS[BUILD_CHAPTERS.length - 1].id}`)
            }
          >
            Latest part
            <ArrowRight size={14} strokeWidth={1.6} aria-hidden="true" />
          </button>
        </div>

        <div className="compact-index">
          {BUILD_CHAPTERS.map((chapter, idx) => (
            <button
              key={chapter.id}
              type="button"
              className="compact-row"
              onClick={() => onNavigate(`#/guide/${chapter.id}`)}
            >
              <span className="editorial-index mono tabular">
                {String(idx).padStart(2, "0")}
              </span>
              <span className="compact-row-title">{chapter.title}</span>
              <span className="compact-row-meta mono tabular">
                {chapter.testCount > 0 ? `${chapter.testCount} tests` : "baseline"}
              </span>
              <ArrowRight
                size={14}
                strokeWidth={1.6}
                className="editorial-arrow"
                aria-hidden="true"
              />
            </button>
          ))}
        </div>
      </section>

      <section className="content-section">
        <h2 className="section-heading first">How it runs today</h2>
        <p>
          Use the interactive TUI or headless CLI from your terminal, or embed
          the UI-free core library directly in Python.
        </p>

        <Tabs.Root defaultValue="cli" className="code-tabs">
          <Tabs.List className="code-tabs-list" aria-label="Usage examples">
            <Tabs.Trigger value="cli" className="code-tabs-trigger">
              CLI &amp; Headless
            </Tabs.Trigger>
            <Tabs.Trigger value="library" className="code-tabs-trigger">
              Python Library
            </Tabs.Trigger>
          </Tabs.List>

          <Tabs.Content value="cli">
            <CodeBlock
              title="terminal"
              language="bash"
              code={CLI_USAGE_SNIPPET}
              theme={theme}
              embedded
            />
          </Tabs.Content>

          <Tabs.Content value="library">
            <CodeBlock
              title="example.py"
              language="python"
              code={LIBRARY_USAGE_SNIPPET}
              theme={theme}
              embedded
            />
          </Tabs.Content>
        </Tabs.Root>
      </section>
    </article>
  );
}
