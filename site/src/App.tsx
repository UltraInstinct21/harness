import { lazy, Suspense, useEffect, useState } from "react";
import { ArrowUpRight, Moon, Sun } from "lucide-react";
import { REPO_URL, lessons } from "./data/lessons";
import { OverviewPage } from "./components/OverviewPage";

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
  | { page: "reference" }
  | { page: "guide"; id: string }
  | { page: "deep-dives"; id: string }
  | { page: "architecture" };

function parseHash(hash: string): RouteState {
  const cleaned = hash.replace(/^#\/?/, "").trim();
  const [section, subId] = cleaned.split("/");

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
  { page: "overview", href: "#/overview", label: "Home" },
  { page: "guide", href: "#/guide", label: "Learn" },
  { page: "reference", href: "#/reference", label: "Reference" },
];

export function App() {
  const [route, setRoute] = useState<RouteState>(() =>
    parseHash(window.location.hash),
  );
  const [theme, setTheme] = useState<"light" | "dark">(() => {
    const saved = window.localStorage.getItem("harness-site-theme");
    return saved === "dark" ? "dark" : "light";
  });
  const logoSuffix = theme === "dark" ? "-white" : "";

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    window.localStorage.setItem("harness-site-theme", theme);
  }, [theme]);

  useEffect(() => {
    const onHashChange = () => {
      setRoute(parseHash(window.location.hash));
      window.scrollTo({ top: 0, behavior: "instant" });
    };
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  useEffect(() => {
    const section = location.hash.split("/")[route.page === "overview" ? 2 : 3];
    const title =
      route.page === "guide"
        ? lessons.find((l) => l.id === route.id)?.title
        : route.page === "overview"
          ? "Build a coding agent in Python"
          : route.page === "architecture"
            ? "Architecture"
            : "Reference";
    document.title = title + " | Rath";
    if (section === "syllabus")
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
              src={`./brand/rath${logoSuffix}.svg`}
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
                  route.page === item.page ||
                  (item.page === "reference" &&
                    ["deep-dives", "architecture"].includes(route.page))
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

          <div className="header-actions">
            <a
              className="header-repo-link"
              href={REPO_URL}
              target="_blank"
              rel="noreferrer"
              aria-label="Open Rath repository on GitHub"
            >
              GitHub
              <ArrowUpRight size={13} strokeWidth={1.7} aria-hidden="true" />
            </a>
            <button
              type="button"
              className="icon-btn square"
              onClick={() =>
                setTheme((t) => (t === "light" ? "dark" : "light"))
              }
              aria-label={
                theme === "light"
                  ? "Switch to dark theme"
                  : "Switch to light theme"
              }
              title={
                theme === "light"
                  ? "Switch to dark theme"
                  : "Switch to light theme"
              }
            >
              {theme === "light" ? (
                <Moon size={15} strokeWidth={1.6} aria-hidden="true" />
              ) : (
                <Sun size={15} strokeWidth={1.6} aria-hidden="true" />
              )}
            </button>
          </div>
        </div>
      </header>

      <main className="page-shell">
        <Suspense fallback={<p>Loading…</p>}>
          {route.page === "reference" && <ReferencePage theme={theme} />}
          {route.page === "overview" && <OverviewPage />}
          {route.page === "guide" && (
            <StagesPage
              selectedId={route.id}
              theme={theme}
              key={route.id}
              section={location.hash.split("/")[3]}
            />
          )}
          {route.page === "deep-dives" && (
            <DeepDivesPage
              selectedId={route.id}
              theme={theme}
              key={route.id}
              onSelectChapter={(id) => navigate(`#/deep-dives/${id}`)}
            />
          )}
          {route.page === "architecture" && (
            <ArchitecturePage onNavigate={navigate} />
          )}
        </Suspense>
      </main>

      <footer className="site-footer">
        <div className="site-footer-inner">
          <span className="footer-brand">
            <img
              src={`./brand/rath-mark${logoSuffix}.svg`}
              alt="Rath"
              width="24"
              height="24"
            />
            You steer. Intelligence drives.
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
