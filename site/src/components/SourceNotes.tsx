import * as Tabs from "@radix-ui/react-tabs";
import type { BuildChapter } from "../data/stages";
import { CodeBlock } from "./CodeBlock";
function shortTabLabel(path: string): string {
  const clean = path.replace(/\s*\([^)]*\)\s*$/, "").trim();
  const parts = clean.split("/");
  return parts.length > 1 ? parts[parts.length - 1] : clean;
}

export default function SourceNotes({ chapter }: { chapter: BuildChapter }) {
  return (
    <>
      <p>
        {chapter.title} · {chapter.files.length} source{" "}
        {chapter.files.length === 1 ? "excerpt" : "files"}
        {chapter.testCount !== undefined &&
          " · " + chapter.testCount + " tests at this stage"}
      </p>
      {chapter.files.some((f) => f.path.includes("src/harness/")) && (
        <p>
          These snapshots use the original harness package name. The released
          package uses <code>rath_cli</code>. See the{" "}
          <a href="#/reference">current setup</a>.
        </p>
      )}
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
