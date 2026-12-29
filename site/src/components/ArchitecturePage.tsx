import { useRef, useState } from "react";
import {
  ArrowRight,
  ArrowUpRight,
  ChevronRight,
  Search,
  X,
} from "lucide-react";
import { areaIds, areas, milestones, type AreaId } from "../data/architecture";
import { guideLink, lessons, REPO_URL } from "../data/lessons";
import { ArchitectureDiagram } from "./ArchitectureDiagram";
import "../styles/architecture.css";

const sourceRoot = REPO_URL + "/blob/main/";
const stack = [
  [
    "Python 3.14 and uv",
    "Run the async agent, lock dependencies and build the distribution.",
  ],
  [
    "Pydantic",
    "Validate messages and tool arguments before passing them between components.",
  ],
  [
    "HTTPX and asyncio",
    "Stream provider responses and run independent reads concurrently.",
  ],
  [
    "Typer, Rich and Prompt Toolkit",
    "Parse command options and render a live terminal without coupling the agent to a display.",
  ],
  [
    "pytest, Ruff and ty",
    "Check behavior, style and types. Scripted providers let the tests run offline.",
  ],
];

export function ArchitecturePage() {
  const search = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState("");
  const [expanded, setExpanded] = useState<AreaId[]>([]);
  const needle = query
    .trim()
    .toLowerCase()
    .replace(/^src\/rath_cli\//, "");
  const matches = areaIds
    .map((id) => {
      const group = areas[id];
      const files = group.files.filter((file) =>
        [group.name, ...file].join(" ").toLowerCase().includes(needle),
      );
      return { id, ...group, files };
    })
    .filter((group) => group.files.length);
  const count = matches.reduce((total, g) => total + g.files.length, 0);

  function inspect(id: AreaId) {
    setQuery("");
    setExpanded([id]);
    requestAnimationFrame(() => {
      const button = document.getElementById("area-" + id);
      button?.focus({ preventScroll: true });
      button?.scrollIntoView({ block: "start" });
    });
  }
  function jump(id: string) {
    document.getElementById(id)?.scrollIntoView({ block: "start" });
  }
  return (
    <article className="atlas">
      <header className="atlas-head">
        <div className="kicker">Architecture and roadmap</div>
        <h1>How Rath handles a prompt</h1>
        <p>
          Trace a question about <code>add(2, 3)</code> from the terminal to{" "}
          <code>maths.py</code>. Step through the run or select a component.
        </p>
      </header>
      <ArchitectureDiagram onInspect={inspect} />
      <nav className="atlas-jumps" aria-label="On this page">
        <button onClick={() => jump("inventory")}>Module inventory</button>
        <button onClick={() => jump("stack")}>Runtime and tooling</button>
        <button onClick={() => jump("roadmap")}>Roadmap</button>
      </nav>
      <section className="inventory" id="inventory">
        <div className="inventory-head">
          <h2>Module inventory</h2>
          <label className="file-search">
            <Search size={18} />
            <input
              ref={search}
              type="search"
              placeholder="Search files, symbols or tasks"
              aria-label="Search files, symbols or tasks"
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                setExpanded(e.target.value.trim() ? areaIds : []);
              }}
            />
          </label>
        </div>
        <div className="inventory-tools">
          <span aria-live="polite">
            <code>src/rath_cli/</code> · {count}{" "}
            {count === 1 ? "file" : "files"}
          </span>
          {query ? (
            <button
              onClick={() => {
                setQuery("");
                setExpanded([]);
                search.current?.focus();
              }}
            >
              Clear search <X size={14} />
            </button>
          ) : (
            <button
              onClick={() =>
                setExpanded(expanded.length === areaIds.length ? [] : areaIds)
              }
            >
              {expanded.length === areaIds.length
                ? "Collapse all"
                : "Expand all"}
            </button>
          )}
        </div>
        {matches.map(({ id, name, summary, files, lesson }) => {
          const open = expanded.includes(id);
          return (
            <div className="area" key={id}>
              <h3>
                <button
                  id={"area-" + id}
                  aria-expanded={open}
                  aria-controls={"files-" + id}
                  onClick={() =>
                    setExpanded(
                      expanded.includes(id)
                        ? expanded.filter((x) => x !== id)
                        : [...expanded, id],
                    )
                  }
                >
                  <ChevronRight size={17} />
                  <span>{name}</span>
                  <small>{summary}</small>
                  <span className="area-count">
                    {files.length}
                    <span className="sr-only">
                      {" "}
                      {files.length === 1 ? "file" : "files"}
                    </span>
                  </span>
                </button>
              </h3>
              <div id={"files-" + id} hidden={!open} className="area-body">
                {files.map(([path, purpose, symbols]) => (
                  <div className="source-row" key={path}>
                    <a
                      href={sourceRoot + "src/rath_cli/" + path}
                      target="_blank"
                      rel="noreferrer"
                      title={"View " + path + " on GitHub"}
                    >
                      {path}
                      <ArrowUpRight size={15} />
                    </a>
                    <div>
                      {purpose}
                      <code>{symbols}</code>
                    </div>
                  </div>
                ))}
                <a className="area-lesson" href={guideLink(lesson)}>
                  Lesson · {lessons[lesson].title} <ArrowRight size={15} />
                </a>
              </div>
            </div>
          );
        })}
        {!count && (
          <p className="no-files" role="status">
            No matches. Try “permissions”, “model” or “JSONL”.
          </p>
        )}
      </section>
      <section className="atlas-stack" id="stack">
        <h2>Runtime and tooling</h2>
        <dl>
          {stack.map(([name, detail]) => (
            <div key={name}>
              <dt>{name}</dt>
              <dd>{detail}</dd>
            </div>
          ))}
        </dl>
        <a href={REPO_URL + "/tree/main/tests"}>
          Browse the unit, integration and end-to-end tests{" "}
          <ArrowUpRight size={15} />
        </a>
      </section>
      <section className="atlas-history" id="roadmap">
        <h2>Roadmap</h2>
        <p>
          Each stage links to the development notes from that point in the
          build.
        </p>
        <ol start={0}>
          {milestones.map(([title, description], i) => (
            <li key={title}>
              <span>Stage {i}</span>
              <div>
                <a href={sourceRoot + "docs/dev-notes-" + i + ".md"}>
                  {title} <ArrowUpRight size={15} />
                </a>
                <p>{description}</p>
              </div>
            </li>
          ))}
        </ol>
      </section>
    </article>
  );
}
