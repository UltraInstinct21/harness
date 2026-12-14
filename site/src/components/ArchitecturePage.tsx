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
          Every module in the repository after Stage 7, the strict boundary
          isolating terminal UI libraries inside <code>src/harness/cli/</code>,
          and what comes next in Stage 8.
        </p>
      </header>

      <ArchitectureDiagram />

      <section className="content-section">
        <h2 className="section-heading first">Module inventory</h2>
        <p>
          Each file under <code>src/harness/</code> and <code>tests/</code> owns
          one narrow responsibility. Stage 7 replaces the single{" "}
          <code>src/harness/cli.py</code> file with the 6-module{" "}
          <code>src/harness/cli/</code> package while leaving all 73 UI-free
          core exports untouched.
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
                  Confined strictly to <code>src/harness/cli/</code> (enforced
                  by pytest): Typer flags, off-screen monochrome Rich ANSI
                  rendering, and a full-screen pinned-bar Prompt Toolkit app.
                </td>
              </tr>
              <tr>
                <td className="cell-primary">Quality &amp; Tests</td>
                <td className="mono">pytest, ruff</td>
                <td>
                  247 offline tests across 15 suites (1.38s runtime) with{" "}
                  <code>asyncio_mode = "auto"</code>, temporary workspaces, and{" "}
                  <code>line-length = 88</code> formatting.
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section className="content-section">
        <h2 className="section-heading first">Roadmap: Stage 0 to Stage 9+</h2>
        <p>
          With Stage 7 complete, <code>harness</code> ships both an interactive
          monochrome terminal UI and a scriptable headless CLI over a UI-free
          core library. Stage 8 adds durable session storage.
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
            href="#/deep-dives/monochrome-tui-headless-cli"
            onClick={(e) => {
              e.preventDefault();
              onNavigate("#/deep-dives/monochrome-tui-headless-cli");
            }}
          >
            Read Deep Dive 10: Building a monochrome TUI and headless CLI
            without polluting the core
          </a>
        </p>
      </section>
    </article>
  );
}
