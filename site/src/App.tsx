import {
  Component,
  type ReactNode,
  lazy,
  Suspense,
  useEffect,
  useState,
} from "react";
import { ArrowUpRight, Github } from "lucide-react";
import { REPO_URL, lessons } from "./data/lessons";
import { OverviewPage, LearnPage } from "./components/OverviewPage";

const StagesPage = lazy(() =>
  import("./components/StagesPage").then((m) => ({ default: m.StagesPage })),
);
const ReferencePage = lazy(() =>
  import("./components/ReferencePage").then((m) => ({
    default: m.ReferencePage,
  })),
);
const DeepDivesPage = lazy(() =>
  import("./components/DeepDivesPage").then((m) => ({
    default: m.DeepDivesPage,
  })),
);
const ArchitecturePage = lazy(() =>
  import("./components/ArchitecturePage").then((m) => ({
    default: m.ArchitecturePage,
  })),
);

type RouteState =
  | { page: "overview" }
  | { page: "learn" }
  | { page: "reference" }
  | { page: "guide"; id: string }
  | { page: "deep-dives"; id: string }
  | { page: "architecture" };

function parseHash(hash: string): RouteState {
  const cleaned = hash.replace(/^#\/?/, "").trim();
  const [section, subId] = cleaned.split("/");

  if (section === "learn" || (section === "overview" && subId === "syllabus"))
    return { page: "learn" };
  if (section === "guide" || section === "stages") {
    const valid = lessons.find((c) => c.id === subId);
    return {
      page: "guide",
      id: valid ? valid.id : lessons[0].id,
    };
  }

  if (section === "deep-dives") {
    return { page: "deep-dives", id: subId || "four-granularities" };
  }
  if (section === "reference") return { page: "reference" };
  if (section === "architecture") {
    return { page: "architecture" };
  }

  return { page: "overview" };
}

const NAV_ITEMS: Array<{
  page: RouteState["page"];
  href: string;
  label: string;
}> = [
  { page: "overview", href: "#/overview/features", label: "Features" },
  { page: "learn", href: "#/learn", label: "Learn" },
  { page: "architecture", href: "#/architecture", label: "Architecture" },
  { page: "reference", href: "#/reference", label: "Reference" },
];

class PageBoundary extends Component<{ children: ReactNode }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <section role="alert" className="page-error">
        <h1>Rath couldn’t load this page</h1>
        <p>Check your connection and try loading the page again.</p>
        <button
          type="button"
          className="btn-primary"
          onClick={() => location.reload()}
        >
          Reload page
        </button>
        <a href="#/learn">Browse lessons</a>
      </section>
    );
  }
}

export function App() {
  const [route, setRoute] = useState<RouteState>(() =>
    parseHash(window.location.hash),
  );

  useEffect(() => {
    const onHashChange = () => {
      setRoute(parseHash(window.location.hash));
      window.scrollTo({ top: 0, behavior: "instant" });
    };
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  useEffect(() => {
    const section = location.hash.split("/")[route.page === "guide" ? 3 : 2];
    const title =
      route.page === "guide"
        ? lessons.find((l) => l.id === route.id)?.title
        : route.page === "overview"
          ? "Open-source coding agent"
          : route.page === "learn"
            ? "Build a coding agent in Python"
            : route.page === "architecture"
              ? "Architecture"
              : "Reference";
    document.title = title + " | Rath";
    if (section === "syllabus" || section === "features")
      document.getElementById(section)?.scrollIntoView({ behavior: "instant" });
  }, [route]);

  const navigate = (nextHash: string) => {
    if (window.location.hash === nextHash) {
      setRoute(parseHash(nextHash));
      window.scrollTo({ top: 0, behavior: "instant" });
      return;
    }
    window.location.hash = nextHash;
  };

  return (
    <>
      <a
        className="skip-link"
        href="#main"
        onClick={(event) => {
          event.preventDefault();
          document.getElementById("main")?.focus();
        }}
      >
        Skip to content
      </a>
      <header className="site-header">
        <div className="site-header-inner">
          <a
            href="#/overview"
            className="brand"
            onClick={(e) => {
              e.preventDefault();
              navigate("#/overview");
            }}
          >
            <img
              src="./brand/rath-white.svg"
              alt="Rath"
              width="68"
              height="24"
            />
          </a>

          <nav className="site-nav" aria-label="Primary">
            {NAV_ITEMS.map((item) => (
              <a
                key={item.page}
                href={item.href}
                className="nav-link"
                data-active={
                  (route.page === item.page &&
                    (route.page !== "overview" ||
                      location.hash.endsWith("/features"))) ||
                  (item.page === "learn" && route.page === "guide") ||
                  (item.page === "reference" && route.page === "deep-dives")
                }
                onClick={(e) => {
                  e.preventDefault();
                  navigate(item.href);
                }}
              >
                {item.label}
              </a>
            ))}
          </nav>

          <a
            className="header-repo-link"
            href={REPO_URL}
            target="_blank"
            rel="noreferrer"
            aria-label="Open Rath repository on GitHub"
          >
            <Github size={17} /> GitHub
            <ArrowUpRight size={13} strokeWidth={1.7} aria-hidden="true" />
          </a>
        </div>
      </header>

      <main
        id="main"
        tabIndex={-1}
        className={route.page === "overview" ? "home-shell" : "page-shell"}
      >
        <PageBoundary key={route.page}>
          <Suspense
            fallback={
              <p className="loading" role="status">
                Loading{" "}
                {route.page === "guide"
                  ? "lesson"
                  : route.page === "deep-dives"
                    ? "deep dive"
                    : route.page}
                …
              </p>
            }
          >
            {route.page === "reference" && (
              <ReferencePage section={location.hash.split("/")[2]} />
            )}
            {route.page === "overview" && <OverviewPage />}
            {route.page === "learn" && <LearnPage />}
            {route.page === "guide" && (
              <StagesPage
                selectedId={route.id}
                key={route.id}
                section={location.hash.split("/")[3]}
              />
            )}
            {route.page === "deep-dives" && (
              <DeepDivesPage
                selectedId={route.id}
                key={route.id}
                onSelectChapter={(id) => navigate(`#/deep-dives/${id}`)}
              />
            )}
            {route.page === "architecture" && <ArchitecturePage />}
          </Suspense>
        </PageBoundary>
      </main>

      <footer className="site-footer">
        <div className="site-footer-inner">
          <span className="footer-brand">
            <img
              src="./brand/rath-mark-white.svg"
              alt="Rath"
              width="24"
              height="24"
            />
            Open-source coding agent for the terminal
          </span>
          <span className="mono">
            <a href={REPO_URL} target="_blank" rel="noreferrer">
              UltraInstinct21/rath-cli
            </a>
          </span>
        </div>
      </footer>
    </>
  );
}

export default App;
