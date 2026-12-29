import { useEffect } from "react";
import { CliShowcase } from "./CliShowcase";
import * as Tabs from "@radix-ui/react-tabs";
import { DEEP_DIVES } from "../data/deepDives";
import { guideLink, lessons } from "../data/lessons";
import { ToolExplorer } from "./ToolExplorer";
import { CodeBlock } from "./CodeBlock";

const CLI_USAGE_SNIPPET = `# Install Rath globally (exposes \`rath\`, \`rath-acp\`, and \`rath-zen-proxy\`)
uv tool install rath-cli

# Launch in any project directory — sets it as the default workspace and opens TUI setup on first run
cd /path/to/your/project
rath

# Or target another workspace directly
rath /path/to/another/project

# Run one prompt headlessly with text stdout / diagnostic stderr
rath -p "Summarize pyproject.toml" --permission-mode read_only

# Resume the latest session in this workspace
rath --continue

# Stream structured JSONL AgentEvents from piped stdin (CI / scripting)
echo "List every dependency in pyproject.toml" | rath --output jsonl`;

const LIBRARY_USAGE_SNIPPET = `import asyncio
from contextlib import aclosing
from pathlib import Path
from pydantic import SecretStr
from rath_cli import (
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

const sections = [
  ["setup", "Install and run Rath"],
  ["providers", "Choose a provider"],
  ["tools", "Tool permissions"],
  ["configuration", "Configuration and logs"],
  ["skills", "Skills and extensions"],
  ["mcp", "MCP servers"],
  ["acp", "ACP editors"],
  ["limits", "Run limits"],
  ["terminal", "Terminal and sessions"],
  ["context", "Context limits"],
  ["source", "Architecture and source"],
  ["dives", "Deep dives"],
];

export function ReferencePage({ section }: { section?: string }) {
  useEffect(() => {
    if (section)
      document.getElementById(section)?.scrollIntoView({ behavior: "instant" });
  }, [section]);
  return (
    <div className="two-col">
      <aside className="sidebar">
        <div className="mobile-picker">
          <select
            className="mobile-select"
            aria-label="Jump to reference section"
            value={section || "setup"}
            onChange={(e) => {
              location.hash = "#/reference/" + e.target.value;
            }}
          >
            {sections.map(([id, label]) => (
              <option key={id} value={id}>
                {label}
              </option>
            ))}
          </select>
        </div>
        <nav aria-label="Reference sections" className="reference-nav">
          {sections.map(([id, label]) => (
            <a
              key={id}
              href={"#/reference/" + id}
              className="sidebar-btn"
              data-active={(section || "setup") === id}
            >
              {label}
            </a>
          ))}
        </nav>
      </aside>
      <article className="reading-col prose reference">
        <div className="eyebrow" id="setup">
          Reference
        </div>
        <h1 className="page-title">Install and run Rath</h1>
        <ol className="setup">
          <li>
            <div>
              <strong>Install the CLI.</strong> With Python 3.14+ and uv, run{" "}
              <code>uv tool install rath-cli</code>.
            </div>
          </li>
          <li>
            <div>
              <strong>Open a project.</strong> In the project directory, run{" "}
              <code>rath --permission-mode ask</code> to review writes and shell
              commands.
            </div>
          </li>
          <li>
            <div>
              <strong>Choose a model.</strong> Use <code>/connect</code> to add
              a provider, then <code>/model</code> to save a default. Use{" "}
              <code>/settings</code> to change preferences.
            </div>
          </li>
          <li>
            <div>
              <strong>Try a first prompt.</strong> Ask “Where do the tests live
              and how do I run them?” Live model requests may incur charges. The{" "}
              <a href="#/learn">course experiments</a> run offline.
            </div>
          </li>
        </ol>
        <Tabs.Root defaultValue="cli" className="code-tabs">
          <Tabs.List className="code-tabs-list" aria-label="Usage examples">
            <Tabs.Trigger value="cli" className="code-tabs-trigger">
              Terminal commands
            </Tabs.Trigger>
            <Tabs.Trigger value="library" className="code-tabs-trigger">
              Python library
            </Tabs.Trigger>
          </Tabs.List>

          <Tabs.Content value="cli">
            <CodeBlock
              title="terminal"
              language="bash"
              code={CLI_USAGE_SNIPPET}
              embedded
            />
          </Tabs.Content>

          <Tabs.Content value="library">
            <CodeBlock
              title="example.py"
              language="python"
              code={LIBRARY_USAGE_SNIPPET}
              embedded
            />
          </Tabs.Content>
        </Tabs.Root>
        <h2 id="providers" className="section-heading">
          Choose a provider
        </h2>
        <p>
          Set <code>PROVIDER</code> to <code>openai</code>,{" "}
          <code>anthropic</code>, <code>openrouter</code> or{" "}
          <code>opencode_zen</code>. Use the matching key in{" "}
          <code>OPENAI_API_KEY</code>, <code>ANTHROPIC_API_KEY</code>,{" "}
          <code>OPENROUTER_API_KEY</code> or <code>OPENCODE_ZEN_API_KEY</code>.
          Pick a streaming model that supports tools.
        </p>
        <p>
          For a local server, use <code>llama_cpp</code> and the model ID served
          by <code>llama-server</code>. Set <code>LLAMA_CPP_BASE_URL</code> to
          override <code>http://127.0.0.1:8000/v1</code>. Set{" "}
          <code>--context-window</code> to match the server’s configured limit.
        </p>
        <h2 id="tools" className="section-heading">
          Tool permissions
        </h2>
        <p>
          To fix our failing test, find the definition with <code>grep</code>,
          inspect it with <code>read_file</code>, then compare{" "}
          <code>edit_file</code> with <code>shell</code>. Why can one run
          unattended in the default workspace mode while the other needs
          approval?
        </p>
        <ToolExplorer />
        <p>
          File tools check workspace paths by default. A shell command can reach
          beyond those paths. In headless mode there is nobody to approve a
          call, so requests that need confirmation are denied. Use{" "}
          <code>/tools</code> to see the 11 default tools, <code>ask_user</code>{" "}
          in the terminal and <code>load_skill</code> when skills are available.
        </p>
        <h2 id="configuration" className="section-heading">
          Configuration and logs
        </h2>
        <p>
          Use <code>--config PATH</code> to select a user file or set{" "}
          <code>RATH_CONFIG</code> (defaults to{" "}
          <code>~/.config/rath/config.toml</code>). Project settings in the
          workspace root’s <code>.rath.toml</code> can tighten the user
          permission mode. Environment variables and explicit flags take
          priority. Keep API keys in shell env vars or saved via{" "}
          <code>/connect</code>. Project files cannot set provider endpoints,
          session directories or log destinations.
        </p>
        <CodeBlock
          title=".rath.toml"
          language="toml"
          code={'[permissions]\nmode = "ask"\n\n[budget]\nmax_turns = 8'}
        />
        <p>
          Use <code>--log-level INFO --log-file ~/.rath/run.jsonl</code> to
          trace events by session and run ID. Check <code>/timing</code> for
          model time, tool execution and waits. <code>/usage</code> separates
          reported token counts from estimated cost. Unlisted models may show no
          price.{" "}
          <a href="#/guide/chapter-12-config-and-observability">
            Try changing the settings →
          </a>
        </p>
        <h2 id="skills" className="section-heading">
          Skills and extensions
        </h2>
        <p>
          Save a short review checklist in <code>skills/review/SKILL.md</code>{" "}
          before starting Rath. The CLI also checks <code>.rath/skills/</code>{" "}
          and your user skills folder. Set <code>RATH_SKILLS_DIR</code> to
          replace the user directory or <code>--skills-dir PATH</code> to add
          one.
        </p>
        <CodeBlock
          title="skills/review/SKILL.md"
          language="text"
          code={
            "---\nname: review\ndescription: Check a proposed math fix.\n---\nFind the source template before editing generated files.\nCheck that add(2, 3) returns 5."
          }
        />
        <p>
          List skills with <code>/skills</code>. Activate{" "}
          <code>/skill review</code>, disable it with{" "}
          <code>/skill off review</code> or remove all active skills with{" "}
          <code>/skill clear</code>. Repeat <code>--skill NAME</code> at launch
          to activate several. A model can also request instructions on demand
          with <code>load_skill</code>.
        </p>
        <p>
          In Python, decorate a typed function with <code>@tool</code> and pass
          it to <code>agent.register_tool</code>. Use <code>HookRegistry</code>{" "}
          to observe or intercept calls. Only enable reviewed Python modules
          through <code>[extensions].enabled</code> in trusted user TOML. They
          run with your process privileges.{" "}
          <a href="#/guide/chapter-13-hooks-and-skills">
            Try the hook experiment →
          </a>
        </p>
        <h2 id="mcp" className="section-heading">
          Connect an MCP server
        </h2>
        <p>
          Replace the example path with a trusted stdio server executable in
          your user config. Rath starts it at launch, before any tool prompts.
          Project <code>.rath.toml</code> files cannot start servers.
        </p>
        <CodeBlock
          title="~/.config/rath/config.toml (Linux)"
          language="toml"
          code={
            '[mcp_servers.docs]\ncommand = "/path/to/docs-server"\ntimeout = 30.0'
          }
        />
        <p>
          Restart Rath and run <code>/mcp</code> to see startup errors and
          discovered names. If the server offers <code>search</code>, look for{" "}
          <code>mcp__docs__search</code> in <code>/tools</code>. By default,
          workspace and ask modes require approval, read-only mode denies the
          call, and headless runs deny calls that need a prompt.{" "}
          <a href="#/guide/chapter-14-mcp">Try the MCP experiment →</a>
        </p>
        <h2 id="acp" className="section-heading">
          Connect an editor over ACP
        </h2>
        <p>
          Configure an ACP client to launch <code>rath-acp</code> from your
          installed environment.
        </p>
        <CodeBlock
          title="Editor launch command"
          language="bash"
          code="rath-acp --model openai/gpt-4o --permission-mode ask"
        />
        <p>
          The process waits for JSON-RPC messages on stdin. Keep stdout clear
          for replies and use <code>--log-file</code> for diagnostics. The
          editor displays approval requests, streams tool progress and can
          cancel a prompt without closing the session.{" "}
          <a href="#/guide/chapter-15-acp">Try the ACP experiment →</a>
        </p>
        <p>
          File tools stay within the session directory by default. The ACP flag{" "}
          <code>--allow-outside-workspace</code> removes that path restriction
          for every session in the process, including writes and deletions.
        </p>
        <h2 id="limits" className="section-heading">
          Limit a run
        </h2>
        <p>
          Run limits are optional. Try{" "}
          <code>--max-turns 6 --max-tool-calls 10</code> to cap model turns and
          tool executions independently. One turn can request several tools. Use{" "}
          <code>--max-duration</code> for elapsed seconds and{" "}
          <code>--max-total-tokens</code> for cumulative usage. Set{" "}
          <code>--request-timeout</code> for a single provider request.
        </p>
        <h2 id="terminal" className="section-heading">
          Terminal and sessions
        </h2>
        <p>
          Press <kbd>Ctrl+P</kbd> to find commands. Use <kbd>Ctrl+T</kbd> or{" "}
          <code>/todos</code> for the live checklist. Select a tool with Alt+Up
          or Alt+Down. Press Ctrl+O to expand the latest tool, Ctrl+F for
          retained output or Ctrl+R for raw details. Review changes with{" "}
          <code>/diff</code>. After cancellation, <code>/retry</code> resubmits
          the request. Previous file edits remain in place.
        </p>
        <p>
          Press <kbd>Ctrl+X</kbd>, then <kbd>m</kbd> to select a model,{" "}
          <kbd>s</kbd> for settings, <kbd>k</kbd> to connect provider API keys,{" "}
          <kbd>l</kbd> to browse sessions or <kbd>y</kbd> to copy the selection
          or latest message. Use <kbd>d</kbd> after the same prefix to toggle
          the latest tool output or <kbd>D</kbd> to toggle all tool outputs.
        </p>
        <p>
          <code>/sessions</code> lists saved conversations. Use{" "}
          <code>/resume ID</code> to open one and <code>/tree</code> to find a
          fork point. Run <code>/branch ID</code> there, then use{" "}
          <code>/branches</code> and <code>/switch ID</code> to revisit an
          answer. Check plaintext exports from <code>/export</code> before
          sharing them.
        </p>
        <details>
          <summary>Follow a shipping fee fix in the terminal</summary>
          <CliShowcase />
        </details>
        <h2 id="context" className="section-heading">
          Context limits
        </h2>
        <p>
          <code>/context</code> estimates the next request. <code>/usage</code>{" "}
          tracks cumulative usage. For an 8,192-token deployment, start with{" "}
          <code>
            rath --continue --context-window 8192 --max-output-tokens 1024
          </code>{" "}
          to leave 7,168 tokens for input, including instructions and tools.
        </p>
        <p>
          The llama.cpp adapter can discover its window at startup. If the
          window is unknown, automatic compaction pauses until you supply a
          limit. The default trigger is 85% of the input budget. Set{" "}
          <code>--compact-threshold</code> and a lower{" "}
          <code>--compact-target</code> (default 0.65) to tune retention.
        </p>
        <p>
          <code>/compact</code> extracts older details locally.{" "}
          <code>/compact llm</code> sends them to the active provider and may
          incur charges.{" "}
          <a href="#/guide/chapter-11-context-compaction">
            Try the offline experiment →
          </a>
        </p>
        <h2 id="source" className="section-heading">
          Architecture and source
        </h2>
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
        <h2 id="dives" className="section-heading">
          Deep dives
        </h2>
        {DEEP_DIVES.map((d) => (
          <a className="ref-link" key={d.id} href={"#/deep-dives/" + d.id}>
            {d.title}
          </a>
        ))}
      </article>
    </div>
  );
}
