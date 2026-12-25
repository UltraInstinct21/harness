import { useState } from "react";
import { ArrowLeft, ArrowRight, RotateCcw } from "lucide-react";
import {
  guideLink,
  lessonNumber,
  lessons,
  resumeKey,
  units,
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
    "Harness",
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
    "Harness",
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
const actors = ["You", "Model", "Harness", "Tools"];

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
        aria-label="You and the model communicate through Harness. Harness calls tools and returns their results to the model."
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
                i === active || (i === 2 && speaker === "Harness")
                  ? "var(--ink)"
                  : "var(--bg)"
              }
            />
            <text
              textAnchor="middle"
              y="5"
              fontSize="14"
              fill={
                i === active || (i === 2 && speaker === "Harness")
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

export function OverviewPage() {
  const saved = lessons.findIndex(
    (l) => l.id === localStorage.getItem(resumeKey),
  );
  return (
    <article className="course-home">
      <header className="intro">
        <div>
          <div className="eyebrow">Build a coding agent in Python</div>
          <h1>How does a chatbot fix a failing test?</h1>
          <p>
            The model can suggest a fix. Something still has to read the file,
            ask permission, apply the edit and check the result. That program is
            the <strong>harness</strong>.
          </p>
          <div className="hero-actions">
            <a className="btn-primary" href={guideLink(saved < 0 ? 0 : saved)}>
              {saved < 0
                ? "Start with one reply"
                : "Resume lesson " + lessonNumber(saved)}{" "}
              <ArrowRight size={16} />
            </a>
            <a href={saved < 0 ? "#/reference" : guideLink(0)}>
              {saved < 0 ? "Run the CLI" : "Start over"}
            </a>
          </div>
        </div>
        <Walkthrough />
      </header>
      <section id="syllabus" className="syllabus">
        <div className="eyebrow">
          The syllabus <span>{lessons.length} lessons · {units.length} units</span>
        </div>
        <h2>From first token to working agent</h2>
        <p>
          Bring basic Python. Each lesson adds one capability to the same
          example. Try the experiments here without installing anything or using
          an API key.
        </p>
        {units.map((unit, u) => (
          <section className="unit" key={unit.name}>
            <h3>
              <small className="eyebrow">Unit {u + 1}</small>
              {unit.name}
            </h3>
            <div>
              {lessons.slice(unit.start, unit.end).map((l, i) => (
                <a key={l.id} href={guideLink(unit.start + i)}>
                  <span className="mono">{lessonNumber(unit.start + i)}</span>
                  {l.title}
                  <ArrowRight size={15} />
                </a>
              ))}
            </div>
          </section>
        ))}
      </section>
    </article>
  );
}
