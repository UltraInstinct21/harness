import { useState } from "react";

const pieces = ["return", " a", " +", " b"];
const reply = pieces.join("");
const wire = "data: return a + b\r\n\r\n";
const frames: {
  choices?: { delta: { role?: string; content?: string } }[];
  usage?: { output_tokens: number };
}[] = [
  { choices: [{ delta: { role: "assistant" } }] },
  { choices: [{ delta: { content: "return" } }] },
  { usage: { output_tokens: 4 } },
];

function Choices({
  items,
  value,
  select,
}: {
  items: string[];
  value: number;
  select: (n: number) => void;
}) {
  return (
    <div className="choices">
      {items.map((label, i) => (
        <button
          key={label}
          aria-pressed={i === value}
          onClick={() => select(i)}
        >
          {label}
        </button>
      ))}
    </div>
  );
}

function Frame({ name, children }: { name: string; children: string }) {
  return (
    <div className="output">
      <span>{name}</span>
      <pre>{children}</pre>
    </div>
  );
}

function simulate(
  index: number,
  choice: number,
  step: number,
  toggle: boolean,
) {
  const text = pieces.slice(0, step).join("");
  switch (index) {
    case 0:
      return [
        ["Incoming delta", JSON.stringify(pieces[step - 1])],
        [
          "Terminal",
          choice && step < pieces.length ? "Waiting for the full reply…" : text,
        ],
      ];
    case 1: {
      const prior =
        "You     Fix add(2, 3). It returns a - b.\nModel   Change it to return a + b.\n";
      return [
        [
          "Sent to the model",
          (choice ? prior : "") + "You     What should it return?",
        ],
        [
          "Example reply",
          choice ? "2 + 3 gives 5." : "Which function do you mean?",
        ],
      ];
    }
    case 2: {
      const frame = frames[choice];
      return [
        ["Saved event", "data: " + JSON.stringify(frame)],
        [
          "Parser result",
          frame.choices?.[0].delta.content ?? "None  ·  No text to print",
        ],
      ];
    }
    case 3:
      return [
        ["Client yields", pieces.map((p) => JSON.stringify(p)).join("  ")],
        [
          choice ? "Test" : "Terminal",
          choice
            ? 'assert "".join(chunks) == "return a + b"\n' +
              (reply === "return a + b" ? "Passed" : "Failed")
            : reply,
        ],
      ];
    case 4: {
      const chunks = [wire.slice(0, step), wire.slice(step)];
      let buffer = "";
      const reads = chunks.map((chunk, i) => {
        buffer += chunk;
        const end = buffer.indexOf("\r\n\r\n");
        const event =
          end < 0 ? "Waiting for the blank line" : buffer.slice(6, end);
        return ["Read " + (i + 1), JSON.stringify(chunk) + "\n→ " + event];
      });
      return reads;
    }
    case 5: {
      const open = { choices: [{ delta: { content: reply } }] };
      const other = {
        type: "content_block_delta",
        delta: { type: "text_delta", text: reply },
      };
      const frame = choice ? other : open;
      const content =
        "choices" in frame
          ? frame.choices[0].delta.content
          : toggle
            ? frame.delta.text
            : "";
      return [
        ["Wire format · simplified", JSON.stringify(frame)],
        ["Terminal", content || "No text found at choices[0].delta.content"],
      ];
    }
    case 6: {
      const args = ['{"pa', 'th":"maths', '.py"}'].slice(0, step).join("");
      return [
        ["read_file · call 7", args],
        [
          "Result",
          step < 3
            ? "Waiting for more arguments…"
            : "call 7  →  " +
              JSON.parse(args).path +
              "\n" +
              "def add(a, b): return a - b",
        ],
      ];
    }
    case 7: {
      const turns = Array.from({ length: step }, (_, i) =>
        i === 0 || choice
          ? "Read maths.py  →  return a - b"
          : "Suggest return a + b",
      ).slice(0, choice ? step : 2);
      return [
        ["Model turns", turns.map((t, i) => i + 1 + ". " + t).join("\n")],
        [
          "Stop reason",
          turns.length === 2 && !choice
            ? "Completed with an answer"
            : "Turn limit reached",
        ],
      ];
    }
    case 8: {
      const result = choice ? 2 + 3 : 2 - 3;
      return [
        [
          "maths.py",
          "def add(a, b):\n    return a " + (choice ? "+" : "-") + " b",
        ],
        [
          "assert add(2, 3) == 5",
          result === 5 ? "Passed  ·  got 5" : "Failed  ·  got " + result,
        ],
      ];
    }
    case 9: {
      const message = "The test passes.";
      const events = [
        { type: "text_delta", text: message },
        { type: "run_completed", stop_reason: "completed" },
      ];
      return [
        [
          "Output · simplified",
          choice ? events.map((e) => JSON.stringify(e)).join("\n") : message,
        ],
      ];
    }
    case 10: {
      const answers = [
        "Change subtraction to addition.",
        "Check the test expectation first.",
      ];
      return [
        [
          "Saved tree",
          "Why does add(2, 3) fail?\n├─ A  Fix the function" +
            (!choice ? "  ←" : "") +
            "\n└─ B  Inspect the test" +
            (choice ? "  ←" : ""),
        ],
        [
          "Restored conversation",
          "You     Why does add(2, 3) fail?\nModel   " + answers[choice],
        ],
        ["Shared file · maths.py", "def add(a, b): return a + b"],
      ];
    }
    case 11: {
      // Measured with the offline ContextBuilder example in the context deep dive.
      const reserve = reservations[choice];
      const budget = 1024 - reserve;
      const result = [
        "730 tokens · Full history fits below the trigger.",
        "234 tokens · The original fits, but crosses 85%.",
        "234 tokens · The original exceeds the input budget.",
        "No request sent · Even the latest question cannot fit.",
      ][choice];
      return [
        ["Input budget", `1,024 − ${reserve} reserved = ${budget} tokens`],
        ["Saved branch · 730 estimated input tokens",
          "1  Keep add(a, b) compatible.\n2  Inspection log (270 results)\n3  Which test verifies add(2, 3)?"],
        ["Next request · estimated", result + (choice === 0
          ? "\nSend all three messages."
          : choice === 3 ? "\nTry a smaller reply reservation."
          : "\nSummary of 1 + 2, then question 3 verbatim.")],
      ];
    }
    case 12: {
      const project = choice === 0 ? "unrestricted" : "read_only";
      const mode = ["ask", "read_only", "workspace", "ask"][choice];
      const source = ["User TOML", "Project TOML", "Environment", "CLI"][choice];
      const layers = [
        "Default       workspace",
        "User TOML     ask",
        "Project TOML  " + project + (choice === 0 ? " (ignored)" : ""),
      ];
      if (choice >= 2) layers.push("Environment   PERMISSION_MODE=workspace");
      if (choice === 3) layers.push("CLI           --permission-mode ask");
      return [
        ["Permission layers · lowest to highest", layers.join("\n")],
        ["Interactive edit_file · no tool overrides",
          source + " wins → " + mode + "\n" +
          (mode === "ask" ? "Ask before editing" : mode === "read_only" ? "Deny the edit" : "Allow the edit")],
        ["Independent budget setting", "Project TOML → max_turns = 8"],
      ];
    }
    case 13: {
      const rejected = choice !== 0;
      const decision = ["Allow the request", "Reject · Edit the template instead", "Hook raised an error → reject"][choice];
      const policy = rejected ? "Skipped · the hook stopped the call"
        : toggle ? "read_only → deny" : "workspace → allow";
      return [
        ["Proposed edit · generated/maths.py", "- return a - b\n+ return a + b"],
        ["Before tool execution", decision],
        ["Permission check", policy],
        ["Simulated file", rejected || toggle ? "Unchanged · return a - b" : "Edited · return a + b"],
      ];
    }
    case 14: {
      const server = ["", "docs", "archive"][choice];
      const name = server ? `mcp__${server}__read_file` : "read_file";
      return [
        ["Model requests", `${name} · maths.md`],
        ["Permission check", `${toggle ? "read_only" : "workspace"} → ${!server ? "allow" : toggle ? "deny" : "ask"}`],
        ["Where the request goes", !server ? "Local reader → workspace/maths.md"
          : toggle ? "Stopped before tools/call"
          : `Waiting for approval → ${server} server would receive read_file`],
      ];
    }
    case 15: {
      const remembered = choice === 1 && !toggle;
      return [
        ["Session A · edit_file on template.py", "ask → session/request_permission"],
        ["Editor reply → Rath decision", [
          "allow_once → allow this edit",
          "allow_always → allow edit_file for session A",
          "reject_once → deny this edit",
        ][choice]],
        [(toggle ? "Session B" : "Session A") + " · edit_file on test_maths.py",
          remembered ? "Proceed with the session grant" : "Ask the editor for approval"],
      ];
    }
    case 16:
      return [
        ["First read · maths.py", "0–80 ms"],
        ["Between reads", ["No action", "edit_file · 80–100 ms", "Wait for approval, then run the tool"][choice]],
        ["Second read · test_maths.py", ["0–30 ms", "100–130 ms", "Starts after the approved action finishes"][choice]],
        ["Total time", ["80 ms · overlapping reads", "130 ms · sequential", "110 ms + approval and tool time"][choice]],
      ];
    case 17:
      return [
        ["Saved with /connect", choice === 2 ? "Missing" : "Personal key"],
        ["Shell environment", choice === 1 ? "CI key" : "Unset"],
        ["Credential used", ["Personal key", "CI key · saved key unchanged", "None · connect a provider first"][choice]],
      ];
  }
  throw new Error("Unknown experiment");
}

