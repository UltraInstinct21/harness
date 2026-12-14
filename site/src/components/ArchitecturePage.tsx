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
        A complete inventory of every module in the repository after Stage 7, the
        strict boundary isolating terminal UI libraries inside{" "}
        <code>src/harness/cli/</code>, and how the coding agent prepares for Stage
        8's append-only JSONL session persistence.
      </p>

      <ArchitectureDiagram />

      <h2 className="section-heading">Module inventory</h2>
      <p>
        Every file under <code>src/harness/</code> and <code>tests/</code> owns one
        narrow responsibility. Stage 7 replaces the single{" "}
        <code>src/harness/cli.py</code> file with the 6-module{" "}
        <code>src/harness/cli/</code> package while leaving all 73 UI-free core
        library exports intact.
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
              <td style={{ fontWeight: 500 }}>Schemas, Events &amp; Tools</td>
              <td className="mono">pydantic&gt;=2.14.4</td>
              <td>
                Powers <code>FrozenModel</code>, O(1) discriminated unions for{" "}
                <code>ContentBlock</code>, <code>StreamEvent</code>, and{" "}
                <code>AgentEvent</code>, <code>extra="forbid"</code> built-in tool
                args, and JSONL event serialization in headless mode.
              </td>
            </tr>
            <tr>
              <td style={{ fontWeight: 500 }}>HTTP &amp; Local OS Execution</td>
              <td className="mono">httpx&gt;=0.29.0, asyncio subprocesses</td>
              <td>
                Pooled async HTTP streaming with <code>httpx.MockTransport</code>{" "}
                for tests, paired with <code>asyncio.to_thread</code> atomic file
                I/O and <code>start_new_session=True</code> process-group control.
              </td>
            </tr>
            <tr>
              <td style={{ fontWeight: 500 }}>CLI &amp; TUI (cli/ only)</td>
              <td className="mono">typer, rich, prompt-toolkit</td>
              <td>
                Strictly confined to <code>src/harness/cli/</code> (enforced by
                pytest): Typer flags, off-screen monochrome Rich Markdown/diff ANSI
                rendering, and a full-screen pinned-bar Prompt Toolkit application.
              </td>
            </tr>
            <tr>
              <td style={{ fontWeight: 500 }}>Quality &amp; Tests</td>
              <td className="mono">pytest, pytest-asyncio, ruff</td>
              <td>
                247 offline tests across 15 suites (1.38s runtime) with{" "}
                <code>asyncio_mode = "auto"</code>, temporary workspaces, and{" "}
                <code>line-length = 88</code> formatting.
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <h2 className="section-heading">Roadmap bridge: Stage 0 through Stage 9+</h2>
      <p>
        With Stage 7 complete, <code>harness</code> ships both an interactive
        monochrome terminal UI and a scriptable headless CLI over a completely
        UI-free core library. Stage 8 adds durable session storage.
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
        Want to inspect how Rich ANSI composes inside <code>prompt_toolkit</code>{" "}
        without <code>rich.live.Live</code>, how inline <code>asyncio.Future</code>{" "}
        approvals work, and the Stage 7 audit findings? Read{" "}
        <a
          href="#/deep-dives/monochrome-tui-headless-cli"
          onClick={(e) => {
            e.preventDefault();
            onNavigate("#/deep-dives/monochrome-tui-headless-cli");
          }}
        >
          Deep Dive 10: Building a monochrome TUI and headless CLI without polluting the core
        </a>
        .
      </p>
    </article>
  );
}
