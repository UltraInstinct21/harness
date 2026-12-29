import { AlertTriangle, BookOpen, ShieldCheck } from "lucide-react";
import { BUILD_CHAPTERS } from "../data/stages";
import { DEEP_DIVES } from "../data/deepDives";
import { CodeBlock } from "./CodeBlock";
import { PipelineExplorer } from "./PipelineExplorer";

function inlineCode(text: string) {
  return text
    .split(/(`[^`]+`)/g)
    .map((part, i) =>
      i % 2 ? <code key={i}>{part.slice(1, -1)}</code> : part,
    );
}

interface DeepDivesPageProps {
  selectedId: string;
  onSelectChapter: (id: string) => void;
}

export function DeepDivesPage({
  selectedId,
  onSelectChapter,
}: DeepDivesPageProps) {
  const index = Math.max(
    0,
    DEEP_DIVES.findIndex((c) => c.id === selectedId),
  );
  const chapter = DEEP_DIVES[index];
  const lesson = BUILD_CHAPTERS.find(
    (c) => c.relatedDeepDive.id === chapter.id,
  );
  const back = lesson && (
    <a className="back-to-lesson" href={`#/guide/${lesson.id}/further`}>
      ← Return to the lesson
    </a>
  );
  const prevChapter = index > 0 ? DEEP_DIVES[index - 1] : null;
  const nextChapter =
    index < DEEP_DIVES.length - 1 ? DEEP_DIVES[index + 1] : null;

  return (
    <div className="two-col">
      <aside className="sidebar" aria-label="Deep dive chapters">
        <p className="sidebar-heading">Deep dives</p>

        <div className="mobile-picker">
          <label className="sr-only" htmlFor="deep-dive-select">
            Select deep dive monograph
          </label>
          <select
            id="deep-dive-select"
            className="mobile-select"
            value={chapter.id}
            onChange={(e) => onSelectChapter(e.target.value)}
          >
            {DEEP_DIVES.map((item, idx) => (
              <option key={item.id} value={item.id}>
                {String(idx + 1).padStart(2, "0")}. {item.title}
              </option>
            ))}
          </select>
        </div>

        <ul className="sidebar-list">
          {DEEP_DIVES.map((item, idx) => (
            <li key={item.id}>
              <button
                type="button"
                className="sidebar-btn"
                data-active={item.id === chapter.id}
                onClick={() => onSelectChapter(item.id)}
              >
                <span className="sidebar-num mono tabular">
                  {String(idx + 1).padStart(2, "0")}
                </span>
                <span className="sidebar-label">{item.title}</span>
              </button>
            </li>
          ))}
        </ul>

        <div className="sidebar-toc">
          <p className="sidebar-toc-heading mono">On this page</p>
          <ul className="sidebar-toc-list" aria-label="Sections on this page">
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
        </div>
      </aside>

      <article className="prose reading-col">
        {back}
        <header className="article-header">
          <h1 className="page-title reading-title">{chapter.title}</h1>
          <p className="page-lead">{chapter.subtitle}</p>

          <div className="meta-strip">
            <span className="meta-item">{chapter.readingTime}</span>
            <span className="spec-dot" aria-hidden="true">
              /
            </span>
            <span className="meta-item meta-files">
              {chapter.sourceFiles.join(", ")}
            </span>
          </div>
        </header>

        <p>{inlineCode(chapter.lead)}</p>

        {chapter.id === "four-granularities" && (
          <>
            <h2 className="section-heading">
              Interactive trace: 6 real OpenRouter SSE frames
            </h2>
            <p>
              Step through an actual OpenRouter streaming sequence frame by
              frame to see how wire bytes, <code>SSEParser._buffer</code>,{" "}
              <code>SSEEvent</code> dispatch,{" "}
              <code>parse_stream_payload()</code>, and CLI stdout behave across
              keep-alives, split <code>\r</code> | <code>\n</code> packets, and
              dual completion signals.
            </p>
            <PipelineExplorer />
          </>
        )}

        {chapter.sections.map((section) => (
          <section key={section.id} id={`section-${section.id}`}>
            <h2 className="section-heading">{section.heading}</h2>

            {section.paragraphs.map((p, i) => (
              <p key={i}>{inlineCode(p)}</p>
            ))}

            {section.bullets && (
              <ul>
                {section.bullets.map((b, i) => (
                  <li key={i}>{inlineCode(b)}</li>
                ))}
              </ul>
            )}

            {section.code && (
              <CodeBlock
                title={section.code.title}
                language={section.code.language}
                code={section.code.code}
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
                          <td
                            key={cIdx}
                            className={cIdx === 0 ? "cell-primary" : undefined}
                          >
                            {inlineCode(cell)}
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
                    <AlertTriangle
                      size={14}
                      strokeWidth={1.7}
                      aria-hidden="true"
                    />
                  ) : section.callout.kind === "invariant" ? (
                    <ShieldCheck
                      size={14}
                      strokeWidth={1.7}
                      aria-hidden="true"
                    />
                  ) : (
                    <BookOpen size={14} strokeWidth={1.7} aria-hidden="true" />
                  )}
                  {section.callout.title}
                </div>
                <p>{inlineCode(section.callout.body)}</p>
              </div>
            )}
          </section>
        ))}

        {back}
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
