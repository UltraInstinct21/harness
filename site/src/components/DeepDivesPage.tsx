import { AlertTriangle, BookOpen, ShieldCheck } from "lucide-react";
import { DEEP_DIVES } from "../data/deepDives";
import { CodeBlock } from "./CodeBlock";
import { PipelineExplorer } from "./PipelineExplorer";

interface DeepDivesPageProps {
  selectedId: string;
  theme: "light" | "dark";
  onSelectChapter: (id: string) => void;
}

export function DeepDivesPage({
  selectedId,
  theme,
  onSelectChapter,
}: DeepDivesPageProps) {
  const index = Math.max(
    0,
    DEEP_DIVES.findIndex((c) => c.id === selectedId)
  );
  const chapter = DEEP_DIVES[index];
  const prevChapter = index > 0 ? DEEP_DIVES[index - 1] : null;
  const nextChapter =
    index < DEEP_DIVES.length - 1 ? DEEP_DIVES[index + 1] : null;

  return (
    <div className="two-col">
      <aside className="sidebar" aria-label="Deep dive chapters">
        <p className="sidebar-heading">Deep dive monographs</p>
        <ul className="sidebar-list">
          {DEEP_DIVES.map((item, idx) => (
            <li key={item.id}>
              <button
                type="button"
                className="sidebar-btn"
                data-active={item.id === chapter.id}
                onClick={() => onSelectChapter(item.id)}
              >
                <span>
                  {idx + 1}. {item.title}
                </span>
                <span className="sidebar-btn-meta">
                  <span>{item.readingTime}</span>
                </span>
              </button>
            </li>
          ))}
        </ul>

        <ul className="sidebar-sublist" aria-label="Sections on this page">
          <li
            style={{
              fontSize: "0.74rem",
              fontFamily: "var(--font-mono)",
              color: "var(--ink-muted)",
              marginBottom: "2px",
            }}
          >
            On this page
          </li>
          {chapter.sections.map((sec) => (
            <li key={sec.id}>
              <a
                className="sidebar-sublink"
                href={`#section-${sec.id}`}
                onClick={(e) => {
                  e.preventDefault();
                  document
                    .getElementById(`section-${sec.id}`)
                    ?.scrollIntoView({ behavior: "smooth" });
                }}
              >
                {sec.heading}
              </a>
            </li>
          ))}
        </ul>
      </aside>

      <article className="prose">
        <h1 className="page-title">{chapter.title}</h1>
        <p className="page-lead">{chapter.subtitle}</p>

        <div className="meta-strip">
          <span className="meta-item">{chapter.readingTime}</span>
          {chapter.sourceFiles.map((file) => (
            <span key={file} className="badge">
              {file}
            </span>
          ))}
        </div>

        <p>{chapter.lead}</p>

        {chapter.id === "four-granularities" && (
          <>
            <h2 className="section-heading">
              Interactive trace: 6 real OpenRouter SSE frames
            </h2>
            <p>
              Step through an actual OpenRouter streaming sequence frame by frame to
              see how wire bytes, <code>SSEParser._buffer</code>,{" "}
              <code>SSEEvent</code> dispatch, <code>parse_stream_payload()</code>, and
              CLI stdout behave across keep-alives, split <code>\r</code> |{" "}
              <code>\n</code> packets, and dual completion signals.
            </p>
            <PipelineExplorer />
          </>
        )}

        {chapter.sections.map((section) => (
          <section key={section.id} id={`section-${section.id}`}>
            <h2 className="section-heading">{section.heading}</h2>

            {section.paragraphs.map((p, i) => (
              <p key={i}>{p}</p>
            ))}

            {section.bullets && (
              <ul>
                {section.bullets.map((b, i) => (
                  <li key={i}>{b}</li>
                ))}
              </ul>
            )}

            {section.code && (
              <CodeBlock
                title={section.code.title}
                language={section.code.language}
                code={section.code.code}
                theme={theme}
              />
            )}

            {section.table && (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      {section.table.headers.map((h) => (
                        <th key={h}>{h}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {section.table.rows.map((row, rIdx) => (
                      <tr key={rIdx}>
                        {row.map((cell, cIdx) => (
                          <td key={cIdx} style={cIdx === 0 ? { fontWeight: 500 } : undefined}>
                            {cell}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {section.callout && (
              <div className={`callout ${section.callout.kind}`}>
                <div className="callout-title">
                  {section.callout.kind === "trap" ? (
                    <AlertTriangle size={15} strokeWidth={1.7} aria-hidden="true" />
                  ) : section.callout.kind === "invariant" ? (
                    <ShieldCheck size={15} strokeWidth={1.7} aria-hidden="true" />
                  ) : (
                    <BookOpen size={15} strokeWidth={1.7} aria-hidden="true" />
                  )}
                  {section.callout.title}
                </div>
                <p>{section.callout.body}</p>
              </div>
            )}
          </section>
        ))}

        <nav className="pager" aria-label="Chapter navigation">
          {prevChapter && (
            <button
              type="button"
              className="pager-btn"
              onClick={() => onSelectChapter(prevChapter.id)}
            >
              <span className="pager-dir">Previous deep dive</span>
              <span className="pager-label">{prevChapter.title}</span>
            </button>
          )}
          {nextChapter && (
            <button
              type="button"
              className="pager-btn next"
              onClick={() => onSelectChapter(nextChapter.id)}
            >
              <span className="pager-dir">Next deep dive</span>
              <span className="pager-label">{nextChapter.title}</span>
            </button>
          )}
        </nav>
      </article>
    </div>
  );
}
