import * as Tabs from "@radix-ui/react-tabs";
import { DEEP_DIVES } from "../data/deepDives";
import { guideLink, lessons } from "../data/lessons";
import { CodeBlock } from "./CodeBlock";

const CLI_USAGE_SNIPPET = `# Launch with MODEL_ID and the provider key from .env
uv run harness --workspace .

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

export function ReferencePage({ theme }: { theme: "light" | "dark" }) {
  return (
    <article className="editorial-shell prose reference">
      <div className="eyebrow">Reference</div>
      <h1 className="page-title">Run and inspect Harness</h1>
      <p>
        From the repository root, use uv with Python 3.14. Set MODEL_ID and the
        matching provider key in your local .env file. Live model requests may
        incur charges. Use a disposable workspace for edits.
      </p>
      <p>
        To try the test suite offline, run <code>uv run pytest -q</code>. The
        browser lessons need no installation.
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
      <h2 className="section-heading">Session commands</h2>
      <p>
        <code>/sessions</code> lists saved conversations. Use{" "}
        <code>/resume ID</code> to open one and <code>/tree</code> to find a
        fork point. Run <code>/branch ID</code> there, then use{" "}
        <code>/branches</code> and <code>/switch ID</code> to revisit an answer.
        Check plaintext exports from <code>/export</code> before sharing them.
      </p>
      <h2 className="section-heading">Context limits</h2>
      <p>
        <code>/context</code> estimates the next request. <code>/usage</code>{" "}
        tracks cumulative usage. For an 8,192-token deployment, start with{" "}
        <code>uv run harness --continue --context-window 8192 --max-output-tokens 1024</code>{" "}
        to leave 7,168 tokens for input, including instructions and tools.
      </p>
      <p>
        <code>/compact</code> extracts older details locally. <code>/compact llm</code>{" "}
        sends them to the active provider and may incur charges.{" "}
        <a href="#/guide/chapter-11-context-compaction">Try the offline experiment →</a>
      </p>
      <h2 className="section-heading">Architecture and source</h2>
      <p>
        <a href="#/architecture">
          Explore the module directory, test inventory and roadmap →
        </a>
      </p>
      <details>
        <summary>Browse historical source by lesson</summary>
        {lessons.map((l, i) => (
          <a className="ref-link" key={l.id} href={guideLink(i) + "/source"}>
            {l.title}
          </a>
        ))}
      </details>
      <h2 className="section-heading">Deep dives</h2>
      {DEEP_DIVES.map((d) => (
        <a className="ref-link" key={d.id} href={"#/deep-dives/" + d.id}>
          {d.title}
        </a>
      ))}
    </article>
  );
}
