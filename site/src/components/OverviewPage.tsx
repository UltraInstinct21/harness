import { CliShowcase } from "./CliShowcase";
import { useCopy } from "./useCopy";
import { Landscape } from "./Landscape";
import { useRef, useState } from "react";
import {
  ArrowLeft,
  ArrowRight,
  RotateCcw,
  CircleCheck,
  BookOpen,
  Copy,
  Terminal,
  Search,
  X,
} from "lucide-react";
import {
  guideLink,
  lessonNumber,
  lessons,
  lastLessonIndex,
  units,
  isComplete,
} from "../data/lessons";

const trace = [
  [
    "You",
    "Why does this test fail?",
    "assert add(2, 3) == 5\nExpected 5, got -1",
    "Ask the model",
  ],
  [
    "Model",
    "I need to see the function.",
    'read_file("maths.py")',
    "Read the file",
  ],
  [
    "Rath",
    "Send the file back to the model.",
    "def add(a, b):\n    return a - b",
    "See the proposal",
  ],
  [
    "Model",
    "The function subtracts. May I change it?",
    "- return a - b\n+ return a + b",
    "Approve edit",
  ],
  [
    "Rath",
    "Edit applied. Check the result.",
    "$ pytest test_maths.py\n1 passed",
    "See the answer",
  ],
  [
    "Model",
    "The function now adds both numbers.",
    "add(2, 3) → 5\nThe test passes.",
    "Replay",
  ],
];
const actors = ["You", "Model", "Rath", "Tools"];

function Walkthrough() {
  const [step, setStep] = useState(0);
  const [speaker, line, code, action] = trace[step];
  const active = [0, 1, 3, 1, 3, 1][step];
  return (
    <figure className="walk">
      <figcaption className="eyebrow">
        One agent run <span>Simulation · {lessonNumber(step)} / 06</span>
      </figcaption>
      <svg
        viewBox="0 0 424 138"
        className="machine"
        role="img"
        aria-label="You and the model communicate through Rath. Rath calls tools and returns their results to the model."
      >
        <defs>
          <pattern
            id="dots"
            width="12"
            height="12"
            patternUnits="userSpaceOnUse"
          >
            <circle cx="6" cy="6" r=".8" fill="var(--border-strong)" />
          </pattern>
          <marker
            id="tip"
            markerWidth="6"
            markerHeight="6"
            refX="5"
            refY="3"
            orient="auto-start-reverse"
          >
            <path d="M0 0L6 3L0 6Z" fill="currentColor" />
          </marker>
        </defs>
        <rect width="424" height="138" fill="url(#dots)" />
        {[
          "M86 70H160",
          "M264 61C300 61 287 30 325 30",
          "M264 79C300 79 287 108 325 108",
        ].map((path, i) => (
          <path
            key={path}
            d={path}
            stroke="currentColor"
            strokeWidth={[0, 1, 3][i] === active ? 2 : 1}
            opacity={[0, 1, 3][i] === active ? 1 : 0.42}
            fill="none"
            markerStart="url(#tip)"
            markerEnd="url(#tip)"
          />
        ))}
        {[
          [48, 70],
          [368, 30],
          [212, 70],
          [368, 108],
        ].map(([x, y], i) => (
          <g key={x + "-" + y} transform={`translate(${x} ${y})`}>
            <rect
              x={i === 2 ? -48 : -35}
              y="-17"
              width={i === 2 ? 96 : 70}
              height="34"
              rx={i === 2 ? 4 : 17}
              stroke="currentColor"
              fill={
                i === active || (i === 2 && speaker === "Rath")
                  ? "var(--ink)"
                  : "var(--bg)"
              }
            />
            <text
              textAnchor="middle"
              y="5"
              fontSize="14"
              fill={
                i === active || (i === 2 && speaker === "Rath")
                  ? "var(--bg)"
                  : "currentColor"
              }
            >
              {actors[i]}
            </text>
          </g>
        ))}
      </svg>
      <div className="transcript" aria-live="polite">
        <div>
          <strong>{speaker}</strong> {line}
        </div>
        <pre>{code}</pre>
      </div>
      <div className="walk-footer">
        <button
          disabled={!step}
          onClick={() => setStep(step - 1)}
          aria-label="Previous step"
        >
          <ArrowLeft size={16} />
        </button>
        <div className="ticks" aria-hidden="true">
          {trace.map((t, i) => (
            <i key={t[1]} data-past={i <= step} />
          ))}
        </div>
        <button onClick={() => setStep((step + 1) % trace.length)}>
          {action}{" "}
          {step === 5 ? <RotateCcw size={15} /> : <ArrowRight size={15} />}
        </button>
      </div>
    </figure>
  );
}

