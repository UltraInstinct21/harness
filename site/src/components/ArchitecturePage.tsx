import { MODULES, ROADMAP_BRIDGE } from "../data/architecture";
import { ArchitectureDiagram } from "./ArchitectureDiagram";

interface ArchitecturePageProps {
  onNavigate: (hash: string) => void;
}

export function ArchitecturePage({ onNavigate }: ArchitecturePageProps) {
  return (
    <article className="editorial-shell prose">
      <header className="article-header">
        <h1 className="page-title">Architecture and roadmap</h1>
        <p className="page-lead">
          Follow a prompt through the five layers. Trace the settings that govern a run, the requests it sends and the events it records.
        </p>
      </header>

      <ArchitectureDiagram />

      <section className="content-section">
        <h2 className="section-heading first">Module inventory</h2>
        <p>
          The CLI decides when to record a run. The storage API lives in{" "}
          <code>rath_cli.session</code>, so Python callers can use the same store
          or keep <code>Agent.run</code> entirely in memory.
        </p>

        <div className="module-directory">
          {MODULES.map((mod) => (
            <div key={mod.path} className="module-entry">
              <div className="module-entry-head">
                <div className="module-entry-id">
                  <span className="module-path mono">{mod.path}</span>
                  <span className="module-layer">{mod.layer}</span>
                </div>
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
              </div>

              <ul className="module-resp-list">
                {mod.responsibilities.map((r, i) => (
                  <li key={i}>{r}</li>
                ))}
              </ul>

              <div className="module-exports mono">
                <span className="module-exports-label">Symbols:</span>{" "}
                {mod.exports.join(", ")}
              </div>
            </div>
          ))}
        </div>
      </section>

      <section className="content-section">
        <h2 className="section-heading first">Runtime and tooling stack</h2>
        <div className="table-wrap">
          <table className="data-table stack-table">
            <thead>
              <tr>
                <th>Category</th>
                <th>Choice</th>
                <th>Rationale</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td className="cell-primary">Runtime &amp; Packaging</td>
                <td className="mono">Python 3.14, uv</td>
                <td>
                  Modern typing ergonomics (<code>typing.Self</code>, structural{" "}
                  <code>match</code>, native unions), deterministic lockfiles (
                  <code>uv.lock</code>), and a clean <code>src/</code> layout.
                </td>
              </tr>
              <tr>
                <td className="cell-primary">Schemas &amp; Events</td>
                <td className="mono">pydantic&gt;=2.14.4</td>
                <td>
                  Powers <code>FrozenModel</code>, O(1) discriminated unions for{" "}
                  <code>ContentBlock</code>, <code>StreamEvent</code>, and{" "}
                  <code>AgentEvent</code>, strict tool args, and JSONL
                  serialization.
                </td>
              </tr>
              <tr>
                <td className="cell-primary">HTTP &amp; Local OS</td>
                <td className="mono">httpx, asyncio</td>
                <td>
                  Pooled async HTTP streaming with{" "}
                  <code>httpx.MockTransport</code> for tests, paired with{" "}
                  <code>asyncio.to_thread</code> atomic file I/O and{" "}
                  <code>start_new_session=True</code> process-group control.
                </td>
              </tr>
              <tr>
                <td className="cell-primary">CLI &amp; TUI (cli/ only)</td>
                <td className="mono">typer, rich, prompt-toolkit</td>
                <td>
                  Confined strictly to <code>src/rath_cli/cli/</code> (enforced
                  by pytest): Typer flags, off-screen monochrome Rich ANSI
                  rendering, and a full-screen pinned-bar Prompt Toolkit app.
                </td>
              </tr>
              <tr>
                <td className="cell-primary">Quality &amp; Tests</td>
                <td className="mono">pytest, ruff, ty</td>
                <td>
                  408 tests organized into <code>tests/unit/</code>,{" "}
                  <code>tests/integration/</code>, and <code>tests/e2e/</code>{" "}
                  with <code>asyncio_mode = "auto"</code> and CI build checks.
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section className="content-section">
        <h2 className="section-heading first">Roadmap: Stage 0 to Stage 15</h2>
        <p>
          Stage 12 connects Rath to external tools through MCP, Stage 13
          exposes Rath to editors over ACP, Stage 14 optimizes tool batching
          and tests, and Stage 15 packages <code>rath-cli</code> for release.
        </p>

        <div className="table-wrap">
          <table className="data-table roadmap-table">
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
                  <td className="mono cell-primary cell-nowrap">{item.stage}</td>
                  <td className="cell-nowrap">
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
                    <div className="roadmap-title">{item.title}</div>
                    <div className="roadmap-summary">{item.summary}</div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <p className="section-link-row">
          <a
            href="#/deep-dives/acp-sessions"
            onClick={(e) => {
              e.preventDefault();
              onNavigate("#/deep-dives/acp-sessions");
            }}
          >
            Read Deep Dive 16 on ACP cancellation and replay
          </a>
        </p>
      </section>
    </article>
  );
}