const reservations = [128, 192, 384, 1000];
const controls = [
  ["Stream", "Wait for completion"],
  ["Question only", "Include history"],
  ["Role", "Text", "Usage"],
  ["Terminal", "Test"],
  [],
  ["OpenAI", "Anthropic"],
  [],
  ["Answer after reading", "Repeat request"],
  ["Deny edit", "Approve once"],
  ["Human", "JSONL"],
  ["Branch A", "Branch B"],
  reservations.map(n => `${n} tokens`),
  ["Project asks for more", "Tighten policy", "Add environment", "Add CLI flag"],
  ["Allow", "Reject", "Hook fails"],
  ["Checkout", "Docs server", "Archive server"],
  ["Allow once", "Allow for session", "Deny"],
  ["Two reads", "Edit between", "Approval between"],
  ["Saved only", "Both sources", "Neither"],
];

export function Experiment({ index }: { index: number }) {
  const [choice, select] = useState(0);
  const [step, setStep] = useState(index === 4 ? wire.length - 1 : 1);
  const [toggle, setToggle] = useState(false);
  const max = index === 0 ? pieces.length : 3;
  return (
    <section className="experiment" aria-label="Offline experiment">
      <div className="lab-bar">
        {index === 11 && <strong>Reserve for reply</strong>}
        <Choices
          items={controls[index]}
          value={choice}
          select={(n) => {
            select(n);
            if (index === 0) setStep(1);
          }}
        />
        {[13, 14, 15].includes(index) && (
          <label>
            <input type="checkbox" checked={toggle} onChange={e => setToggle(e.target.checked)} />{" "}
            {index === 15 ? "New session for second edit" : "Read-only mode"}
          </label>
        )}
        {index === 5 && (
          <label>
            <input
              type="checkbox"
              checked={toggle}
              onChange={(e) => setToggle(e.target.checked)}
            />{" "}
            Translate events
          </label>
        )}
        {[0, 6].includes(index) && (
          <button
            className="advance"
            onClick={() => setStep(step === max ? 1 : step + 1)}
          >
            {step === max ? "Replay" : "Next fragment"} · {step}/{max}
          </button>
        )}
        {[4, 7].includes(index) && (
          <label className="slider">
            {index === 4 ? "Split after character" : "Turn limit"} {step}
            <input
              type="range"
              min="1"
              max={index === 4 ? wire.length - 1 : 3}
              value={step}
              onChange={(e) => setStep(Number(e.target.value))}
            />
          </label>
        )}
      </div>
      {index === 16 && choice < 2 && (
        <div className="timeline" key={choice} aria-hidden="true">
          <div style={{width:"61.54%"}}>Read · 80 ms</div>
          {choice === 1 && <div style={{marginLeft:"61.54%",width:"15.38%"}}>Edit</div>}
          <div style={{marginLeft:choice === 1 ? "76.92%" : 0,width:"23.08%"}}>30 ms</div>
        </div>
      )}
      <div aria-live="polite">
        {simulate(index, choice, step, toggle).map(([label, value]) => (
          <Frame key={label} name={label}>
            {value}
          </Frame>
        ))}
      </div>
    </section>
  );
}
