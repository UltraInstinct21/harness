import * as Tabs from "@radix-ui/react-tabs";
import type { BuildChapter } from "../data/stages";
import { CodeBlock } from "./CodeBlock";
function shortTabLabel(path: string): string {
  const clean = path.replace(/\s*\([^)]*\)\s*$/, "").trim();
  const parts = clean.split("/");
  return parts.length > 1 ? parts[parts.length - 1] : clean;
}

export default function SourceNotes({
  chapter,
  theme,
}: {
  chapter: BuildChapter;
  theme: "light" | "dark";
}) {
  return (
    <>
      <p>
        {chapter.title} · {chapter.files.length} files · {chapter.testCount}{" "}
        tests at this point in the build
      </p>
      <p>{chapter.summary}</p>
      <ul>
        {chapter.whatWasBuilt.map((t) => (
          <li key={t}>{t}</li>
        ))}
      </ul>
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

      <h3>Engineering notes</h3>
      {chapter.keyLearnings.map((l) => (
        <p key={l.title}>
          <strong>{l.title}</strong> {l.detail}
        </p>
      ))}
      <h3>Limitations at this stage</h3>
      <ul>
        {chapter.limitationsAtStage.map((t) => (
          <li key={t}>{t}</li>
        ))}
      </ul>
    </>
  );
}
