import { useState } from "react";
import { Highlight, type PrismTheme } from "prism-react-renderer";
import { Check, ChevronDown, ChevronUp, Copy } from "lucide-react";

const LIGHT_PRISM_THEME: PrismTheme = {
  plain: {
    color: "#111827",
    backgroundColor: "transparent",
  },
  styles: [
    {
      types: ["comment", "prolog", "doctype", "cdata"],
      style: { color: "#6b7280", fontStyle: "italic" },
    },
    {
      types: ["punctuation", "operator"],
      style: { color: "#52525b" },
    },
    {
      types: ["keyword", "builtin", "tag", "selector", "atrule"],
      style: { color: "#1d4ed8", fontWeight: "500" },
    },
    {
      types: ["string", "char", "attr-value", "inserted"],
      style: { color: "#15803d" },
    },
    {
      types: ["number", "boolean", "constant", "symbol"],
      style: { color: "#b45309" },
    },
    {
      types: ["function", "class-name"],
      style: { color: "#0a0a0a", fontWeight: "600" },
    },
    {
      types: ["deleted"],
      style: { color: "#b91c1c" },
    },
  ],
};

const DARK_PRISM_THEME: PrismTheme = {
  plain: {
    color: "#e4e4e7",
    backgroundColor: "transparent",
  },
  styles: [
    {
      types: ["comment", "prolog", "doctype", "cdata"],
      style: { color: "#71717a", fontStyle: "italic" },
    },
    {
      types: ["punctuation", "operator"],
      style: { color: "#a1a1aa" },
    },
    {
      types: ["keyword", "builtin", "tag", "selector", "atrule"],
      style: { color: "#60a5fa", fontWeight: "500" },
    },
    {
      types: ["string", "char", "attr-value", "inserted"],
      style: { color: "#4ade80" },
    },
    {
      types: ["number", "boolean", "constant", "symbol"],
      style: { color: "#fbbf24" },
    },
    {
      types: ["function", "class-name"],
      style: { color: "#ffffff", fontWeight: "600" },
    },
    {
      types: ["deleted"],
      style: { color: "#f87171" },
    },
  ],
};

interface CodeBlockProps {
  title: string;
  code: string;
  language?: "python" | "toml" | "text" | "bash";
  badge?: { label: string; kind: "added" | "modified" | "deleted" | "neutral" };
  theme: "light" | "dark";
  collapsible?: boolean;
  embedded?: boolean;
}

const COLLAPSE_LINE_THRESHOLD = 36;

export function CodeBlock({
  title,
  code,
  language = "python",
  badge,
  theme,
  collapsible = false,
  embedded = false,
}: CodeBlockProps) {
  const [copied, setCopied] = useState(false);
  const [expanded, setExpanded] = useState(false);

  const trimmed = code.trimEnd();
  const lineCount = trimmed.split("\n").length;
  const shouldClamp = collapsible && lineCount > COLLAPSE_LINE_THRESHOLD && !expanded;

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
    }
  };

  const prismLang =
    language === "toml" ? "ini" : language === "text" ? "markup" : language;

  return (
    <div className={`code-block${embedded ? " embedded" : ""}`}>
      <div className="code-header">
        <div className="code-header-left">
          <span className="code-filename">{title}</span>
          {badge && (
            <span className={`badge ${badge.kind === "neutral" ? "" : badge.kind}`}>
              {badge.label}
            </span>
          )}
          <span className="code-line-count tabular">{lineCount} lines</span>
        </div>
        <button
          type="button"
          className="copy-btn"
          onClick={handleCopy}
          aria-label={`Copy ${title}`}
        >
          {copied ? (
            <>
              <Check size={12} strokeWidth={1.75} aria-hidden="true" />
              Copied
            </>
          ) : (
            <>
              <Copy size={12} strokeWidth={1.75} aria-hidden="true" />
              Copy
            </>
          )}
        </button>
      </div>
      <div className={`code-scroll${shouldClamp ? " clamped" : ""}`}>
        <Highlight
          theme={theme === "dark" ? DARK_PRISM_THEME : LIGHT_PRISM_THEME}
          code={trimmed}
          language={prismLang}
        >
          {({ className, style, tokens, getLineProps, getTokenProps }) => (
            <pre className={`code-pre ${className}`} style={style}>
              {tokens.map((line, i) => (
                <div key={i} {...getLineProps({ line })} className="code-line">
                  <span className="code-line-num">{i + 1}</span>
                  <span className="code-line-content">
                    {line.map((token, key) => (
                      <span key={key} {...getTokenProps({ token })} />
                    ))}
                  </span>
                </div>
              ))}
            </pre>
          )}
        </Highlight>
        {shouldClamp && <div className="code-fade" aria-hidden="true" />}
      </div>
      {collapsible && lineCount > COLLAPSE_LINE_THRESHOLD && (
        <button
          type="button"
          className="code-expand-btn"
          onClick={() => setExpanded((e) => !e)}
        >
          {expanded ? (
            <>
              <ChevronUp size={14} strokeWidth={1.6} aria-hidden="true" />
              Collapse code
            </>
          ) : (
            <>
              <ChevronDown size={14} strokeWidth={1.6} aria-hidden="true" />
              Show all {lineCount} lines
            </>
          )}
        </button>
      )}
    </div>
  );
}
