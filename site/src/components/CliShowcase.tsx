import { useEffect, useState } from "react";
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

        {CLI_SHOTS.map((shot) => (
          <Tabs.Content key={shot.id} value={shot.id} className="cli-tab-panel">
            <figure className="cli-figure">
              <div className="cli-image-frame">
                <img
                  src={shot.src}
                  alt={shot.alt}
                  width={1808}
                  height={1248}
                />
              </div>
              <figcaption className="cli-caption">{shot.caption}</figcaption>
            </figure>
          </Tabs.Content>
        ))}
      </Tabs.Root>
    </section>
  );
}
