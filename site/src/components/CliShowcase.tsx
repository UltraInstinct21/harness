import { useEffect, useRef, useState } from "react";
import * as Tabs from "@radix-ui/react-tabs";
import cliApprovalImg from "../assets/cli/cli-inline-approval.png";
import cliDiffImg from "../assets/cli/cli-unified-diff.png";
import cliShellImg from "../assets/cli/cli-shell-verify.png";
import cliSlashImg from "../assets/cli/cli-slash-commands.png";

interface CliShot {
  id: string;
  step: string;
  label: string;
  src: string;
  alt: string;
  caption: string;
}

const CYCLE_INTERVAL_MS = 4500;
const SWIPE_THRESHOLD_PX = 40;

const CLI_SHOTS: CliShot[] = [
  {
    id: "approval",
    step: "01",
    label: "Inline approval",
    src: cliApprovalImg,
    alt: "Interactive harness TUI reading stats.py, explaining an off-by-one bug, and pausing an edit_file call with an inline allow [y/s/n] approval prompt",
    caption:
      "After inspecting stats.py with read_file, the agent proposes an edit_file patch and suspends on an inline asyncio.Future approval prompt in the pinned bottom bar.",
  },
  {
    id: "diff",
    step: "02",
    label: "Unified diff",
    src: cliDiffImg,
    alt: "Interactive harness TUI displaying a monochrome unified diff for stats.py after approving edit_file along with turn token usage",
    caption:
      "Pressing y executes the atomic workspace edit and renders a monochrome unified diff alongside per-turn and cumulative token usage.",
  },
  {
    id: "verify",
    step: "03",
    label: "Shell verify",
    src: cliShellImg,
    alt: "Interactive harness TUI executing python3 test_stats.py through the approved shell tool and reporting all 2 tests passed",
    caption:
      "Running the test suite through the approved shell tool verifies the fix inside the workspace and updates the live status bar.",
  },
  {
    id: "slash",
    step: "04",
    label: "Slash commands",
    src: cliSlashImg,
    alt: "Interactive harness TUI showing the floating Prompt Toolkit slash-command completion menu and inline auto-suggestion above the pinned input bar",
    caption:
      "Typing / opens the floating Prompt Toolkit completion menu with inline auto-suggestions to inspect tools, switch models, or change permission modes.",
  },
];

export function CliShowcase() {
  const [activeId, setActiveId] = useState(CLI_SHOTS[0].id);
  const [paused, setPaused] = useState(false);
  const touchStartX = useRef<number | null>(null);

  const activeIndex = Math.max(
    0,
    CLI_SHOTS.findIndex((shot) => shot.id === activeId)
  );
  const activeShot = CLI_SHOTS[activeIndex];

  useEffect(() => {
    if (paused) return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;

    const timer = window.setInterval(() => {
      setActiveId((current) => {
        const idx = CLI_SHOTS.findIndex((shot) => shot.id === current);
        const nextIdx = (idx + 1) % CLI_SHOTS.length;
        return CLI_SHOTS[nextIdx].id;
      });
    }, CYCLE_INTERVAL_MS);

    return () => window.clearInterval(timer);
  }, [paused, activeId]);

  const stepBy = (delta: number) => {
    const nextIdx =
      (activeIndex + delta + CLI_SHOTS.length) % CLI_SHOTS.length;
    setActiveId(CLI_SHOTS[nextIdx].id);
  };

  return (
    <section
      className="cli-showcase"
      aria-label="Interactive CLI walkthrough"
      onMouseEnter={() => setPaused(true)}
      onMouseLeave={() => setPaused(false)}
      onFocus={() => setPaused(true)}
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget)) {
          setPaused(false);
        }
      }}
    >
      <div className="cli-showcase-head">
        <h2 className="section-heading first">See the harness running live</h2>
      </div>

      <Tabs.Root
        value={activeId}
        onValueChange={setActiveId}
        className="cli-tabs"
      >
        <Tabs.List className="cli-tabs-list" aria-label="Interactive CLI steps">
          {CLI_SHOTS.map((shot) => (
            <Tabs.Trigger
              key={shot.id}
              value={shot.id}
              className="cli-tab-trigger"
            >
              <span className="cli-tab-step mono tabular">{shot.step}</span>
              <span>{shot.label}</span>
            </Tabs.Trigger>
          ))}
        </Tabs.List>

        <figure className="cli-figure">
          <div
            className="cli-image-frame"
            onTouchStart={(e) => {
              touchStartX.current = e.touches[0]?.clientX ?? null;
              setPaused(true);
            }}
            onTouchEnd={(e) => {
              const startX = touchStartX.current;
              const endX = e.changedTouches[0]?.clientX ?? null;
              touchStartX.current = null;
              if (startX !== null && endX !== null) {
                const diff = startX - endX;
                if (Math.abs(diff) >= SWIPE_THRESHOLD_PX) {
                  stepBy(diff > 0 ? 1 : -1);
                }
              }
              setPaused(false);
            }}
          >
            <div
              className="cli-carousel-track"
              style={{
                transform: `translate3d(-${activeIndex * 100}%, 0, 0)`,
              }}
            >
              {CLI_SHOTS.map((shot, idx) => (
                <div
                  key={shot.id}
                  className="cli-slide"
                  aria-hidden={idx !== activeIndex}
                >
                  <img
                    src={shot.src}
                    alt={shot.alt}
                    width={1808}
                    height={1248}
                    draggable={false}
                  />
                </div>
              ))}
            </div>
          </div>

          <figcaption
            key={activeShot.id}
            className="cli-caption"
            aria-live="polite"
          >
            {activeShot.caption}
          </figcaption>
        </figure>
      </Tabs.Root>
    </section>
  );
}
