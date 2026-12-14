import { ArrowRight, ExternalLink } from "lucide-react";
import { DEEP_DIVES } from "../data/deepDives";
import { BUILD_CHAPTERS, REPO_URL } from "../data/stages";
import { ArchitectureDiagram } from "./ArchitectureDiagram";
import { CodeBlock } from "./CodeBlock";

interface OverviewPageProps {
  theme: "light" | "dark";
  onNavigate: (hash: string) => void;
}

const CLI_USAGE_SNIPPET = `# Launch the pinned-bar monochrome TUI
uv run harness --model anthropic/claude-sonnet-4-20250514 --workspace .

# Run one prompt headlessly with text stdout / diagnostic stderr
uv run harness -p "Summarize pyproject.toml" --permission-mode read_only

# Stream structured JSONL AgentEvents from piped stdin (CI / scripting)
echo "List every dependency in pyproject.toml" | uv run harness --output jsonl`;

const LIBRARY_USAGE_SNIPPET = `import asyncio
from contextlib import aclosing
from pathlib import Path
from pydantic import SecretStr
from harness import (
    Agent,
    AgentConfig,
    AgentState,
    AgentTextDeltaEvent,
    LocalRuntime,
    PermissionPolicy,
    ProviderConfig,
    RunCompletedEvent,
    ToolExecutionStartedEvent,
    ToolRegistry,
    create_default_registry,
    register_builtin_tools,
)

async def main() -> None:
    runtime = LocalRuntime(Path.cwd())
    tools = register_builtin_tools(ToolRegistry(), runtime)
    policy = PermissionPolicy(mode="workspace")

    provider = create_default_registry().create(
        ProviderConfig(provider="anthropic", api_key=SecretStr("..."))
    )
    agent = Agent(
        provider=provider,
        config=AgentConfig(model="claude-sonnet-4-20250514"),
        tools=tools,
        permission_policy=policy,
    )
    state = AgentState()

    async with provider:
        async with aclosing(agent.run("Read pyproject.toml and summarize dependencies.", state=state)) as events:
            async for event in events:
                match event:
                    case AgentTextDeltaEvent(text=text):
                        print(text, end="", flush=True)
                    case ToolExecutionStartedEvent(tool_call=call):
                        print(f"\\n[tool] {call.name}({call.arguments})")
                    case RunCompletedEvent(stop_reason=reason):
                        print(f"\\n[done: {reason}]")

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
    "How constructor-injected httpx.MockTransport, asyncio.Event gates, contract tests, and temporary workspaces verify 247 scenarios in 1.38s with zero live API calls.",
  "multi-provider-normalization":
    "Why ModelProvider.stream() must omit async in a Protocol, how OpenAI and Anthropic disagree on almost every wire detail, and how pure normalizers unify them.",
  "native-tool-calling":
    "Single-source Pydantic schemas, sync thread-pool timeouts, parallel StreamAccumulator assembly, and an honest audit of a Stage 4 HTTP-400 orphan-result trap.",
  "core-agent-loop":
    "How incomplete_turn_start rollback protects OpenAI and Anthropic history on cancellation, why retries only fire before the first token, and five Stage 5 loop bugs caught in audit.",
  "local-runtime-permissions":
    "Atomic same-directory file writes, process-group SIGTERM/SIGKILL cleanup, permission modes vs real sandboxing, and six Stage 6 bugs and security gaps caught in audit.",
  "monochrome-tui-headless-cli":
    "Why Rich's built-in 'bw' theme breaks dark mode, how off-screen Rich ANSI composes inside prompt_toolkit without rich.live.Live, inline Future approvals, and Stage 7 edge cases.",
};

export function OverviewPage({ theme, onNavigate }: OverviewPageProps) {
  return (
    <article className="prose">
      <h1 className="page-title">Building an LLM agent harness from scratch</h1>
      <p className="page-lead">
        Most agent libraries hide the most interesting engineering behind a single
        method call. <code>harness</code> strips that abstraction away: built in
        Python 3.14 directly over raw HTTP, async generators, Pydantic v2 unions,
        wire protocols, typed tool execution, an event-driven agent loop, a
        workspace-confined local runtime, and a monochrome TUI + headless CLI,
        documenting every design decision and failure mode along the way.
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
        upstream provider emits an error JSON payload after returning HTTP 200, a
        cancelled tool leaves a dangling <code>tool_call_id</code>, or a streaming
        terminal renderer collides with interactive approval prompts.
      </p>
      <p>
        This project builds the harness layer by layer so every boundary is visible,
        testable, and understood. Through Stage 7, <code>harness</code> pairs a
        UI-free core library (WHATWG SSE parser, OpenAI/OpenRouter and Anthropic
        adapters, Pydantic-backed tools, event-driven <code>Agent</code> loop,{" "}
        <code>LocalRuntime</code>, and <code>PermissionPolicy</code>) with a
        pinned-bar monochrome TUI, slash commands, headless <code>text</code> /{" "}
        <code>jsonl</code> automation, and 247 offline tests.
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
        walks sequentially from the first raw streaming request to a monochrome TUI
        and headless coding CLI, with the exact code from each stage readable side
        by side.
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

      <h2 className="section-heading">CLI and library surface today</h2>
      <p>
        Run <code>harness</code> interactively in a pinned-bar monochrome TUI or
        headlessly via <code>-p</code> and piped stdin, or embed the UI-free Python
        library directly in your own application.
      </p>

      <CodeBlock
        title="Interactive TUI and headless CLI invocations (Stage 7)"
        language="bash"
        code={CLI_USAGE_SNIPPET}
        theme={theme}
      />

      <CodeBlock
        title="Embedding the UI-free Python library directly"
        language="python"
        code={LIBRARY_USAGE_SNIPPET}
        theme={theme}
      />

      <p>
        Curious how all 5 layers stay strictly separated and what comes next in
        Stage 8 (append-only JSONL session persistence, resuming sessions, and
        conversation branching)? Continue to{" "}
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
