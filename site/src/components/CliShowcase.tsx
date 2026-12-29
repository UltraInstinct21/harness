import { useRef, useState } from "react";
import { ArrowLeft, ArrowRight, Maximize2, X } from "lucide-react";
import { guideLink } from "../data/lessons";
import plan from "../assets/cli/rath-plan.png";
import edit from "../assets/cli/rath-edit.png";
import result from "../assets/cli/rath-result.png";
import verify from "../assets/cli/rath-verify.png";
import connect from "../assets/cli/rath-connect.png";

const shots = [
  {
    title: "Find the failing case",
    src: plan,
    alt: "Rath reads shipping.py and its tests, then shows a three-step checklist with the threshold fix in progress.",
    body: (
      <>
        A store offers free shipping on orders of $50 or more, but a $50 order
        still gets charged. Rath checks the rule against its tests. Press{" "}
        <kbd>Ctrl+T</kbd> to see the plan for fixing it.
      </>
    ),
    href: "#/reference/terminal",
    link: "Terminal shortcuts",
  },
  {
    title: "Review the patch",
    src: edit,
    alt: "The approval prompt shows a proposed change from total > 50 to total >= 50.",
    body: (
      <>
        The strict comparison excludes exactly $50. In <code>ask</code> mode,
        you see the one-line change before it reaches disk. Here we approve just
        this edit.
      </>
    ),
    href: guideLink(8),
    link: "Try the permission simulator",
  },
  {
    title: "Follow tool calls",
    src: result,
    alt: "The session shows one line changed, a successful shell command and three completed tasks.",
    body: (
      <>
        Rath records each action separately. Select a tool with <kbd>Alt+↑</kbd>{" "}
        or <kbd>Alt+↓</kbd> to inspect its inputs and results alongside the
        conversation.
      </>
    ),
    href: guideLink(7),
    link: "Trace the agent loop",
  },
  {
    title: "Verify all three tests",
    src: verify,
    alt: "Expanded shell output shows all three Python unit tests passing, including test_threshold.",
    body: (
      <>
        Did the fix break smaller orders? Press <kbd>Ctrl+F</kbd> on the shell
        call to see the test output. Orders below, at and above $50 now pass.
      </>
    ),
    href: "#/reference/tools",
    link: "Explore the tool reference",
  },
  {
    title: "Connect a provider",
    src: connect,
    alt: "The Connect Provider menu with API key and local llama.cpp options.",
    body: (
      <>
        Use <code>/connect</code> to add a provider or configure a local
        llama.cpp endpoint. Choose the model for your next prompt with{" "}
        <code>/model</code>.
      </>
    ),
    href: "#/reference/providers",
    link: "Set up a provider",
  },
];

export function CliShowcase({ featured = false }: { featured?: boolean }) {
  const [active, setActive] = useState(0);
  const shot = shots[active];
  const [failed, setFailed] = useState<string>();
  const start = useRef<number | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const advance = (delta: number) =>
    setActive((i) => (i + delta + shots.length) % shots.length);
  const note = (
    <>
      <p>{shot.body}</p>
      <a href={shot.href}>
        {shot.link} <ArrowRight size={14} />
      </a>
    </>
  );
  const preview = (
    <figure className="session-preview">
      {failed === shot.src ? (
        <div className="shot-error" role="status">
          <strong>Screenshot unavailable</strong>
          <p>{shot.alt}</p>
          <button type="button" onClick={() => setFailed(undefined)}>
            Retry loading screenshot
          </button>
        </div>
      ) : (
        <button
          type="button"
          className="session-image"
          aria-label={"Enlarge screenshot · " + shot.title}
          onClick={() => dialog.current?.showModal()}
          onTouchStart={(e) => {
            start.current = e.touches[0].clientX;
          }}
          onTouchEnd={(e) => {
            if (start.current === null) return;
            const delta = e.changedTouches[0].clientX - start.current;
            start.current = null;
            if (Math.abs(delta) > 40) advance(delta < 0 ? 1 : -1);
          }}
        >
          <img
            key={shot.src}
            onError={() => setFailed(shot.src)}
            src={shot.src}
            alt={shot.alt}
            width={1694}
            height={1246}
            loading="lazy"
            draggable="false"
          />
          <Maximize2 size={17} aria-hidden="true" />
        </button>
      )}
      <figcaption>
        Rath CLI · Offline demo with scripted model replies
      </figcaption>
      <dialog
        ref={dialog}
        className="session-zoom"
        aria-label={shot.title}
        onClick={(e) => {
          if (e.currentTarget === e.target) dialog.current?.close();
        }}
      >
        <header>
          <strong>{shot.title}</strong>
          <span>Scroll to pan ↔</span>
          <button
            type="button"
            aria-label="Close screenshot"
            onClick={() => dialog.current?.close()}
          >
            <X size={20} />
          </button>
        </header>
        <div
          className="session-pan"
          key={shot.src}
          tabIndex={0}
          role="region"
          aria-label="Enlarged terminal"
        >
          <img src={shot.src} alt={shot.alt} loading="lazy" />
        </div>
      </dialog>
    </figure>
  );
  return (
    <section
      id={featured ? "features" : undefined}
      className={featured ? "session-tour wrap" : "session-tour inline-tour"}
      aria-label="Rath CLI example walkthrough"
    >
      <div className="session-index">
        <h2>Example walkthrough</h2>
        <div className="session-pager">
          <strong aria-live="polite">{shot.title}</strong>
          <button
            type="button"
            aria-label="Previous screenshot"
            onClick={() => advance(-1)}
          >
            <ArrowLeft size={19} />
          </button>
          <span>
            {active + 1} / {shots.length}
          </span>
          <button
            type="button"
            aria-label="Next screenshot"
            onClick={() => advance(1)}
          >
            <ArrowRight size={19} />
          </button>
        </div>
        <div className="session-options">
          {shots.map((item, i) => (
            <div className="session-entry" key={item.title}>
              <button
                type="button"
                aria-pressed={active === i}
                onClick={() => setActive(i)}
              >
                <span>{item.title}</span>
                <ArrowRight size={18} aria-hidden="true" />
              </button>
              {active === i && <div className="session-note">{note}</div>}
            </div>
          ))}
        </div>
      </div>
      {preview}
      <div className="small-note" aria-live="polite">
        {note}
      </div>
    </section>
  );
}