export function LearnPage() {
  const completed = lessons.filter((l) => isComplete(l.id)).length;
  const [query, setQuery] = useState("");
  const search = useRef<HTMLInputElement>(null);
  const matches = (l: (typeof lessons)[number]) =>
    [l.title, l.question, l.concept]
      .join(" ")
      .toLowerCase()
      .includes(query.trim().toLowerCase());
  const count = lessons.filter(matches).length;
  const saved = lastLessonIndex();
  return (
    <article className="course-home">
      <header className="intro">
        <div>
          <h1>Build Rath’s agent loop in Python</h1>
          <p>
            A language model can suggest a fix for a failing test. Something
            still has to read the file, ask permission, apply the edit and check
            the result. That program is the <strong>harness</strong>.
          </p>
          <div className="hero-actions">
            <a className="btn-primary" href={guideLink(saved < 0 ? 0 : saved)}>
              {saved < 0
                ? "Start lesson 01"
                : "Resume lesson " + lessonNumber(saved)}{" "}
              <ArrowRight size={16} />
            </a>
            <a href={saved <= 0 ? "#/reference" : guideLink(0)}>
              {saved <= 0 ? "Install Rath" : "Back to lesson 01"}
            </a>
          </div>
        </div>
        <Walkthrough />
      </header>
      <section id="syllabus" className="syllabus">
        <div className="eyebrow">
          Course outline{" "}
          <span>
            {completed} of {lessons.length} complete
          </span>
        </div>
        <progress
          className="course-progress"
          aria-label="Lessons completed"
          value={completed}
          max={lessons.length}
        />
        <div className="syllabus-heading">
          <h2>Find a lesson</h2>
          <div className="topic-search">
            <Search size={18} aria-hidden="true" />
            <input
              ref={search}
              className="lesson-search"
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              aria-label="Search course topics"
              placeholder="Search for streaming, MCP…"
            />
            {query && (
              <button
                type="button"
                aria-label="Clear lesson search"
                onClick={() => {
                  setQuery("");
                  search.current?.focus();
                }}
              >
                <X size={18} />
              </button>
            )}
          </div>
        </div>
        <p className="search-summary" role="status">
          {query.trim()
            ? count
              ? `${count} matching ${count === 1 ? "lesson" : "lessons"}`
              : "No matching lessons. Try “tools” or “streaming”, or clear the search to see all lessons."
            : "Follow one failing Python test through the course, or jump straight to a topic."}
        </p>
        {units.map(
          (unit, u) =>
            lessons.slice(unit.start, unit.end).some(matches) && (
              <section className="unit" key={unit.name}>
                <h3>
                  <small className="eyebrow">Unit {u + 1}</small>
                  {unit.name}
                </h3>
                <div>
                  {lessons.slice(unit.start, unit.end).map(
                    (l, i) =>
                      matches(l) && (
                        <a key={l.id} href={guideLink(unit.start + i)}>
                          <span className="mono">
                            {lessonNumber(unit.start + i)}
                          </span>
                          <span>
                            {l.title}
                            <small>{l.question}</small>
                          </span>
                          {isComplete(l.id) ? (
                            <CircleCheck size={18} />
                          ) : (
                            <ArrowRight size={16} />
                          )}
                        </a>
                      ),
                  )}
                </div>
              </section>
            ),
        )}
      </section>
    </article>
  );
}

export function OverviewPage() {
  const [copy, copyCommand] = useCopy();
  const command = "uv tool install rath-cli";
  const last = lastLessonIndex();
  return (
    <article className="landing">
      <header className="panorama">
        <Landscape />
        <div className="wrap">
          <div className="hero-copy">
            <div className="kicker">
              <i /> Open-source Python coding agent
            </div>
            <h1>
              Rath proposes a fix.
              <br />
              You review the diff.
            </h1>
            <p>
              In ask mode, Rath reads your code and asks before it edits files
              or runs shell commands.
            </p>
            <div className="launch">
              <a className="solid" href="#/reference">
                <Terminal size={19} /> Install Rath
              </a>
              <a href="#/learn">
                <BookOpen size={18} /> Build an agent
              </a>
            </div>
            <button
              className="install"
              aria-label="Copy Rath install command"
              onClick={() => copyCommand(command)}
            >
              <span>$</span> <span className="command-text">{command}</span>
              <Copy size={15} aria-hidden="true" />
              <span role="status">
                {copy === "copied"
                  ? "Copied"
                  : copy === "failed"
                    ? "Select the command to copy it manually."
                    : ""}
              </span>
            </button>
          </div>
        </div>
      </header>
      <CliShowcase featured />
      <section className="wrap course-preview">
        <header>
          <div>
            <div className="kicker">
              {lessons.length} browser lessons · Python
            </div>
            <h2>Build the loop behind Rath</h2>
          </div>
          <div>
            <p>
              Why does <code>add(2, 3)</code> return −1? Start by streaming a
              reply. Then give your agent the tools to find the bug, request an
              edit and run the test.
            </p>
            <a href={last < 0 ? "#/learn" : guideLink(last)}>
              {last < 0
                ? "Explore the Python course"
                : "Resume lesson " +
                  lessonNumber(last) +
                  " · " +
                  lessons[last].title}
              <ArrowRight size={17} />
            </a>
          </div>
        </header>
        <nav aria-label="Course units">
          {units.map(({ name, start, end }) => (
            <a key={name} href={guideLink(start)}>
              <span className="mono">
                {lessonNumber(start)}–{lessonNumber(end - 1)}
              </span>
              {name}
              <ArrowRight size={16} />
            </a>
          ))}
        </nav>
      </section>
    </article>
  );
}
