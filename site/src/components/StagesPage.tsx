import * as Accordion from "@radix-ui/react-accordion";
import * as Tabs from "@radix-ui/react-tabs";
import { ArrowRight, BookOpen, ChevronDown } from "lucide-react";
import { BUILD_CHAPTERS } from "../data/stages";
import { CodeBlock } from "./CodeBlock";

interface StagesPageProps {
  selectedId: string;
  theme: "light" | "dark";
  onSelectStage: (id: string) => void;
  onOpenDeepDive: (id: string) => void;
}

function shortTabLabel(path: string): string {
  const clean = path.replace(/\s*\([^)]*\)\s*$/, "").trim();
  const parts = clean.split("/");
  return parts.length > 1 ? parts[parts.length - 1] : clean;
}

export function StagesPage({
  selectedId,
  theme,
  onSelectStage,
  onOpenDeepDive,
}: StagesPageProps) {
  const index = Math.max(
    0,
    BUILD_CHAPTERS.findIndex((c) => c.id === selectedId)
  );
  const chapter = BUILD_CHAPTERS[index];
  const prevChapter = index > 0 ? BUILD_CHAPTERS[index - 1] : null;
  const nextChapter =
    index < BUILD_CHAPTERS.length - 1 ? BUILD_CHAPTERS[index + 1] : null;

  return (
    <div className="two-col">
      <aside className="sidebar" aria-label="Build progression">
        <p className="sidebar-heading">Build guide</p>

        <div className="mobile-picker">
          <label className="sr-only" htmlFor="stage-select">
            Select build guide part
          </label>
          <select
            id="stage-select"
            className="mobile-select"
            value={chapter.id}
            onChange={(e) => onSelectStage(e.target.value)}
          >
            {BUILD_CHAPTERS.map((item, idx) => (
              <option key={item.id} value={item.id}>
                {String(idx).padStart(2, "0")}. {item.title}
              </option>
            ))}
          </select>
        </div>

        <ul className="sidebar-list">
          {BUILD_CHAPTERS.map((item, idx) => (
            <li key={item.id}>
              <button
                type="button"
                className="sidebar-btn"
                data-active={item.id === chapter.id}
                onClick={() => onSelectStage(item.id)}
              >
                <span className="sidebar-num mono tabular">
                  {String(idx).padStart(2, "0")}
                </span>
                <span className="sidebar-label">{item.title}</span>
              </button>
            </li>
          ))}
        </ul>

        <div className="sidebar-note">
          <div className="sidebar-note-title mono">Next: Stage 9</div>
          <p className="sidebar-note-body">
            Fit the selected conversation into the model’s context window with summaries.
          </p>
        </div>
      </aside>

      <article className="prose reading-col">
        <header className="article-header">
          <h1 className="page-title reading-title">
            {chapter.chapterNumber}: {chapter.title}
          </h1>
          <p className="page-lead">{chapter.summary}</p>

          <div className="meta-strip tabular">
            <span className="meta-item">{chapter.files.length} files</span>
            <span className="spec-dot" aria-hidden="true">
              /
            </span>
            <span className="meta-item">{chapter.testCount} tests</span>
            <button
              type="button"
              className="meta-link-btn"
              onClick={() => onOpenDeepDive(chapter.relatedDeepDive.id)}
            >
              <BookOpen size={13} strokeWidth={1.6} aria-hidden="true" />
              <span>Deep dive: {chapter.relatedDeepDive.label}</span>
            </button>
          </div>
        </header>

        <div className="goal-box">
          <span className="goal-label mono">Goal</span>
          <p>{chapter.goal}</p>
        </div>

        <h2 className="section-heading">What was built</h2>
        <ul>
          {chapter.whatWasBuilt.map((bullet, i) => (
            <li key={i}>{bullet}</li>
          ))}
        </ul>

        <h2 className="section-heading">Code at this stage</h2>
        <p>
          Verbatim file snapshots from the end of{" "}
          {chapter.chapterNumber}.
        </p>

        <Tabs.Root
          key={chapter.id}
          defaultValue={chapter.files[0].path}
          className="code-tabs"
        >
          <Tabs.List className="code-tabs-list" aria-label="Files at this stage">
            {chapter.files.map((file) => (
              <Tabs.Trigger
                key={file.path}
                value={file.path}
                className="code-tabs-trigger mono"
                title={file.path}
              >
                <span className={`file-dot ${file.change}`} aria-hidden="true" />
                {shortTabLabel(file.path)}
              </Tabs.Trigger>
            ))}
          </Tabs.List>

          {chapter.files.map((file) => (
            <Tabs.Content key={file.path} value={file.path}>
              <p className="file-summary-line">{file.summary}</p>
              <CodeBlock
                title={file.path}
                code={file.code}
                language={file.language}
                badge={{
                  label: file.change,
                  kind:
                    file.change === "added"
                      ? "added"
                      : file.change === "modified"
                        ? "modified"
                        : "neutral",
                }}
                theme={theme}
                collapsible
                embedded
              />
            </Tabs.Content>
          ))}
        </Tabs.Root>

        <Accordion.Root
          type="multiple"
          defaultValue={["learnings"]}
          className="accordion-root"
        >
          <Accordion.Item value="learnings" className="accordion-item">
            <Accordion.Header className="accordion-header">
              <Accordion.Trigger className="accordion-trigger">
                <span>
                  Key engineering learnings{" "}
                  <span className="count-muted mono tabular">
                    ({chapter.keyLearnings.length})
                  </span>
                </span>
                <ChevronDown
                  size={16}
                  strokeWidth={1.6}
                  className="accordion-chevron"
                  aria-hidden="true"
                />
              </Accordion.Trigger>
            </Accordion.Header>
            <Accordion.Content className="accordion-content">
              <ul className="accordion-list">
                {chapter.keyLearnings.map((item) => (
                  <li key={item.title}>
                    <strong>{item.title}:</strong> {item.detail}
                  </li>
                ))}
              </ul>
            </Accordion.Content>
          </Accordion.Item>

          <Accordion.Item value="limitations" className="accordion-item">
            <Accordion.Header className="accordion-header">
              <Accordion.Trigger className="accordion-trigger">
                <span>
                  Limitations and open edges{" "}
                  <span className="count-muted mono tabular">
                    ({chapter.limitationsAtStage.length})
                  </span>
                </span>
                <ChevronDown
                  size={16}
                  strokeWidth={1.6}
                  className="accordion-chevron"
                  aria-hidden="true"
                />
              </Accordion.Trigger>
            </Accordion.Header>
            <Accordion.Content className="accordion-content">
              <ul className="accordion-list">
                {chapter.limitationsAtStage.map((lim, i) => (
                  <li key={i}>{lim}</li>
                ))}
              </ul>
            </Accordion.Content>
          </Accordion.Item>
        </Accordion.Root>

        <div className="callout note">
          <div className="callout-title">
            <ArrowRight size={14} strokeWidth={1.7} aria-hidden="true" />
            Why move to the next step
          </div>
          <p>{chapter.bridgeToNext}</p>
        </div>

        <nav className="pager" aria-label="Chapter navigation">
          {prevChapter && (
            <button
              type="button"
              className="pager-btn"
              onClick={() => onSelectStage(prevChapter.id)}
            >
              <span className="pager-dir">Previous part</span>
              <span className="pager-label">{prevChapter.title}</span>
            </button>
          )}
          {nextChapter && (
            <button
              type="button"
              className="pager-btn next"
              onClick={() => onSelectStage(nextChapter.id)}
            >
              <span className="pager-dir">Next part</span>
              <span className="pager-label">{nextChapter.title}</span>
            </button>
          )}
        </nav>
      </article>
    </div>
  );
}
