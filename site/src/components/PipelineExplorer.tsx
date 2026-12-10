import { useState } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { PIPELINE_TRACE } from "../data/pipelineTrace";

export function PipelineExplorer() {
  const [activeIndex, setActiveIndex] = useState(0);
  const current = PIPELINE_TRACE[activeIndex];

  return (
    <div className="pipeline-box" aria-label="Interactive wire-to-token streaming pipeline trace">
      <div className="pipeline-toolbar">
        <div className="pipeline-steps" role="tablist" aria-label="Stream frames">
          {PIPELINE_TRACE.map((item, idx) => (
            <button
              key={item.step}
              type="button"
              role="tab"
              aria-selected={idx === activeIndex}
              className="step-pill tabular"
              data-active={idx === activeIndex}
              onClick={() => setActiveIndex(idx)}
            >
              Frame {item.step}
            </button>
          ))}
        </div>
        <div style={{ display: "flex", gap: "6px" }}>
          <button
            type="button"
            className="icon-btn square"
            disabled={activeIndex === 0}
            onClick={() => setActiveIndex((i) => Math.max(0, i - 1))}
            aria-label="Previous frame"
            style={{ opacity: activeIndex === 0 ? 0.4 : 1 }}
          >
            <ChevronLeft size={15} strokeWidth={1.6} />
          </button>
          <button
            type="button"
            className="icon-btn square"
            disabled={activeIndex === PIPELINE_TRACE.length - 1}
            onClick={() =>
              setActiveIndex((i) => Math.min(PIPELINE_TRACE.length - 1, i + 1))
            }
            aria-label="Next frame"
            style={{ opacity: activeIndex === PIPELINE_TRACE.length - 1 ? 0.4 : 1 }}
          >
            <ChevronRight size={15} strokeWidth={1.6} />
          </button>
        </div>
      </div>

      <div className="pipeline-body">
        <div className="pipeline-step-title">
          <span>
            Frame {current.step}: {current.label}
          </span>
          <span className={`badge ${current.completedFlag ? "added" : ""}`}>
            completed = {String(current.completedFlag)}
          </span>
        </div>

        <div className="pipeline-grid">
          <div className="pipeline-cell">
            <div className="pipeline-cell-label">1. Incoming wire bytes</div>
            <div className="pipeline-cell-value">{current.wireBytes}</div>
          </div>
          <div className="pipeline-cell">
            <div className="pipeline-cell-label">2. SSEParser._buffer (before -&gt; after)</div>
            <div className="pipeline-cell-value">
              {current.parserBufferBefore} -&gt; {current.parserBufferAfter}
            </div>
          </div>
          <div className="pipeline-cell">
            <div className="pipeline-cell-label">3. Dispatched SSEEvent</div>
            <div className="pipeline-cell-value">
              {current.emittedEvent ?? "None (no event dispatched)"}
            </div>
          </div>
          <div className="pipeline-cell">
            <div className="pipeline-cell-label">4. parse_stream_payload() &amp; CLI output</div>
            <div className="pipeline-cell-value">
              {current.payloadResult} | stdout: {current.cliOutput}
            </div>
          </div>
        </div>

        <p className="pipeline-explanation">{current.explanation}</p>
      </div>
    </div>
  );
}
