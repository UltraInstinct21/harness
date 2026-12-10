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
        A complete inventory of every module in the repository today, the boundary
        between public API and internal wire helpers, and how the Stage 2 streaming
        foundation connects into Stage 3 and beyond.
      </p>

      <ArchitectureDiagram />

      <h2 className="section-heading">Module inventory</h2>
      <p>
        Every file under <code>src/harness/</code> and <code>tests/</code> has one
        narrow responsibility. Notice that <code>pydantic&gt;=2.14.4</code> is already
        declared in <code>pyproject.toml</code> but remains unused until Stage 3
        populates <code>src/harness/types.py</code>.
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
                        : mod.visibility === "Scaffold"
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
                Modern typing ergonomics (<code>typing.Self</code>, native unions),
                fast reproducible lockfiles (<code>uv.lock</code>), and clean{" "}
                <code>src/</code> layout.
              </td>
            </tr>
            <tr>
              <td style={{ fontWeight: 500 }}>HTTP &amp; Streaming</td>
              <td className="mono">httpx&gt;=0.29.0</td>
              <td>
                Native async connection pooling, incremental UTF-8 decoding via{" "}
                <code>aiter_text()</code>, and first-class{" "}
                <code>httpx.MockTransport</code> injection for tests.
              </td>
            </tr>
            <tr>
              <td style={{ fontWeight: 500 }}>Schemas (Stage 3)</td>
              <td className="mono">pydantic&gt;=2.14.4</td>
              <td>
                Installed upfront to validate normalized messages, provider payloads,
                usage objects, and tool-call JSON schemas in Stage 3+.
              </td>
            </tr>
            <tr>
              <td style={{ fontWeight: 500 }}>Quality &amp; Tests</td>
              <td className="mono">pytest, pytest-asyncio, ruff</td>
              <td>
                <code>asyncio_mode = "auto"</code> with function-scoped event loops
                and <code>line-length = 88</code> formatting.
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <h2 className="section-heading">Roadmap bridge: Stage 0 through Stage 4+</h2>
      <p>
        Stage 2 intentionally stopped before provider abstractions so the async
        streaming primitives could be hardened and tested in isolation. In the current
        working tree, empty <code>src/harness/types.py</code> and{" "}
        <code>src/harness/provider/</code> mark the start of Stage 3.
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
                        : item.status === "Scaffolded"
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
        Want to inspect the exact bugs and edge cases slated for Stage 3 cleanup? Read{" "}
        <a
          href="#/deep-dives/errors-and-real-bugs"
          onClick={(e) => {
            e.preventDefault();
            onNavigate("#/deep-dives/errors-and-real-bugs");
          }}
        >
          Deep Dive 4: Error taxonomy, atomic state, and real bugs found in Stage 2
        </a>
        .
      </p>
    </article>
  );
}
