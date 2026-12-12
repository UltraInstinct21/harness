import { MODULES, ROADMAP_BRIDGE } from "../data/architecture";
import { ArchitectureDiagram } from "./ArchitectureDiagram";

interface ArchitecturePageProps {
  onNavigate: (hash: string) => void;
}

export function ArchitecturePage({ onNavigate }: ArchitecturePageProps) {
  return (
    <article className="prose">
      <h1 className="page-title">Architecture and evolution roadmap</h1>
      <p className="page-lead">
        A complete inventory of every module in the repository after Stage 4, the
        boundary between public APIs and internal wire helpers, and how the
        multi-provider streaming and tool-calling layers converge into Stage 5's
        core agent loop.
      </p>

      <ArchitectureDiagram />

      <h2 className="section-heading">Module inventory</h2>
      <p>
        Every file under <code>src/harness/</code> and <code>tests/</code> owns one
        narrow responsibility. Stage 4 adds <code>src/harness/tools/</code>{" "}
        (<code>Tool</code>, <code>ToolRegistry</code>, <code>StreamAccumulator</code>)
        and extends <code>types.py</code> and both provider adapters with{" "}
        <code>ToolSpec</code> serialization while keeping <code>sse.py</code>{" "}
        unchanged.
      </p>

      <div className="table-wrap">
        <table className="data-table">
          <thead>
            <tr>
              <th>Module</th>
              <th>Layer</th>
              <th>Visibility</th>
              <th>Responsibilities</th>
              <th>Symbols</th>
            </tr>
          </thead>
          <tbody>
            {MODULES.map((mod) => (
              <tr key={mod.path}>
                <td className="mono" style={{ whiteSpace: "nowrap", fontWeight: 500 }}>
                  {mod.path}
                </td>
                <td style={{ whiteSpace: "nowrap" }}>{mod.layer}</td>
                <td style={{ whiteSpace: "nowrap" }}>
                  <span
                    className={`badge ${
                      mod.visibility === "Public API"
                        ? "added"
                        : mod.visibility === "Legacy Track"
                          ? "scaffold"
                          : ""
                    }`}
                  >
                    {mod.visibility}
                  </span>
                </td>
                <td>
                  <ul style={{ margin: 0, paddingLeft: "16px" }}>
                    {mod.responsibilities.map((r, i) => (
                      <li key={i} style={{ marginBottom: "4px" }}>
                        {r}
                      </li>
                    ))}
                  </ul>
                </td>
                <td className="mono" style={{ fontSize: "0.78rem" }}>
                  {mod.exports.join(", ")}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <h2 className="section-heading">Runtime and tooling stack</h2>
      <div className="table-wrap">
        <table className="data-table">
          <thead>
            <tr>
              <th>Category</th>
              <th>Choice</th>
              <th>Why it was chosen</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td style={{ fontWeight: 500 }}>Runtime &amp; Packaging</td>
              <td className="mono">Python 3.14, uv, uv_build</td>
              <td>
                Modern typing ergonomics (<code>typing.Self</code>, structural{" "}
                <code>match</code>, native unions), fast lockfiles (
                <code>uv.lock</code>), and clean <code>src/</code> layout.
              </td>
            </tr>
            <tr>
              <td style={{ fontWeight: 500 }}>Schemas &amp; Tool Validation</td>
              <td className="mono">pydantic&gt;=2.14.4</td>
              <td>
                Powers <code>FrozenModel</code>, O(1) discriminated unions for{" "}
                <code>ContentBlock</code> and <code>StreamEvent</code>,{" "}
                <code>AliasChoices</code> on <code>Usage</code>,{" "}
                <code>SecretStr</code> API key masking, and single-source JSON
                Schema generation + runtime argument validation on <code>Tool</code>.
              </td>
            </tr>
            <tr>
              <td style={{ fontWeight: 500 }}>HTTP &amp; Streaming</td>
              <td className="mono">httpx&gt;=0.29.0</td>
              <td>
                Native async connection pooling, incremental UTF-8 decoding via{" "}
                <code>aiter_text()</code>, and constructor-injected{" "}
                <code>httpx.MockTransport</code> for offline adapter, tool, and
                contract tests.
              </td>
            </tr>
            <tr>
              <td style={{ fontWeight: 500 }}>Quality &amp; Tests</td>
              <td className="mono">pytest, pytest-asyncio, ruff</td>
              <td>
                210 offline tests running in 0.61s with{" "}
                <code>asyncio_mode = "auto"</code>, function-scoped event loops, and{" "}
                <code>line-length = 88</code> formatting.
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <h2 className="section-heading">Roadmap bridge: Stage 0 through Stage 6+</h2>
      <p>
        With Stage 4 complete, all building blocks of an agent turn exist as
        independent, tested components: <code>ModelProvider</code> streams events,{" "}
        <code>StreamAccumulator</code> turns them into an assistant{" "}
        <code>Message</code> plus <code>ToolCallBlock</code>s, and{" "}
        <code>ToolRegistry</code> executes calls into <code>ToolResultBlock</code>s.
        Stage 5 connects them in a loop.
      </p>

      <div className="table-wrap">
        <table className="data-table">
          <thead>
            <tr>
              <th>Stage</th>
              <th>Status</th>
              <th>Scope</th>
            </tr>
          </thead>
          <tbody>
            {ROADMAP_BRIDGE.map((item) => (
              <tr key={item.stage}>
                <td className="mono" style={{ whiteSpace: "nowrap", fontWeight: 600 }}>
                  {item.stage}
                </td>
                <td style={{ whiteSpace: "nowrap" }}>
                  <span
                    className={`badge ${
                      item.status === "Completed"
                        ? "added"
                        : item.status === "Next"
                          ? "scaffold"
                          : ""
                    }`}
                  >
                    {item.status}
                  </span>
                </td>
                <td>
                  <div style={{ fontWeight: 600, color: "var(--ink)" }}>
                    {item.title}
                  </div>
                  <div style={{ marginTop: "3px" }}>{item.summary}</div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <p>
        Want to inspect how Pydantic schemas, sync thread-pool timeouts, parallel
        stream accumulation, and the Stage 4 bug audit work in detail? Read{" "}
        <a
          href="#/deep-dives/native-tool-calling"
          onClick={(e) => {
            e.preventDefault();
            onNavigate("#/deep-dives/native-tool-calling");
          }}
        >
          Deep Dive 7: Native tool calling, safe execution, and stream accumulation
        </a>
        .
      </p>
    </article>
  );
}
