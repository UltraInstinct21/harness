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
        A complete inventory of every module in the repository after Stage 5, the
        boundary between public APIs and internal wire helpers, and how the core
        agent loop connects into Stage 6's local execution runtime and built-in
        coding tools.
      </p>

      <ArchitectureDiagram />

      <h2 className="section-heading">Module inventory</h2>
      <p>
        Every file under <code>src/harness/</code> and <code>tests/</code> owns one
        narrow responsibility. Stage 5 adds <code>src/harness/agent/</code>{" "}
        (<code>Agent</code>, <code>AgentState</code>, <code>ExecutionBudget</code>,
        and 10 <code>AgentEvent</code> models) and migrates{" "}
        <code>src/harness/cli.py</code> to consume <code>AgentEvent</code>s directly.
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
              <td style={{ fontWeight: 500 }}>Schemas, Events &amp; Budgets</td>
              <td className="mono">pydantic&gt;=2.14.4</td>
              <td>
                Powers <code>FrozenModel</code>, O(1) discriminated unions for{" "}
                <code>ContentBlock</code>, <code>StreamEvent</code>, and{" "}
                <code>AgentEvent</code>, <code>AliasChoices</code> on{" "}
                <code>Usage</code>, <code>ExecutionBudget</code> validation, and{" "}
                <code>Tool</code> JSON Schema generation.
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
                218 offline tests across 11 suites with{" "}
                <code>asyncio_mode = "auto"</code>, function-scoped event loops, and{" "}
                <code>line-length = 88</code> formatting.
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <h2 className="section-heading">Roadmap bridge: Stage 0 through Stage 7+</h2>
      <p>
        With Stage 5 complete, <code>harness</code> has a full end-to-end autonomous
        agent loop backed by multi-provider streaming and typed tool execution.
        Stage 6 equips the agent with a workspace-confined local runtime and
        real coding tools.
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
        Want to inspect how execution budgets, pre-output retries,{" "}
        <code>incomplete_turn_start</code> rollback, and the Stage 5 bug audit work
        in detail? Read{" "}
        <a
          href="#/deep-dives/core-agent-loop"
          onClick={(e) => {
            e.preventDefault();
            onNavigate("#/deep-dives/core-agent-loop");
          }}
        >
          Deep Dive 8: Inside the core agent loop: budgets, safe retries, and rollback invariants
        </a>
        .
      </p>
    </article>
  );
}
