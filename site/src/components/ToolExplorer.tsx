import { useState } from "react";

const tools = [
  ["list_dir", "read", "Inspect the project layout before guessing a path. Depth ranges from 1 to 4.", { path: ".", depth: 2 }],
  ["glob", "read", "Find files by name when you know the pattern but not the directory.", { pattern: "**/test_*.py" }],
  ["grep", "read", "Find the definition by content. Use literal for exact text or a regular expression for variations.", { pattern: "def add(", literal: true, glob: "*.py" }],
  ["read_file", "read", "Read just the relevant lines to save context. Both line numbers are inclusive and start at 1.", { path: "maths.py", start_line: 1, end_line: 12 }],
  ["edit_file", "write", "Replace a specific fragment. Ambiguous matches fail unless replace_all is set. An edits array can apply several changes in one write.", { path: "maths.py", old_text: "return a - b", new_text: "return a + b" }],
  ["write_file", "write", "Create a file or replace its entire contents. Prefer edit_file for a small change to an existing file.", { path: "test_maths.py", content: "from maths import add\\n\\ndef test_add():\\n    assert add(2, 3) == 5" }],
  ["move_file", "write", "Rename or move a path. Replacing an existing destination requires overwrite.", { source: "test_maths.py", destination: "tests/test_maths.py" }],
  ["delete_file", "write", "Remove a file or directory. Deleting a non-empty directory requires recursive to be true.", { path: "scratch.txt" }],
  ["shell", "external", "Verify the change by running a test. Commands inherit your operating system permissions and can reach outside the workspace.", { command: "uv run pytest -q", timeout: 30 }],
  ["web_fetch", "external", "Retrieve a URL as Markdown, text or raw content. This sends a network request. Private hosts are blocked by default.", { url: "https://docs.pytest.org/", format: "markdown" }],
  ["todo_write", "read", "Replace the entire checklist. Supply every task you want to keep, each with a unique ID.", { todos: [{ id: "1", content: "Verify the fix", status: "in_progress" }] }],
  ["load_skill", "read", "Load a discovered skill by name. Available when the CLI finds at least one skill. The instructions guide the model without granting permissions.", { name: "review" }],
  ["ask_user", "read", "Pause for clarification. In a library integration, supply a question handler to register this tool.", { question: "Which tests should I run?", options: ["Focused tests", "Full suite"] }],
] as const;

const policies = {
  read_only: { read: "Allow", write: "Deny", external: "Deny" },
  ask: { read: "Allow", write: "Ask", external: "Ask" },
  workspace: { read: "Allow", write: "Allow", external: "Ask" },
  unrestricted: { read: "Allow", write: "Allow", external: "Allow" },
};

export function ToolExplorer() {
  const [index, setIndex] = useState(4);
  const [mode, setMode] = useState<keyof typeof policies>("workspace");
  const [name, group, description, args] = tools[index];
  const decision = policies[mode][group];
  const headless = name === "ask_user" ? "Unavailable" : decision === "Ask" ? "Deny" : decision;

  return (
    <section className="experiment" aria-label="Tool permissions">
      <div className="lab-bar">
        <label>Tool{" "}
          <select value={index} onChange={e => setIndex(Number(e.target.value))}>
            {tools.map(([tool], i) => <option value={i} key={tool}>{tool}</option>)}
          </select>
        </label>
        <label>Mode{" "}
          <select value={mode} onChange={e => setMode(e.target.value as keyof typeof policies)}>
            {Object.keys(policies).map(m => <option key={m}>{m}</option>)}
          </select>
        </label>
      </div>
      <div aria-live="polite">
        <div className="output">
          <p>{description}</p>
          <span>Example arguments · simulation only</span>
          <pre>{JSON.stringify(args, null, 2)}</pre>
        </div>
        <div className="output">
          <span>Default policy before session approvals</span>
          <pre>Interactive · {decision}{"\n"}Headless    · {headless}</pre>
        </div>
      </div>
    </section>
  );
}
