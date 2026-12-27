import { lazy, Suspense, useEffect, useState } from "react";
import { ArrowRight } from "lucide-react";
import { BUILD_CHAPTERS } from "../data/stages";
import {
  lessons,
  units,
  guideLink,
  lessonNumber,
  resumeKey,
} from "../data/lessons";
import { CodeBlock } from "./CodeBlock";
import { Experiment } from "./Experiment";
import { ToolExplorer } from "./ToolExplorer";
import { CliShowcase } from "./CliShowcase";

const SourceNotes = lazy(() => import("./SourceNotes"));

function Syllabus({ index }: { index: number }) {
  const [wide, setWide] = useState(
    () => matchMedia("(min-width:921px)").matches,
  );
  useEffect(() => {
    const media = matchMedia("(min-width:921px)");
    const update = () => setWide(media.matches);
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);
  return (
    <aside className="sidebar course-rail" aria-label="Course syllabus">
      <details className="syllabus-toggle" key={String(wide)} open={wide}>
        <summary>
          Course syllabus · Lesson {lessonNumber(index)} of {lessons.length}
        </summary>
        <nav aria-label="Lessons">
          <div className="eyebrow">Syllabus</div>
          {units.map((u, n) => (
            <details key={u.name} open={index >= u.start && index < u.end}>
              <summary>
                {n + 1}. {u.name}
              </summary>
              {lessons.slice(u.start, u.end).map((l, i) => (
                <a
                  key={l.id}
                  className="sidebar-btn"
                  data-active={index === u.start + i}
                  aria-current={index === u.start + i ? "page" : undefined}
                  href={guideLink(u.start + i)}
                >
                  <span className="sidebar-num mono">
                    {lessonNumber(u.start + i)}
                  </span>
                  {l.title}
                </a>
              ))}
            </details>
          ))}
          <a className="all-lessons" href="#/overview/syllabus">
            All lessons
          </a>
        </nav>
      </details>
    </aside>
  );
}

export function StagesPage({
  selectedId,
  theme,
  section,
}: {
  selectedId: string;
  theme: "light" | "dark";
  section?: string;
}) {
  const index = lessons.findIndex((l) => l.id === selectedId);
  const lesson = lessons[index];
  const chapter = BUILD_CHAPTERS.find((c) => c.id === selectedId)!;
  const next = lessons[index + 1];
  const [source, setSource] = useState(section === "source");
  useEffect(() => {
    localStorage.setItem(resumeKey, selectedId);
  }, [selectedId]);
  useEffect(() => {
    if (section === "source") setSource(true);
    if (section === "source" || section === "further")
      document.getElementById(section)?.scrollIntoView({ behavior: "instant" });
  }, [section]);
  return (
    <div className="two-col">
      <Syllabus index={index} />
      <article className="reading-col prose lesson">
        <div className="eyebrow">
          Lesson {lessonNumber(index)} / {lessons.length}{" "}
          <span>Unit {units.findIndex((u) => index < u.end) + 1}</span>
        </div>
        <h1>{lesson.title}</h1>
        <p className="opening">{lesson.opening}</p>
        <h2>Try it</h2>
        <p>{lesson.predict}</p>
        <Experiment index={index} />
        <p className="lab-caption">
          Browser simulation · No requests or file changes
        </p>
        <h2>{lesson.heading}</h2>
        <p>{lesson.why}</p>
        <p>{lesson.change}</p>
        {lesson.excerpts.map(([file, start, count]) => {
          const snapshot = chapter.files[file];
          const lines = snapshot.code.trimEnd().split("\n");
          const excerpt = lines
            .slice(start < 0 ? start : start - 1)
            .slice(0, count);
          const indent = Math.min(
            ...excerpt.filter((l) => l.trim()).map((l) => l.search(/\S/)),
          );
          return (
            <CodeBlock
              key={file}
              title={snapshot.path}
              code={excerpt.map((l) => l.slice(indent)).join("\n")}
              theme={theme}
            />
          );
        })}
        <p>{lesson.tradeoff}</p>
        {index === 4 && (
          <a href="#/deep-dives/four-granularities">
            Trace a real response through six frames →
          </a>
        )}
        {index === 8 && (
          <details>
            <summary>Try the same decision with all 12 tools</summary>
            <p>
              Compare grep and web_fetch. Both retrieve information, but one
              sends a network request. Switch to read_only and predict which
              call can still run.
            </p>
            <ToolExplorer />
          </details>
        )}
        {index === 9 && <CliShowcase />}
        <section className="check">
          <div className="eyebrow">Check your understanding</div>
          <h3>{lesson.check}</h3>
          <details>
            <summary>Reveal the answer</summary>
            <p>{lesson.answer}</p>
          </details>
        </section>
        <div id="further" className="further">
          <a href={"#/deep-dives/" + chapter.relatedDeepDive.id}>
            Explore further · {chapter.relatedDeepDive.label} →
          </a>
          <details
            id="source"
            open={source}
            onToggle={(e) => setSource(e.currentTarget.open)}
          >
            <summary>View source and engineering notes</summary>
            {source && (
              <Suspense fallback={<p>Loading source…</p>}>
                <SourceNotes chapter={chapter} theme={theme} />
              </Suspense>
            )}
          </details>
        </div>
        <footer className="lesson-end">
          <p>{lesson.bridge}</p>
          <a href={next ? guideLink(index + 1) : "#/architecture"}>
            <span className="eyebrow">
              {next ? "Next lesson" : "Finish with the full architecture"}
            </span>
            {next?.title ?? "How the pieces fit together"}{" "}
            <ArrowRight size={19} />
          </a>
          {index > 0 && (
            <a className="previous" href={guideLink(index - 1)}>
              ← Previous lesson
            </a>
          )}
        </footer>
      </article>
    </div>
  );
}
