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
        <p className="sidebar-heading">Build progression</p>
        <ul className="sidebar-list">
          {BUILD_CHAPTERS.map((item) => (
            <li key={item.id}>
              <button
                type="button"
                className="sidebar-btn"
                data-active={item.id === chapter.id}
                onClick={() => onSelectStage(item.id)}
              >
                <span>
                  {item.chapterNumber}: {item.title}
                </span>
                <span className="sidebar-btn-meta tabular">
                  <span>{item.files.length} files</span>
                  <span>{item.testCount} tests</span>
                </span>
              </button>
            </li>
          ))}
        </ul>

        <div className="sidebar-sublist">
          <div
            style={{
              fontSize: "0.75rem",
              fontFamily: "var(--font-mono)",
              color: "var(--ink-muted)",
            }}
          >
            Up next in Stage 6
          </div>
          <div style={{ fontSize: "0.8rem", color: "var(--ink-secondary)" }}>
            Workspace-confined <code>LocalRuntime</code> and built-in coding tools
            (<code>read_file</code>, <code>write_file</code>, <code>edit_file</code>,{" "}
            <code>grep</code>, <code>shell</code>).
          </div>
        </div>
      </aside>

      <article className="prose">
        <h1 className="page-title">
          {chapter.chapterNumber}: {chapter.title}
        </h1>
        <p className="page-lead">{chapter.summary}</p>

        <div className="meta-strip tabular">
          <span className="meta-item">{chapter.files.length} snapshot files</span>
          <span className="meta-item">{chapter.testCount} automated tests</span>
          <button
            type="button"
            className="meta-link-btn"
            onClick={() => onOpenDeepDive(chapter.relatedDeepDive.id)}
          >
            <BookOpen size={13} strokeWidth={1.6} aria-hidden="true" />
            Deep dive: {chapter.relatedDeepDive.label}
          </button>
        </div>

        <h2 className="section-heading first">Goal and what was built</h2>
        <p>
          <strong>Goal:</strong> {chapter.goal}
        </p>
        <ul>
          {chapter.whatWasBuilt.map((bullet, i) => (
            <li key={i}>{bullet}</li>
          ))}
        </ul>

        <h2 className="section-heading">Code at this stage</h2>
        <p>
          Inspect the exact source and test files as they stood at the end of{" "}
          {chapter.chapterNumber}.
        </p>

        <Tabs.Root
          key={chapter.id}
          defaultValue={chapter.files[0].path}
          className="tabs-root"
        >
          <Tabs.List className="tabs-list" aria-label="Files at this stage">
            {chapter.files.map((file) => (
              <Tabs.Trigger
                key={file.path}
                value={file.path}
                className="tabs-trigger"
              >
                <span className={`file-dot ${file.change}`} aria-hidden="true" />
                {file.path}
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
              />
            </Tabs.Content>
          ))}
        </Tabs.Root>

        <Accordion.Root
          type="multiple"
          defaultValue={["learnings", "limitations"]}
          className="accordion-root"
        >
          <Accordion.Item value="learnings" className="accordion-item">
            <Accordion.Header className="accordion-header">
              <Accordion.Trigger className="accordion-trigger">
                <span>Key engineering learnings</span>
                <ChevronDown
                  size={16}
                  strokeWidth={1.6}
                  className="accordion-chevron"
                  aria-hidden="true"
                />
              </Accordion.Trigger>
            </Accordion.Header>
            <Accordion.Content className="accordion-content">
              <ul style={{ marginBottom: 0 }}>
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
                <span>Limitations and open edges at this stage</span>
                <ChevronDown
                  size={16}
                  strokeWidth={1.6}
                  className="accordion-chevron"
                  aria-hidden="true"
                />
              </Accordion.Trigger>
            </Accordion.Header>
            <Accordion.Content className="accordion-content">
              <ul style={{ marginBottom: 0 }}>
                {chapter.limitationsAtStage.map((lim, i) => (
                  <li key={i}>{lim}</li>
                ))}
              </ul>
            </Accordion.Content>
          </Accordion.Item>
        </Accordion.Root>

        <div className="callout note">
          <div className="callout-title">
            <ArrowRight size={15} strokeWidth={1.7} aria-hidden="true" />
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
              <span className="pager-label">
                {prevChapter.chapterNumber}: {prevChapter.title}
              </span>
            </button>
          )}
          {nextChapter && (
            <button
              type="button"
              className="pager-btn next"
              onClick={() => onSelectStage(nextChapter.id)}
            >
              <span className="pager-dir">Next part</span>
              <span className="pager-label">
                {nextChapter.chapterNumber}: {nextChapter.title}
              </span>
            </button>
          )}
        </nav>
      </article>
    </div>
  );
}
