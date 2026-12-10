import { useEffect, useState } from "react";
import {
  BookOpen,
  Compass,
  ExternalLink,
  Layers,
  Moon,
  Sun,
  Terminal,
} from "lucide-react";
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
            <span className="brand-meta">engineering notes</span>
          </a>

          <nav className="site-nav" aria-label="Primary">
            <a
              href="#/overview"
              className="nav-link"
              data-active={route.page === "overview"}
              onClick={(e) => {
                e.preventDefault();
                navigate("#/overview");
              }}
            >
              <Terminal size={14} strokeWidth={1.6} aria-hidden="true" />
              Overview
            </a>
            <a
              href="#/guide"
              className="nav-link"
              data-active={route.page === "guide"}
              onClick={(e) => {
                e.preventDefault();
                navigate("#/guide");
              }}
            >
              <Compass size={14} strokeWidth={1.6} aria-hidden="true" />
              Build Guide
            </a>
            <a
              href="#/deep-dives"
              className="nav-link"
              data-active={route.page === "deep-dives"}
              onClick={(e) => {
                e.preventDefault();
                navigate("#/deep-dives");
              }}
            >
              <BookOpen size={14} strokeWidth={1.6} aria-hidden="true" />
              Deep Dives
            </a>
            <a
              href="#/architecture"
              className="nav-link"
              data-active={route.page === "architecture"}
              onClick={(e) => {
                e.preventDefault();
                navigate("#/architecture");
              }}
            >
              <Layers size={14} strokeWidth={1.6} aria-hidden="true" />
              Architecture
            </a>
          </nav>

          <div className="header-actions">
            <a
              className="icon-btn"
              href={REPO_URL}
              target="_blank"
              rel="noreferrer"
              aria-label="Open harness repository on GitHub"
            >
              GitHub
              <ExternalLink size={13} strokeWidth={1.6} aria-hidden="true" />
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
          <span>
            harness: building a Python agent harness from first principles.
          </span>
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
