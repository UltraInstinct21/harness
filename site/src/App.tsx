import { useEffect, useState } from "react";
import { ArrowUpRight, Moon, Sun } from "lucide-react";
import { DEEP_DIVES } from "./data/deepDives";
import { BUILD_CHAPTERS, REPO_URL } from "./data/stages";
import { ArchitecturePage } from "./components/ArchitecturePage";
import { DeepDivesPage } from "./components/DeepDivesPage";
import { OverviewPage } from "./components/OverviewPage";
import { StagesPage } from "./components/StagesPage";

type RouteState =
  | { page: "overview" }
  | { page: "guide"; id: string }
  | { page: "deep-dives"; id: string }
  | { page: "architecture" };

function parseHash(hash: string): RouteState {
  const cleaned = hash.replace(/^#\/?/, "").trim();
  const [section, subId] = cleaned.split("/");

  if (section === "guide" || section === "stages") {
    const valid = BUILD_CHAPTERS.find((c) => c.id === subId);
    return {
      page: "guide",
      id: valid ? valid.id : BUILD_CHAPTERS[0].id,
    };
  }

  if (section === "deep-dives") {
    const valid = DEEP_DIVES.find((d) => d.id === subId);
    return {
      page: "deep-dives",
      id: valid ? valid.id : DEEP_DIVES[0].id,
    };
  }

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
  { page: "overview", href: "#/overview", label: "Overview" },
  { page: "guide", href: "#/guide", label: "Build Guide" },
  { page: "deep-dives", href: "#/deep-dives", label: "Deep Dives" },
  { page: "architecture", href: "#/architecture", label: "Architecture" },
];

export function App() {
  const [route, setRoute] = useState<RouteState>(() =>
    parseHash(window.location.hash)
  );
  const [theme, setTheme] = useState<"light" | "dark">(() => {
    const saved = window.localStorage.getItem("harness-site-theme");
    return saved === "dark" ? "dark" : "light";
  });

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
            <span className="brand-mark" aria-hidden="true">
              h
            </span>
            <span>harness</span>
          </a>

          <nav className="site-nav" aria-label="Primary">
            {NAV_ITEMS.map((item) => (
              <a
                key={item.page}
                href={item.href}
                className="nav-link"
                data-active={route.page === item.page}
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
              aria-label="Open harness repository on GitHub"
            >
              GitHub
              <ArrowUpRight size={13} strokeWidth={1.7} aria-hidden="true" />
            </a>
            <button
              type="button"
              className="icon-btn square"
              onClick={() => setTheme((t) => (t === "light" ? "dark" : "light"))}
              aria-label={
                theme === "light" ? "Switch to dark theme" : "Switch to light theme"
              }
              title={
                theme === "light" ? "Switch to dark theme" : "Switch to light theme"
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
        {route.page === "overview" && (
          <OverviewPage theme={theme} onNavigate={navigate} />
        )}
        {route.page === "guide" && (
          <StagesPage
            selectedId={route.id}
            theme={theme}
            onSelectStage={(id) => navigate(`#/guide/${id}`)}
            onOpenDeepDive={(id) => navigate(`#/deep-dives/${id}`)}
          />
        )}
        {route.page === "deep-dives" && (
          <DeepDivesPage
            selectedId={route.id}
            theme={theme}
            onSelectChapter={(id) => navigate(`#/deep-dives/${id}`)}
          />
        )}
        {route.page === "architecture" && (
          <ArchitecturePage onNavigate={navigate} />
        )}
      </main>

      <footer className="site-footer">
        <div className="site-footer-inner">
          <span>harness: building an LLM agent harness from first principles.</span>
          <span className="mono">
            <a href={REPO_URL} target="_blank" rel="noreferrer">
              UltraInstinct21/harness
            </a>
          </span>
        </div>
      </footer>
    </>
  );
}

export default App;
