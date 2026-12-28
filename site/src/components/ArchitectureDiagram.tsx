import { ArrowDown, ArrowUpDown } from "lucide-react";

export function ArchitectureDiagram() {
  return (
    <figure
      className="arch-diagram"
      aria-label="Five-layer architecture of harness from CLI package down to shared WHATWG SSE wire framing"
    >
      <div className="arch-stack">
        {/* Layer 5 */}
        <div className="arch-layer">
          <div className="arch-layer-head">
            <span className="arch-layer-num mono">L5</span>
            <span className="arch-layer-name">CLI Package &amp; Monochrome TUI</span>
            <span className="arch-layer-path mono">src/harness/cli/</span>
          </div>
          <p className="arch-layer-desc">
            Both interfaces resolve configuration before startup and share a recorder in{" "}
            <code>cli/sessions.py</code>. It writes agent events as typed records
            through <code>harness.session</code> and restores the selected branch
            as <code>AgentState</code> before the next run.
          </p>
        </div>

        <div className="arch-connector mono" aria-hidden="true">
          <ArrowUpDown size={13} strokeWidth={1.6} />
          <span>agent.run(prompt, state)</span>
          <span className="arch-sep">/</span>
          <span className="arch-accent-blue">AsyncIterator[AgentEvent]</span>
        </div>

        {/* Layer 4 */}
        <div className="arch-layer arch-layer-core">
          <div className="arch-layer-head">
            <span className="arch-layer-num mono">L4</span>
            <span className="arch-layer-name">Core Agent Loop</span>
            <span className="arch-layer-path mono">src/harness/agent/</span>
          </div>
          <p className="arch-layer-desc">
            Before each turn, <code>ContextBuilder</code> reserves space for the
            reply and compacts older history when needed. Hooks can inspect model requests and tool calls. The registry checks permissions after any tool rewrite.
          </p>
        </div>

        <div className="arch-connector mono" aria-hidden="true">
          <ArrowDown size={13} strokeWidth={1.6} />
          <span>ModelRequest(tools=...)</span>
          <span className="arch-sep">/</span>
          <span className="arch-accent-blue">authorize() -&gt; execute()</span>
        </div>

        {/* Layer 3 */}
        <div className="arch-split">
          <div className="arch-layer">
            <div className="arch-layer-head">
              <span className="arch-layer-num mono">L3a</span>
              <span className="arch-layer-name">Contracts &amp; Types</span>
            </div>
            <div className="arch-layer-subpath mono">
              types.py, provider/base.py, provider/registry.py
            </div>
            <p className="arch-layer-desc">
              Pydantic v2 <code>Message</code>, <code>ToolSpec</code>, 8-variant{" "}
              <code>StreamEvent</code>, structural <code>ModelProvider</code>{" "}
              Protocol, and 8 error classes.
            </p>
          </div>

          <div className="arch-layer">
            <div className="arch-layer-head">
              <span className="arch-layer-num mono">L3b</span>
              <span className="arch-layer-name">Tools, Permissions &amp; Runtime</span>
            </div>
            <div className="arch-layer-subpath mono">
              tools/, permissions.py, runtime/local.py, mcp/
            </div>
            <p className="arch-layer-desc">
              <code>PermissionPolicy</code> checks each tool call. File search,
              edits and shell commands use the local runtime. Web requests,
              checklists and user questions have separate handlers. MCP tools use the same registry and call server processes over stdio.
            </p>
          </div>
        </div>

        <div className="arch-connector mono" aria-hidden="true">
          <ArrowUpDown size={13} strokeWidth={1.6} />
          <span>ModelProvider -&gt; StreamEvent[] -&gt; StreamAccumulator</span>
        </div>

        {/* Layer 2 */}
        <div className="arch-split">
          <div className="arch-layer">
            <div className="arch-layer-head">
              <span className="arch-layer-num mono">L2a</span>
              <span className="arch-layer-name">Chat Completions</span>
            </div>
            <div className="arch-layer-subpath mono">OpenAI, OpenRouter, llama.cpp, OpenCode Zen</div>
            <p className="arch-layer-desc">
              <code>POST /chat/completions</code>, <code>function.parameters</code>,{" "}
              <code>tool_calls</code> -&gt; <code>tool_use</code> normalization,
              and <code>[DONE]</code> sentinel handling.
            </p>
          </div>

          <div className="arch-layer">
            <div className="arch-layer-head">
              <span className="arch-layer-num mono">L2b</span>
              <span className="arch-layer-name">Anthropic Messages</span>
            </div>
            <div className="arch-layer-subpath mono">provider/anthropic.py</div>
            <p className="arch-layer-desc">
              <code>POST /v1/messages</code>, <code>input_schema</code>, merged{" "}
              <code>tool_result</code> user turns, typed SSE events, and split
              token usage.
            </p>
          </div>
        </div>

        <div className="arch-connector mono" aria-hidden="true">
          <ArrowDown size={13} strokeWidth={1.6} />
          <span className="arch-accent-green">
            both reuse iter_sse_events(response.aiter_text())
          </span>
        </div>

        {/* Layer 1 */}
        <div className="arch-layer">
          <div className="arch-layer-head">
            <span className="arch-layer-num mono">L1</span>
            <span className="arch-layer-name">Shared WHATWG SSE Wire Framing</span>
            <span className="arch-layer-path mono">src/harness/sse.py</span>
          </div>
          <p className="arch-layer-desc">
            Pooled <code>httpx.AsyncClient</code> streaming into stateful{" "}
            <code>SSEParser</code> (LF / CRLF / CR, trailing <code>\r</code>{" "}
            hold-back, EOF flush). Zero JSON or vendor knowledge.
          </p>
        </div>
      </div>

      <figcaption className="diagram-caption">
        Five-layer architecture after Stage 12. Terminal UI dependencies (Typer,
        Rich, Prompt Toolkit) stay strictly inside Layer 5, verified by an
        automated import-boundary test.
      </figcaption>
    </figure>
  );
}
